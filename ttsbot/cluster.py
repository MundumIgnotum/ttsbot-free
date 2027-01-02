"""Modo cluster (sem servidor chefe): nos iguais com eleicao automatica.

Em ``BOT_SERVER_MODE=cluster`` todas as instancias listadas em ``BOT_SERVERS``
(inclusive a propria, reconhecida pelo nome de ``BOT_SERVER_NAME``) rodam o
mesmo codigo e nao existe um "bot principal" fixo:

- cada no expoe ``GET /health`` e ``POST /synth`` (worker de TTS) e os endpoints
  internos ``/peer/status``, ``/peer/lease``, ``/peer/vote`` e ``/peer/snapshot``
  (todos protegidos por ``X-Bot-Server-Secret``);
- os nos elegem um lider por quorum (maioria dos nos de ``BOT_SERVERS``): so o
  lider conecta o bot no Discord e usa os outros nos como workers de TTS;
- o lider so continua conectado enquanto confirmar o aluguel (lease) com a
  maioria; se ele cair, os seguidores elegem outro no e o bot volta sozinho;
- se nenhum outro no responder por um periodo de carencia (2,5x o aluguel) e
  ``BOT_CLUSTER_SOLO_FALLBACK`` estiver ligado (padrao), o no que ficou sozinho
  assume como lider solo e hospeda o bot; quando qualquer outro no voltar a
  responder, ele retoma a votacao normal (com quorum) e sai do modo solo. Com
  o fallback desligado, exige maioria sempre;
- o lider replica o SQLite do bot (``ttsbot.db``) para os seguidores por
  snapshots; quem for eleito depois restaura o ultimo snapshot antes de
  conectar o bot;
- todos os nos tambem mantem uma replica das configuracoes no proprio
  ``ttsbot.db`` (``/settings/changes``, veja ``ttsbot/settings_sync.py``); ao
  restaurar o snapshot, o novo lider reaplica por cima dele as configuracoes
  locais que o snapshot ainda nao tinha.

Arquivos de estado em ``DATA_DIR/peer``: ``state.json`` (termo e voto),
``snapshot.db`` + ``snapshot.json`` (ultimo snapshot conhecido) e
``applied.json`` (estado ja carregado em ``ttsbot.db``).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import random
import shutil
import signal
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import aiohttp
from aiohttp import web

from .config import Config
from .constants import BOT_SERVER_SECRET_HEADER, BOT_SERVER_USER_AGENT
from .database import Database
from .settings_sync import resolve_sync_origin, sync_state_path
from .worker_server import MAX_BODY_BYTES, SECRET_KEY, SYNTH_KEY, create_worker_app

log = logging.getLogger(__name__)

MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
SQLITE_MAGIC = b"SQLite format 3\x00"
PEER_HEADER_TERM = "X-Peer-Term"
PEER_HEADER_SEQ = "X-Peer-Seq"
PEER_HEADER_SHA256 = "X-Peer-Sha256"
PEER_HEADER_SOURCE = "X-Peer-Source"

ROLE_FOLLOWER = "follower"
ROLE_CANDIDATE = "candidate"
ROLE_LEADER = "leader"

BOT_RETRY_SECONDS = 15.0
SUPERVISOR_TICK_SECONDS = 0.2
LOOP_TICK_SECONDS = 0.2


class ClusterError(ValueError):
    """Configuracao invalida para o modo cluster."""


class SnapshotError(ValueError):
    """Snapshot recebido invalido (corrompido ou que nao e SQLite)."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _read_local_journal(db_path: Path) -> list[dict[str, Any]]:
    """Le o diario de sync_changes do ttsbot.db local (antes do snapshot substitui-lo).

    Serve para nao perder configuracoes que este no gravou e que o snapshot do
    lider ainda nao tinha. Banco inexistente, antigo (sem a tabela) ou corrompido
    devolve lista vazia.
    """
    if not db_path.is_file():
        return []
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
    except sqlite3.Error:
        return []
    try:
        try:
            rows = conn.execute(
                'SELECT entity, "key", field, value, stamp, origin FROM sync_changes'
            ).fetchall()
        except sqlite3.Error:
            return []
    finally:
        conn.close()
    entries: list[dict[str, Any]] = []
    for entity, key, field, raw, stamp, origin in rows:
        if raw is None:
            value: Any = None
        else:
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                continue
        if not _is_int(stamp):
            continue
        entries.append(
            {
                "entity": entity,
                "key": key,
                "field": field,
                "value": value,
                "stamp": int(stamp),
                "origin": origin,
            }
        )
    return entries


@dataclass(frozen=True)
class SnapshotInfo:
    """Identidade de um snapshot do SQLite do bot: (termo, sequencia) + hash."""

    term: int = 0
    seq: int = 0
    sha256: str = ""
    size: int = 0
    source: str = ""

    def key(self) -> tuple[int, int]:
        return (self.term, self.seq)

    @property
    def empty(self) -> bool:
        return self.term <= 0 and self.seq <= 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "term": self.term,
            "seq": self.seq,
            "sha256": self.sha256,
            "size": self.size,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SnapshotInfo":
        if not isinstance(data, dict):
            return cls()
        term = data.get("term")
        seq = data.get("seq")
        if not (_is_int(term) and _is_int(seq)) or term < 0 or seq < 0:
            return cls()
        sha = data.get("sha256")
        size = data.get("size")
        source = data.get("source")
        return cls(
            term=int(term),
            seq=int(seq),
            sha256=sha if isinstance(sha, str) else "",
            size=int(size) if _is_int(size) and size >= 0 else 0,
            source=source if isinstance(source, str) else "",
        )


@dataclass
class Peer:
    name: str
    url: str
    is_self: bool = False
    snapshot: tuple[int, int] = (0, 0)
    reachable: bool = True
    last_ok: float = 0.0


def _default_bot_factory(config: Config) -> Any:
    # Import tardio: um seguidor (reserva) nao carrega discord.py/PyNaCl.
    from .bot_core import TTSBot

    return TTSBot(config)


class ClusterNode:
    """Estado e protocolo de um no do cluster (eleicao + snapshots + bot)."""

    def __init__(
        self,
        config: Config,
        *,
        bot_factory: Callable[[Config], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        secret = config.bot_server_secret or ""
        if len(secret) < 16:
            raise ClusterError(
                "BOT_SERVER_SECRET is missing or shorter than 16 characters; cluster "
                "mode needs the same secret on every node."
            )
        entries = list(config.bot_servers or ())
        if not entries:
            raise ClusterError(
                "BOT_SERVERS is empty; cluster mode needs the full list of nodes "
                "(including this one) as name=https://url."
            )
        self_name = (config.bot_server_name or "").strip()
        if not self_name:
            raise ClusterError(
                "BOT_SERVER_NAME is required in cluster mode and must match one of the "
                "names in BOT_SERVERS."
            )
        matched = next(
            (name for name, _url in entries if name.strip().casefold() == self_name.casefold()),
            None,
        )
        if matched is None:
            names = ", ".join(name for name, _url in entries)
            raise ClusterError(
                f"BOT_SERVER_NAME '{self_name}' is not in BOT_SERVERS ({names}); add this "
                "node to BOT_SERVERS with exactly this name so every node knows all peers."
            )
        can_lead = bool(config.bot_cluster_can_lead)
        if can_lead and not (config.token or "").strip():
            raise ClusterError(
                "DISCORD_TOKEN is required on every cluster node that can host the bot "
                "(set BOT_CLUSTER_CAN_LEAD=0 on nodes that should only generate TTS)."
            )

        self.config = config
        self.self_name = matched
        self.peers: list[Peer] = [
            Peer(name=name, url=url, is_self=(name == matched))
            for name, url in entries
        ]
        self.secret = secret
        self.quorum = len(self.peers) // 2 + 1
        self.heartbeat = max(0.05, float(config.bot_cluster_heartbeat_seconds))
        self.lease = max(float(config.bot_cluster_lease_seconds), self.heartbeat * 3.0)
        self.snapshot_interval = max(0.1, float(config.bot_cluster_snapshot_interval_seconds))
        self.can_lead = can_lead
        self.solo_fallback = bool(config.bot_cluster_solo_fallback)
        # Tempo sem noticias de nenhum outro no antes de hospedar o bot sozinho.
        self.solo_grace = self.lease * 2.5
        # O timeout de cada chamada entre pares precisa caber com folga dentro
        # do aluguel (lease): se um par estiver inalcancavel, o lider ainda tem
        # que confirmar o quorum com os outros antes do proprio aluguel vencer.
        self.request_timeout = max(
            0.05, min(self.heartbeat * 0.8, self.lease / 3.0, 5.0)
        )
        self._clock = clock
        self._bot_factory = bot_factory or _default_bot_factory

        self.peer_dir = config.data_dir / "peer"
        self.snapshot_db_path = self.peer_dir / "snapshot.db"
        self.state_path = self.peer_dir / "state.json"
        self.snapshot_meta_path = self.peer_dir / "snapshot.json"
        self.applied_path = self.peer_dir / "applied.json"

        # Estado persistido (termo/voto) e em memoria (prazos em monotonic).
        self.term = 0
        self.voted_for: str | None = None
        self.role = ROLE_FOLLOWER
        self.leader_name: str | None = None
        self._lease_until = 0.0  # seguidor: ate quando vale o aluguel do lider
        self._lease_valid_until = 0.0  # lider: ate quando pode continuar agindo
        self._solo = False  # lider hospedando o bot sem quorum (fallback solo)
        self._last_contact_at = self._now()  # ultimo instante em que outro no respondeu
        self._election_deadline = 0.0
        self._next_heartbeat_at = 0.0
        self._next_publish_at = 0.0
        self._published_term = -1
        self._last_db_sig: tuple[int, ...] | None = None

        self._snapshot = SnapshotInfo()
        self._applied = SnapshotInfo()

        self._session: aiohttp.ClientSession | None = None
        self._tasks: list[asyncio.Task[Any]] = []
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._election_task: asyncio.Task[Any] | None = None
        self._heartbeat_in_flight = False
        self._snapshot_busy = False
        self._pushing: set[str] = set()
        self._snapshot_lock = asyncio.Lock()
        self._prep_lock = asyncio.Lock()
        self._closed = False

        self._bot: Any | None = None
        self._bot_task: asyncio.Task[Any] | None = None
        self._next_bot_start_at = 0.0

        self.load_state()

    # ------------------------------------------------------------------ helpers
    @property
    def others(self) -> list[Peer]:
        return [peer for peer in self.peers if not peer.is_self]

    @property
    def is_active_leader(self) -> bool:
        return (
            self.role == ROLE_LEADER
            and self._lease_valid_until > 0.0
            and self._now() <= self._lease_valid_until
        )

    def _now(self) -> float:
        return self._clock()

    def _note_contact(self) -> None:
        """Marca que outro no do cluster deu sinal de vida (resposta ou pedido)."""
        self._last_contact_at = self._now()

    def _jitter(self) -> float:
        return random.uniform(0.05, max(0.1, min(1.5, self.lease * 0.25)))

    def _election_delay(self) -> float:
        return self.lease + self._jitter()

    # -------------------------------------------------------------- persistence
    def load_state(self) -> None:
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = None
        if isinstance(state, dict):
            term = state.get("term")
            voted = state.get("voted_for")
            if _is_int(term) and term >= 0:
                self.term = int(term)
            if isinstance(voted, str) and voted.strip():
                self.voted_for = voted.strip()[:60]

        snapshot = SnapshotInfo()
        if self.snapshot_db_path.is_file():
            try:
                snapshot = SnapshotInfo.from_dict(
                    json.loads(self.snapshot_meta_path.read_text(encoding="utf-8"))
                )
            except (OSError, ValueError):
                snapshot = SnapshotInfo()
            if snapshot.size and self.snapshot_db_path.stat().st_size != snapshot.size:
                snapshot = SnapshotInfo()
        self._snapshot = snapshot

        applied = SnapshotInfo()
        try:
            applied = SnapshotInfo.from_dict(
                json.loads(self.applied_path.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError):
            applied = SnapshotInfo()
        self._applied = applied

    def _save_state(self) -> None:
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(
            self.state_path,
            json.dumps({"term": self.term, "voted_for": self.voted_for}),
        )

    def _write_applied(self, info: SnapshotInfo) -> None:
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(self.applied_path, json.dumps(info.to_dict()))

    def _write_snapshot_files(self, data: bytes, info: SnapshotInfo) -> None:
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_bytes(self.snapshot_db_path, data)
        _atomic_write_text(self.snapshot_meta_path, json.dumps(info.to_dict()))

    # ------------------------------------------------------------- HTTP server
    def _authorized(self, request: web.Request) -> bool:
        secret = str(request.app.get(SECRET_KEY) or "")
        if not secret:
            return False
        provided = request.headers.get(BOT_SERVER_SECRET_HEADER, "")
        if not provided:
            return False
        return hmac.compare_digest(provided.encode("utf-8"), secret.encode("utf-8"))

    @staticmethod
    def _unauthorized() -> web.Response:
        return web.json_response(
            {"ok": False, "error": "unauthorized"},
            status=401,
            headers={"Cache-Control": "no-store"},
        )

    def create_app(
        self,
        *,
        synth: Any | None = None,
        catalog: Any | None = None,
        name: str | None = None,
    ) -> web.Application:
        """Aplicacao HTTP do no: worker de TTS + endpoints internos do cluster."""
        app = create_worker_app(
            self.config,
            synth=synth,
            catalog=catalog,
            name=name or self.self_name,
            max_body_bytes=max(MAX_BODY_BYTES, MAX_SNAPSHOT_BYTES),
        )
        app.router.add_get("/peer/status", self._route_status)
        app.router.add_post("/peer/lease", self._route_lease)
        app.router.add_post("/peer/vote", self._route_vote)
        app.router.add_post("/peer/snapshot", self._route_snapshot)
        synth_obj = app.get(SYNTH_KEY)
        cleanup = getattr(synth_obj, "cleanup_tmp", None)
        if callable(cleanup):
            async def _cleanup_tmp(_app: web.Application) -> None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(cleanup)

            app.on_startup.append(_cleanup_tmp)
        return app

    def _snapshot_payload(self) -> dict[str, Any]:
        return {
            "term": self._snapshot.term,
            "seq": self._snapshot.seq,
            "sha256": self._snapshot.sha256,
        }

    def _status_core(self) -> dict[str, Any]:
        now = self._now()
        remaining = 0.0
        if self.role == ROLE_LEADER:
            remaining = max(0.0, self._lease_valid_until - now)
        elif self.leader_name is not None:
            remaining = max(0.0, self._lease_until - now)
        return {
            "name": self.self_name,
            "role": self.role,
            "term": self.term,
            "leader": self.leader_name,
            "active_leader": self.is_active_leader,
            "can_lead": self.can_lead,
            "quorum": self.quorum,
            "cluster_size": len(self.peers),
            "lease_remaining": round(remaining, 2),
            "solo": self._solo,
            "solo_fallback": self.solo_fallback,
            "snapshot": self._snapshot_payload(),
            "bot_running": self._bot is not None,
        }

    def status_payload(self) -> dict[str, Any]:
        return {"ok": True, **self._status_core()}

    async def _route_status(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return self._unauthorized()
        return web.json_response(self.status_payload(), headers={"Cache-Control": "no-store"})

    @staticmethod
    async def _read_json(request: web.Request) -> dict[str, Any] | None:
        try:
            data = await request.json()
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    async def _route_lease(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return self._unauthorized()
        data = await self._read_json(request)
        if data is None:
            return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
        result = self.handle_lease(
            data.get("term"), data.get("leader"), data.get("lease_seconds")
        )
        return web.json_response(result, status=200 if result.get("ok") else 400)

    async def _route_vote(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return self._unauthorized()
        data = await self._read_json(request)
        if data is None:
            return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
        snapshot = data.get("snapshot")
        snap_key = (0, 0)
        if isinstance(snapshot, dict):
            s_term = snapshot.get("term")
            s_seq = snapshot.get("seq")
            if _is_int(s_term) and _is_int(s_seq) and s_term >= 0 and s_seq >= 0:
                snap_key = (int(s_term), int(s_seq))
        result = self.handle_vote(data.get("term"), data.get("candidate"), snap_key)
        return web.json_response(result, status=200 if result.get("ok") else 400)

    async def _route_snapshot(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return self._unauthorized()
        try:
            term = int(request.headers.get(PEER_HEADER_TERM, ""))
            seq = int(request.headers.get(PEER_HEADER_SEQ, ""))
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid snapshot headers"}, status=400)
        sha = (request.headers.get(PEER_HEADER_SHA256) or "").strip().lower()
        source = (request.headers.get(PEER_HEADER_SOURCE) or "").strip()[:60]
        if term < 0 or seq < 0 or len(sha) != 64:
            return web.json_response({"ok": False, "error": "invalid snapshot headers"}, status=400)
        try:
            body = await request.read()
        except (OSError, aiohttp.ClientError) as exc:
            # O lider pode desistir no meio do envio (timeout, reinicio do no ou
            # queda de rede). Nao e erro deste servidor: sem este catch o aiohttp
            # despeja um traceback inteiro no console a cada envio abortado.
            log.debug(
                "Cluster node '%s' dropped an incomplete snapshot upload from %s: %s",
                self.self_name,
                request.remote or "?",
                exc,
            )
            return web.json_response(
                {"ok": False, "error": "connection closed while receiving snapshot"},
                status=400,
            )
        if len(body) > MAX_SNAPSHOT_BYTES:
            return web.json_response({"ok": False, "error": "snapshot too large"}, status=413)
        if hashlib.sha256(body).hexdigest() != sha:
            return web.json_response({"ok": False, "error": "sha256 mismatch"}, status=400)
        info = SnapshotInfo(term=term, seq=seq, sha256=sha, size=len(body), source=source)
        try:
            stored = await self.receive_snapshot(info, body)
        except SnapshotError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(
            {"ok": True, "stored": stored, **self._status_core()},
            headers={"Cache-Control": "no-store"},
        )

    # ------------------------------------------------------------ state changes
    def _advance_term(self, term: int) -> None:
        """Adota um termo maior: volta a ser seguidor e salva no disco."""
        if term <= self.term:
            return
        was_leader = self.role == ROLE_LEADER
        self.term = term
        self.voted_for = None
        self.role = ROLE_FOLLOWER
        self.leader_name = None
        self._solo = False
        self._lease_valid_until = 0.0
        self._lease_until = 0.0
        self._next_heartbeat_at = 0.0
        self._election_deadline = self._now() + self._election_delay()
        self._save_state()
        if was_leader:
            log.warning(
                "Cluster node '%s' stopped being the bot host: saw term %d",
                self.self_name,
                term,
            )

    def _step_down(self, *, reason: str) -> None:
        """Deixa de ser lider sem mudar de termo (perdeu o quorum)."""
        was_leader = self.role == ROLE_LEADER
        self.role = ROLE_FOLLOWER
        self.leader_name = None
        self._solo = False
        self._lease_valid_until = 0.0
        self._lease_until = 0.0
        self._next_heartbeat_at = 0.0
        self._election_deadline = self._now() + self._election_delay()
        if was_leader:
            log.warning(
                "Cluster node '%s' stopped being the bot host: %s",
                self.self_name,
                reason or "stepped down",
            )

    def handle_lease(self, term: Any, leader: Any, lease_seconds: Any) -> dict[str, Any]:
        """Seguidor recebe o batimento/aluguel de um lider (POST /peer/lease)."""
        if not _is_int(term) or term < 0:
            return {"ok": False, "error": "invalid term"}
        if not isinstance(leader, str) or not leader.strip():
            return {"ok": False, "error": "invalid leader"}
        leader_name = leader.strip()[:60]
        if (
            not isinstance(lease_seconds, (int, float))
            or isinstance(lease_seconds, bool)
            or not math.isfinite(float(lease_seconds))
        ):
            return {"ok": False, "error": "invalid lease_seconds"}
        lease = min(120.0, max(1.0, float(lease_seconds)))
        now = self._now()

        if leader_name == self.self_name:
            return {
                "ok": True,
                "granted": False,
                "term": self.term,
                "reason": "self",
                "snapshot": self._snapshot_payload(),
            }
        self._note_contact()
        if term < self.term:
            return {
                "ok": True,
                "granted": False,
                "term": self.term,
                "leader": self.leader_name,
                "snapshot": self._snapshot_payload(),
            }
        if term > self.term:
            self._advance_term(int(term))
        elif self.role == ROLE_LEADER:
            # Outro no diz ser lider no mesmo termo: por seguranca, sai.
            self._step_down(reason=f"leader {leader_name} took over in term {term}")

        self.leader_name = leader_name
        self.role = ROLE_FOLLOWER
        self._solo = False
        self._lease_until = now + lease
        self._election_deadline = self._lease_until + self._jitter()
        return {
            "ok": True,
            "granted": True,
            "term": self.term,
            "leader": leader_name,
            "snapshot": self._snapshot_payload(),
        }

    def handle_vote(
        self, term: Any, candidate: Any, snap_key: tuple[int, int]
    ) -> dict[str, Any]:
        """Seguidor avalia um pedido de voto (POST /peer/vote)."""
        if not _is_int(term) or term < 0:
            return {"ok": False, "error": "invalid term"}
        if not isinstance(candidate, str) or not candidate.strip():
            return {"ok": False, "error": "invalid candidate"}
        candidate_name = candidate.strip()[:60]
        now = self._now()
        self._note_contact()

        if term < self.term:
            return {"ok": True, "granted": False, "term": self.term, "reason": "stale term"}

        lease_until = None
        if self.leader_name is not None and now < self._lease_until:
            lease_until = self._lease_until
        elif self.role == ROLE_LEADER:
            lease_until = self._lease_valid_until
        if lease_until is not None and lease_until > now:
            # Ainda existe um lider valido: nao vota em outro para nao ter dois bots.
            return {
                "ok": True,
                "granted": False,
                "term": self.term,
                "lease_remaining": round(max(0.0, lease_until - now), 2),
                "reason": "lease active",
            }

        if term > self.term:
            self._advance_term(int(term))

        if self.role == ROLE_LEADER:
            return {"ok": True, "granted": False, "term": self.term, "reason": "leader"}
        if self.voted_for not in (None, candidate_name):
            return {"ok": True, "granted": False, "term": self.term, "reason": "already voted"}
        if snap_key < self._snapshot.key():
            # O candidato esta com dados mais velhos do que os nossos.
            return {
                "ok": True,
                "granted": False,
                "term": self.term,
                "reason": "candidate is behind",
            }

        self.voted_for = candidate_name
        self.role = ROLE_FOLLOWER
        self.leader_name = None
        self._solo = False
        self._lease_until = 0.0
        self._election_deadline = now + self._election_delay()
        self._save_state()
        return {"ok": True, "granted": True, "term": self.term}

    # -------------------------------------------------------------- snapshots
    def _db_signature(self) -> tuple[int, ...] | None:
        db_path = Path(self.config.db_path)
        try:
            st = db_path.stat()
        except OSError:
            return None
        parts: list[int] = [st.st_mtime_ns, st.st_size]
        wal = db_path.with_name(db_path.name + "-wal")
        try:
            wal_st = wal.stat()
            parts.extend([wal_st.st_mtime_ns, wal_st.st_size])
        except OSError:
            parts.extend([0, 0])
        return tuple(parts)

    def _backup_db(self) -> bytes:
        """Copia consistente do SQLite (funciona com WAL e com o bot escrevendo)."""
        db_path = Path(self.config.db_path)
        if not db_path.is_file():
            return b""
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.peer_dir / "snapshot-build.db"
        with contextlib.suppress(OSError):
            tmp.unlink()
        try:
            src = sqlite3.connect(str(db_path), timeout=10.0)
            try:
                dst = sqlite3.connect(str(tmp))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            return tmp.read_bytes()
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()

    def _validate_and_store_snapshot(self, info: SnapshotInfo, body: bytes) -> None:
        if not body.startswith(SQLITE_MAGIC):
            raise SnapshotError("snapshot is not a SQLite database")
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.peer_dir / "snapshot-recv.db"
        tmp.write_bytes(body)
        try:
            try:
                conn = sqlite3.connect(str(tmp))
                try:
                    row = conn.execute("PRAGMA quick_check").fetchone()
                finally:
                    conn.close()
            except sqlite3.Error as exc:
                raise SnapshotError("snapshot failed integrity check") from exc
            if not row or str(row[0]).lower() != "ok":
                raise SnapshotError("snapshot failed integrity check")
            os.replace(tmp, self.snapshot_db_path)
        finally:
            with contextlib.suppress(OSError):
                if tmp.exists():
                    tmp.unlink()
        _atomic_write_text(self.snapshot_meta_path, json.dumps(info.to_dict()))

    async def receive_snapshot(self, info: SnapshotInfo, body: bytes) -> bool:
        """Guarda um snapshot recebido do lider (se for mais novo que o atual)."""
        self._note_contact()
        if info.term < self.term or info.key() <= self._snapshot.key():
            return False
        async with self._snapshot_lock:
            if info.term < self.term or info.key() <= self._snapshot.key():
                return False
            await asyncio.to_thread(self._validate_and_store_snapshot, info, body)
            self._snapshot = info
        log.info(
            "Cluster node '%s' stored snapshot (%d, %d) from %s",
            self.self_name,
            info.term,
            info.seq,
            info.source or "?",
        )
        return True

    def _restore_db_from_snapshot(self, info: SnapshotInfo) -> None:
        """Troca o ttsbot.db pelo snapshot (chamado so antes de subir o bot)."""
        data = self.snapshot_db_path.read_bytes()
        if len(data) != info.size or hashlib.sha256(data).hexdigest() != info.sha256:
            raise SnapshotError("snapshot file does not match its metadata")
        db_path = Path(self.config.db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm"):
            with contextlib.suppress(OSError):
                db_path.with_name(db_path.name + suffix).unlink()
        tmp = db_path.with_name(db_path.name + ".restore.tmp")
        shutil.copyfile(self.snapshot_db_path, tmp)
        os.replace(tmp, db_path)

    async def _merge_preserved_settings(self, entries: list[dict[str, Any]]) -> int:
        """Reaplica no banco restaurado as configuracoes locais que o snapshot nao tinha."""
        if not entries:
            return 0
        db = Database(self.config.db_path)
        await db.connect()
        try:
            db.configure_sync(
                resolve_sync_origin(self.config), sync_state_path(self.config)
            )
            applied, _skipped = await db.merge_changes(entries)
            await db.sync_clock_to_journal()
            return applied
        finally:
            await db.close()

    async def prepare_leader(self) -> bool:
        """Antes de conectar o bot: aplica o snapshot mais novo no ttsbot.db."""
        async with self._prep_lock:
            if self.role != ROLE_LEADER:
                return False
            snap = self._snapshot
            if snap.empty or not self.snapshot_db_path.is_file():
                return False
            db_path = Path(self.config.db_path)
            try:
                db_ready = db_path.is_file() and db_path.stat().st_size > 0
            except OSError:
                db_ready = False
            newer = (
                not db_ready
                or snap.key() > self._applied.key()
                or (snap.key() == self._applied.key() and snap.sha256 != self._applied.sha256)
            )
            if not newer:
                return False
            # Configuracoes gravadas neste no e que ainda nao estavam no snapshot
            # (ex.: mudancas feitas depois do ultimo snapshot do lider antigo).
            local_entries = await asyncio.to_thread(_read_local_journal, db_path)
            await asyncio.to_thread(self._restore_db_from_snapshot, snap)
            self._applied = snap
            await asyncio.to_thread(self._write_applied, snap)
            self._last_db_sig = None
            preserved = await self._merge_preserved_settings(local_entries)
            log.info(
                "Cluster node '%s' restored snapshot (%d, %d) from %s before starting the bot",
                self.self_name,
                snap.term,
                snap.seq,
                snap.source or "?",
            )
            if preserved:
                log.info(
                    "Cluster node '%s' kept %d local setting change(s) that were not in the "
                    "snapshot",
                    self.self_name,
                    preserved,
                )
            return True

    # ---------------------------------------------------------------- election
    def _start_election(self) -> None:
        if not self.can_lead or self.role == ROLE_LEADER or self._closed:
            return
        self.term += 1
        self.voted_for = self.self_name
        self.role = ROLE_CANDIDATE
        self.leader_name = None
        self._lease_until = 0.0
        self._election_deadline = self._now() + self._election_delay()
        self._save_state()
        log.info(
            "Cluster node '%s' is running for the bot host (term %d)",
            self.self_name,
            self.term,
        )
        self._election_task = asyncio.create_task(
            self._run_election(self.term), name="legere-cluster-election"
        )

    def _become_leader(self, term: int) -> None:
        if self.role != ROLE_CANDIDATE or self.term != term:
            return
        self.role = ROLE_LEADER
        self.leader_name = self.self_name
        self._solo = False
        # So age depois de confirmar o aluguel com a maioria (primeiro batimento).
        self._lease_valid_until = 0.0
        self._next_heartbeat_at = 0.0
        self._next_publish_at = 0.0
        log.warning(
            "Cluster node '%s' was elected the bot host (term %d); it will connect the "
            "bot to Discord after confirming quorum",
            self.self_name,
            term,
        )

    def _become_solo_leader(self, term: int) -> None:
        """Assume como lider sem quorum: nenhum outro no respondeu por solo_grace."""
        if self.role != ROLE_CANDIDATE or self.term != term:
            return
        now = self._now()
        self.role = ROLE_LEADER
        self.leader_name = self.self_name
        self._solo = True
        self._lease_valid_until = now + self.lease
        self._next_heartbeat_at = 0.0
        self._next_publish_at = 0.0
        log.warning(
            "Cluster node '%s' is hosting the bot alone (term %d): no other node "
            "answered for %.1f s (quorum %d); solo fallback active until any node "
            "responds",
            self.self_name,
            term,
            self.solo_grace,
            self.quorum,
        )

    async def _run_election(self, term: int) -> None:
        payload = {
            "term": term,
            "candidate": self.self_name,
            "snapshot": {"term": self._snapshot.term, "seq": self._snapshot.seq},
        }
        others = self.others
        results = await asyncio.gather(
            *(self._post_json(peer, "/peer/vote", payload) for peer in others),
            return_exceptions=True,
        )
        if self.role != ROLE_CANDIDATE or self.term != term or self._closed:
            return
        votes = 1
        highest = term
        not_before = 0.0
        responded = 0
        for res in results:
            if not isinstance(res, dict):
                continue
            responded += 1
            rterm = res.get("term")
            if _is_int(rterm) and rterm > highest:
                highest = int(rterm)
            if res.get("granted") is True and rterm == term:
                votes += 1
            remaining = res.get("lease_remaining")
            if (
                isinstance(remaining, (int, float))
                and not isinstance(remaining, bool)
                and res.get("granted") is not True
            ):
                not_before = max(not_before, self._now() + float(remaining))
        if responded:
            self._note_contact()
        now = self._now()
        if highest > self.term:
            self._advance_term(highest)
            return
        if votes >= self.quorum:
            self._become_leader(term)
            return
        alone = responded == 0
        can_solo = self.solo_fallback and self.can_lead and self.quorum > 1
        if alone and can_solo and now - self._last_contact_at >= self.solo_grace:
            self._become_solo_leader(term)
            return
        # Nao venceu: volta a ser seguidor e tenta de novo depois.
        self.role = ROLE_FOLLOWER
        self.leader_name = None
        retry_at = max(now + self.lease * 0.5, not_before) + self._jitter()
        if alone and can_solo:
            # Sozinho e ainda dentro da carencia: so tenta de novo no fim dela
            # (evita eleicoes perdidas em serie que so inflam o termo).
            grace_at = self._last_contact_at + self.solo_grace
            retry_at = max(retry_at, grace_at) + self._jitter()
            log.info(
                "Cluster node '%s' did not win the election in term %d (%d/%d votes); "
                "no other node answered; hosting the bot alone in %.1f s if still alone",
                self.self_name,
                term,
                votes,
                self.quorum,
                max(0.0, grace_at - now),
            )
        else:
            log.info(
                "Cluster node '%s' did not win the election in term %d (%d/%d votes)",
                self.self_name,
                term,
                votes,
                self.quorum,
            )
        self._election_deadline = retry_at

    async def _heartbeat_round(self) -> None:
        if self.role != ROLE_LEADER:
            return
        term = self.term
        started = self._now()
        self._next_heartbeat_at = started + self.heartbeat
        payload = {"term": term, "leader": self.self_name, "lease_seconds": self.lease}
        others = self.others
        results = await asyncio.gather(
            *(self._post_json(peer, "/peer/lease", payload) for peer in others),
            return_exceptions=True,
        )
        if self.role != ROLE_LEADER or self.term != term:
            return
        acks = 1
        highest = term
        responded = 0
        now = self._now()
        for peer, res in zip(others, results):
            if not isinstance(res, dict):
                peer.reachable = False
                continue
            responded += 1
            peer.reachable = True
            peer.last_ok = now
            rterm = res.get("term")
            if _is_int(rterm) and rterm > highest:
                highest = int(rterm)
            snap = res.get("snapshot")
            if isinstance(snap, dict):
                s_term = snap.get("term")
                s_seq = snap.get("seq")
                if _is_int(s_term) and _is_int(s_seq):
                    peer.snapshot = (int(s_term), int(s_seq))
            if res.get("granted") is True and rterm == term:
                acks += 1
        if responded:
            self._note_contact()
        if highest > self.term:
            self._advance_term(highest)
            return
        if acks >= self.quorum:
            self._lease_valid_until = started + self.lease
            if self._solo:
                self._solo = False
                log.warning(
                    "Cluster node '%s' is no longer alone: quorum confirmed (%d/%d) in "
                    "term %d",
                    self.self_name,
                    acks,
                    self.quorum,
                    term,
                )
        elif self._solo:
            if responded == 0 and self.solo_fallback:
                # Sozinho de verdade: renova o proprio aluguel ate alguem responder.
                self._lease_valid_until = started + self.lease
            else:
                # Alguem respondeu (ou o fallback foi desligado): sem quorum, nao
                # renova; sai quando o aluguel vencer e volta a disputar normal.
                self._solo = False
                log.warning(
                    "Cluster node '%s' is no longer alone but has no quorum (%d/%d) in "
                    "term %d; it will step down when the lease expires",
                    self.self_name,
                    acks,
                    self.quorum,
                    term,
                )
        # Quem estiver com snapshot atrasado recebe o snapshot atual.
        if self._snapshot.key() > (0, 0):
            for peer in others:
                if peer.reachable and peer.snapshot < self._snapshot.key():
                    self._schedule_push(peer)

    # ---------------------------------------------------------- snapshot loops
    async def publish_snapshot(self, *, force_term: bool = False) -> SnapshotInfo | None:
        """Lider: gera um snapshot do ttsbot.db se mudou e envia aos seguidores."""
        if self.role != ROLE_LEADER or not self.is_active_leader:
            return None
        term = self.term
        sig = await asyncio.to_thread(self._db_signature)
        if sig is None:
            return None
        same_term = self._published_term == term
        if not force_term and same_term and sig == self._last_db_sig:
            return None
        data = await asyncio.to_thread(self._backup_db)
        if not data or self.role != ROLE_LEADER or self.term != term:
            return None
        sha = hashlib.sha256(data).hexdigest()
        if (
            not force_term
            and same_term
            and sha == self._snapshot.sha256
            and self._snapshot.size == len(data)
        ):
            self._last_db_sig = sig
            return None
        seq = (self._snapshot.seq if (same_term and self._snapshot.term == term) else 0) + 1
        info = SnapshotInfo(
            term=term, seq=seq, sha256=sha, size=len(data), source=self.self_name
        )
        await asyncio.to_thread(self._write_snapshot_files, data, info)
        self._snapshot = info
        self._applied = info
        self._published_term = term
        self._last_db_sig = sig
        await asyncio.to_thread(self._write_applied, info)
        log.info(
            "Cluster snapshot (%d, %d) published by '%s' (%d bytes)",
            term,
            seq,
            self.self_name,
            len(data),
        )
        await self._push_snapshot_to_all(data, info)
        return info

    def _schedule_push(self, peer: Peer) -> None:
        if peer.is_self or peer.name in self._pushing or self._closed:
            return
        if self._session is None or self._session.closed:
            return
        self._pushing.add(peer.name)
        task = asyncio.create_task(
            self._push_current_snapshot(peer), name=f"legere-cluster-push-{peer.name}"
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _push_current_snapshot(self, peer: Peer) -> None:
        try:
            info = self._snapshot
            if info.empty:
                return
            try:
                data = await asyncio.to_thread(self.snapshot_db_path.read_bytes)
            except OSError:
                return
            if len(data) != info.size or hashlib.sha256(data).hexdigest() != info.sha256:
                return
            res = await self._push_snapshot_to_peer(peer, data, info)
            if isinstance(res, dict):
                rterm = res.get("term")
                if _is_int(rterm) and rterm > self.term and self.role == ROLE_LEADER:
                    self._advance_term(int(rterm))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensivo
            log.debug("Cluster snapshot push to %s failed: %s", peer.name, exc)
        finally:
            self._pushing.discard(peer.name)

    async def _push_snapshot_to_all(self, data: bytes, info: SnapshotInfo) -> None:
        # Um envio por par de cada vez: se o batimento ja agendou um push para
        # este par (por exemplo, porque o anterior esta lento), nao empilha outro.
        targets: list[Peer] = []
        for peer in self.others:
            if peer.name in self._pushing:
                continue
            self._pushing.add(peer.name)
            targets.append(peer)
        if not targets:
            return
        try:
            results = await asyncio.gather(
                *(self._push_snapshot_to_peer(peer, data, info) for peer in targets),
                return_exceptions=True,
            )
        finally:
            for peer in targets:
                self._pushing.discard(peer.name)
        highest = self.term
        for res in results:
            if isinstance(res, dict):
                rterm = res.get("term")
                if _is_int(rterm) and rterm > highest:
                    highest = int(rterm)
        if highest > self.term and self.role == ROLE_LEADER:
            self._advance_term(highest)

    async def _push_snapshot_to_peer(
        self, peer: Peer, data: bytes, info: SnapshotInfo
    ) -> dict[str, Any] | None:
        session = self._session
        if peer.is_self or session is None or session.closed:
            return None
        headers = {
            BOT_SERVER_SECRET_HEADER: self.secret,
            "Content-Type": "application/octet-stream",
            "User-Agent": BOT_SERVER_USER_AGENT,
            PEER_HEADER_TERM: str(info.term),
            PEER_HEADER_SEQ: str(info.seq),
            PEER_HEADER_SHA256: info.sha256,
            PEER_HEADER_SOURCE: self.self_name,
        }
        timeout = aiohttp.ClientTimeout(total=max(5.0, min(60.0, self.snapshot_interval * 3)))
        try:
            async with session.post(
                f"{peer.url}/peer/snapshot", data=data, headers=headers, timeout=timeout
            ) as response:
                if int(response.status) != 200:
                    return None
                payload = await response.json(content_type=None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("Cluster snapshot push to %s failed: %s", peer.name, exc)
            return None
        return payload if isinstance(payload, dict) else None

    # -------------------------------------------------------------- HTTP client
    async def _post_json(
        self, peer: Peer, path: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        session = self._session
        if session is None or session.closed or peer.is_self:
            return None
        headers = {
            BOT_SERVER_SECRET_HEADER: self.secret,
            "Accept": "application/json",
            "User-Agent": BOT_SERVER_USER_AGENT,
        }
        timeout = aiohttp.ClientTimeout(total=self.request_timeout)
        try:
            async with session.post(
                f"{peer.url}{path}", json=payload, headers=headers, timeout=timeout
            ) as response:
                if int(response.status) != 200:
                    return None
                data = await response.json(content_type=None)
        except asyncio.CancelledError:
            raise
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    # ------------------------------------------------------------------- loops
    async def _control_loop(self) -> None:
        while not self._closed:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensivo
                log.exception("Cluster control loop error")
            await asyncio.sleep(min(LOOP_TICK_SECONDS, max(0.02, self.heartbeat / 10.0)))

    async def _tick(self) -> None:
        now = self._now()
        if self.role == ROLE_LEADER:
            if now >= self._next_heartbeat_at and not self._heartbeat_in_flight:
                self._heartbeat_in_flight = True
                try:
                    await self._heartbeat_round()
                finally:
                    self._heartbeat_in_flight = False
            if self.role == ROLE_LEADER and self._now() > self._lease_valid_until:
                self._step_down(reason="lost quorum (lease expired)")
            return
        if self.role == ROLE_CANDIDATE:
            return
        if (
            self.can_lead
            and self._now() >= self._election_deadline
            and (self._election_task is None or self._election_task.done())
        ):
            self._start_election()

    async def _snapshot_loop(self) -> None:
        while not self._closed:
            await asyncio.sleep(min(0.25, self.snapshot_interval))
            if not self.is_active_leader or self._snapshot_busy:
                continue
            force_term = self._published_term != self.term
            if not force_term and self._now() < self._next_publish_at:
                continue
            self._snapshot_busy = True
            try:
                await self.publish_snapshot(force_term=force_term)
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensivo
                log.exception("Cluster snapshot publish failed")
            finally:
                self._snapshot_busy = False
                self._next_publish_at = self._now() + self.snapshot_interval

    # ------------------------------------------------------------ bot process
    def _bot_task_alive(self) -> bool:
        return self._bot_task is not None and not self._bot_task.done()

    def _start_bot(self) -> None:
        bot = self._bot_factory(self.config)
        self._bot = bot
        self._bot_task = asyncio.create_task(
            self._run_bot(bot), name="legere-cluster-bot"
        )

    async def _run_bot(self, bot: Any) -> None:
        try:
            await bot.start(self.config.token)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(
                "Discord bot failed on cluster node '%s'; retrying in %.0f s",
                self.self_name,
                BOT_RETRY_SECONDS,
            )
            self._next_bot_start_at = self._now() + BOT_RETRY_SECONDS
        finally:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await bot.close()
            if self._bot is bot:
                self._bot = None

    async def _stop_bot(self) -> None:
        bot = self._bot
        task = self._bot_task
        if bot is not None:
            try:
                await asyncio.wait_for(asyncio.shield(bot.close()), timeout=10.0)
            except asyncio.TimeoutError:
                log.warning("Timed out closing the Discord bot on '%s'", self.self_name)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Error closing the Discord bot on '%s'", self.self_name)
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=10.0)
            except asyncio.TimeoutError:
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        if self._bot is bot:
            self._bot = None
        if self._bot_task is task:
            self._bot_task = None

    async def _bot_supervisor(self) -> None:
        while not self._closed:
            try:
                await self._supervisor_step()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensivo
                log.exception("Cluster bot supervisor error")
            await asyncio.sleep(SUPERVISOR_TICK_SECONDS)

    async def _supervisor_step(self) -> None:
        want = self.is_active_leader
        if want:
            if (
                self._bot is None
                and not self._bot_task_alive()
                and self._now() >= self._next_bot_start_at
            ):
                try:
                    await self.prepare_leader()
                except Exception:
                    log.exception(
                        "Cluster node '%s' could not restore the database snapshot; "
                        "retrying in %.0f s",
                        self.self_name,
                        BOT_RETRY_SECONDS,
                    )
                    self._next_bot_start_at = self._now() + BOT_RETRY_SECONDS
                    return
                if not self.is_active_leader:
                    return
                self._start_bot()
        elif self._bot is not None or self._bot_task_alive():
            await self._stop_bot()

    # -------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        """Sobe as tarefas de fundo (eleicao, snapshots e supervisor do bot)."""
        self.config.ensure_dirs()
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        self._closed = False
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        now = self._now()
        self._solo = False
        self._last_contact_at = now
        self._election_deadline = now + self._election_delay()
        self._next_heartbeat_at = now
        self._tasks = [
            asyncio.create_task(self._control_loop(), name="legere-cluster-control"),
            asyncio.create_task(self._snapshot_loop(), name="legere-cluster-snapshot"),
            asyncio.create_task(self._bot_supervisor(), name="legere-cluster-bot"),
        ]
        if not self.can_lead:
            log.info(
                "Cluster node '%s' will not host the bot (BOT_CLUSTER_CAN_LEAD=0): it only "
                "votes, generates TTS and keeps the latest snapshot",
                self.self_name,
            )

    async def stop(self) -> None:
        self._closed = True
        tasks = self._tasks
        self._tasks = []
        if self._election_task is not None and not self._election_task.done():
            tasks.append(self._election_task)
        self._election_task = None
        for task in [*tasks, *self._bg_tasks]:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
        await self._stop_bot()
        if self._session is not None and not self._session.closed:
            with contextlib.suppress(Exception):
                await self._session.close()
        was_leader = self.role == ROLE_LEADER
        self.role = ROLE_FOLLOWER
        self.leader_name = None
        self._solo = False
        self._lease_valid_until = 0.0
        if was_leader:
            log.warning("Cluster node '%s' stopped being the bot host: shutting down", self.self_name)


async def _cluster_main(config: Config) -> int:
    logger = logging.getLogger("ttsbot.cluster")
    try:
        node = ClusterNode(config)
    except ClusterError as exc:
        logger.error("%s", exc)
        return 1
    if len(node.peers) < 3:
        logger.warning(
            "Cluster has only %d node(s) (quorum %d): with fewer than 3 nodes the bot goes "
            "offline if one node stops; add 3 nodes to survive one failure",
            len(node.peers),
            node.quorum,
        )

    app = node.create_app()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, config.bot_server_host, config.bot_server_port)
    try:
        await site.start()
    except OSError as exc:
        logger.error(
            "Could not listen on %s:%s: %s",
            config.bot_server_host,
            config.bot_server_port,
            exc,
        )
        await runner.cleanup()
        return 1

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, stop_event.set)

    await node.start()
    logger.info(
        "Legere Bot cluster node '%s' listening on http://%s:%s (nodes: %d, quorum: %d, "
        "can host the bot: %s, heartbeat: %.2fs, lease: %.1fs, solo fallback: %s)",
        node.self_name,
        config.bot_server_host,
        config.bot_server_port,
        len(node.peers),
        node.quorum,
        node.can_lead,
        node.heartbeat,
        node.lease,
        "on (grace %.1fs)" % node.solo_grace if node.solo_fallback else "off",
    )
    try:
        await stop_event.wait()
    finally:
        await node.stop()
        await runner.cleanup()
    return 0


def run_cluster(config: Config) -> int:
    """Ponto de entrada do modo cluster (bloqueia ate ser encerrado)."""
    try:
        return asyncio.run(_cluster_main(config))
    except KeyboardInterrupt:
        return 0
