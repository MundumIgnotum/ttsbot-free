"""Pool de servidores do bot (TTS) com failover, auto (menor ping) e escolha manual.

Um unico bot conectado ao Discord pode usar varias instancias deste mesmo bot
rodando em modo servidor (``BOT_SERVER_MODE=worker``) para gerar o audio TTS.
Este modulo:

- testa ``GET /health`` de cada servidor periodicamente e mede o ping (ms);
- no modo ``auto`` usa o servidor online de menor ping;
- no modo manual (escolhido por ``/setserverviaping``) usa o servidor fixado;
- se o servidor escolhido falhar/ficar offline, troca para outro na hora e
  volta ao normal quando o ping confirmar que ele voltou;
- se nenhum servidor responder, gera o audio localmente (motor normal do bot);
- guarda a escolha (auto/servidor fixado) no banco (tabela ``meta``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import aiohttp

from .constants import BOT_SERVER_SECRET_HEADER, BOT_SERVER_USER_AGENT
from .tts.engines import SynthRequest

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

log = logging.getLogger(__name__)

META_MODE_KEY = "bot_servers_mode"  # "auto" | "manual"
META_PINNED_KEY = "bot_servers_pinned"  # URL do servidor fixado
SELECTION_AUTO = "auto"
SELECTION_MANUAL = "manual"
SYNTH_FAILURE_COOLDOWN_SECONDS = 30.0
FALLBACK_LOG_INTERVAL_SECONDS = 60.0


class BotServerError(RuntimeError):
    """Erro ao conversar com um servidor do bot."""


class BotServerAuthError(BotServerError):
    """O servidor recusou o segredo (HTTP 401/403)."""


@dataclass
class BotServerNode:
    name: str
    url: str
    order: int = 0
    status: str = "unknown"  # unknown | online | offline | unauthorized | error
    ping_ms: float | None = None
    last_error: str | None = None
    last_checked: float = 0.0
    reported_name: str | None = None
    cooldown_until: float = 0.0
    last_synth_error: str | None = None
    synth_ok: int = 0
    synth_failed: int = 0

    @property
    def online(self) -> bool:
        return self.status == "online"


class ServerPool:
    def __init__(self, bot: "TTSBot", *, clock: Callable[[], float] = time.monotonic):
        self.bot = bot
        self.local = bot.synth
        self._clock = clock
        config = bot.config
        entries = list(getattr(config, "bot_servers", ()) or ())
        if getattr(config, "is_cluster", False):
            # No modo cluster BOT_SERVERS lista todos os nos, inclusive este:
            # o no que esta rodando o bot sintetiza localmente (nao chama a si mesmo).
            self_name = (getattr(config, "bot_server_name", "") or "").strip().casefold()
            if self_name:
                entries = [
                    (name, url)
                    for name, url in entries
                    if name.strip().casefold() != self_name
                ]
        self.nodes: list[BotServerNode] = [
            BotServerNode(name=name, url=url, order=index)
            for index, (name, url) in enumerate(entries)
        ]
        self.secret: str | None = getattr(config, "bot_server_secret", None) or None
        self.mode: str = SELECTION_AUTO
        self.pinned_url: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._ping_lock = asyncio.Lock()
        self._last_fallback_log: float | None = None

    # ------------------------------------------------------------- properties
    @property
    def configured(self) -> bool:
        return bool(self.nodes)

    @property
    def enabled(self) -> bool:
        return self.configured and bool(self.secret)

    @property
    def ping_interval(self) -> float:
        return float(getattr(self.bot.config, "bot_server_ping_interval_seconds", 15.0))

    @property
    def ping_timeout(self) -> float:
        return float(getattr(self.bot.config, "bot_server_ping_timeout_seconds", 3.0))

    @property
    def synth_timeout(self) -> float:
        return float(getattr(self.bot.config, "bot_server_synth_timeout_seconds", 45.0))

    @property
    def pinned_node(self) -> BotServerNode | None:
        if not self.pinned_url:
            return None
        return self.node_for_url(self.pinned_url)

    def node_for_url(self, url: str) -> BotServerNode | None:
        for node in self.nodes:
            if node.url == url:
                return node
        return None

    def node_for_order(self, order: int) -> BotServerNode | None:
        for node in self.nodes:
            if node.order == order:
                return node
        return None

    def is_cooling_down(self, node: BotServerNode) -> bool:
        return node.status == "online" and node.cooldown_until > self._clock()

    def best_online(self) -> BotServerNode | None:
        """Servidor online de menor ping (ignora os em cooldown se houver outro)."""
        online = [
            node
            for node in self.nodes
            if node.status == "online" and node.ping_ms is not None
        ]
        if not online:
            return None
        now = self._clock()
        ready = [node for node in online if node.cooldown_until <= now]
        candidates = ready or online
        return min(candidates, key=lambda node: (node.ping_ms, node.order))

    def active_node(self) -> BotServerNode | None:
        """Servidor que seria usado agora (considera modo manual e failover)."""
        if not self.enabled:
            return None
        if self.mode == SELECTION_MANUAL:
            pinned = self.pinned_node
            if (
                pinned is not None
                and pinned.status == "online"
                and pinned.ping_ms is not None
                and not self.is_cooling_down(pinned)
            ):
                return pinned
        return self.best_online()

    # --------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if not self.configured:
            log.info(
                "Bot server pool disabled (set BOT_SERVERS to use extra TTS servers)"
            )
            return
        if not self.secret:
            log.warning(
                "BOT_SERVERS is set but BOT_SERVER_SECRET is missing or shorter than 16 "
                "characters; ignoring the extra servers and using local TTS only"
            )
            return
        await self.load_selection()
        await self.ping_all()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._health_loop(), name="legere-bot-servers"
            )

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _health_loop(self) -> None:
        while True:
            await asyncio.sleep(self.ping_interval)
            try:
                await self.ping_all()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Unexpected error while pinging bot servers")

    # -------------------------------------------------------------- persistence
    async def load_selection(self) -> None:
        db = getattr(self.bot, "db", None)
        if db is None:
            return
        mode_raw = await db.get_meta(META_MODE_KEY)
        pinned_raw = await db.get_meta(META_PINNED_KEY)
        pinned = self.node_for_url(pinned_raw or "")
        if mode_raw == SELECTION_MANUAL and pinned is not None:
            self.mode = SELECTION_MANUAL
            self.pinned_url = pinned.url
        else:
            self.mode = SELECTION_AUTO
            self.pinned_url = None

    async def set_auto(self) -> None:
        self.mode = SELECTION_AUTO
        self.pinned_url = None
        db = getattr(self.bot, "db", None)
        if db is not None:
            await db.set_meta(META_MODE_KEY, SELECTION_AUTO)
            await db.set_meta(META_PINNED_KEY, None)

    async def set_pinned(self, url: str) -> None:
        node = self.node_for_url(url)
        if node is None:
            raise ValueError(f"unknown bot server: {url}")
        self.mode = SELECTION_MANUAL
        self.pinned_url = node.url
        db = getattr(self.bot, "db", None)
        if db is not None:
            await db.set_meta(META_MODE_KEY, SELECTION_MANUAL)
            await db.set_meta(META_PINNED_KEY, node.url)

    # ----------------------------------------------------------------- pinging
    def _borrow_session(self) -> tuple[aiohttp.ClientSession, aiohttp.ClientSession | None]:
        session = getattr(self.bot, "session", None)
        if session is None or getattr(session, "closed", False):
            temp = aiohttp.ClientSession()
            return temp, temp
        return session, None

    async def ping_all(self) -> None:
        """Testa todos os servidores em paralelo (GET /health) e atualiza o ping."""
        if not self.nodes or not self.secret:
            return
        async with self._ping_lock:
            session, temp_session = self._borrow_session()
            try:
                await asyncio.gather(
                    *(self._ping_node(node, session) for node in self.nodes),
                    return_exceptions=True,
                )
            finally:
                if temp_session is not None:
                    with contextlib.suppress(Exception):
                        await temp_session.close()

    async def _ping_node(self, node: BotServerNode, session: aiohttp.ClientSession) -> None:
        headers = {
            BOT_SERVER_SECRET_HEADER: self.secret or "",
            "Accept": "application/json",
            "User-Agent": BOT_SERVER_USER_AGENT,
        }
        timeout = aiohttp.ClientTimeout(total=self.ping_timeout)
        started = self._clock()
        previous = node.status
        try:
            async with session.get(
                f"{node.url}/health", headers=headers, timeout=timeout
            ) as response:
                status = int(response.status)
                if status in (401, 403):
                    return self._set_unavailable(
                        node,
                        previous,
                        "unauthorized",
                        "unauthorized (check BOT_SERVER_SECRET)",
                    )
                if status != 200:
                    return self._set_unavailable(
                        node, previous, "error", f"HTTP {status} from /health"
                    )
                data: Any = None
                with contextlib.suppress(Exception):
                    data = await response.json(content_type=None)
        except asyncio.TimeoutError:
            return self._set_unavailable(node, previous, "offline", "timeout")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = str(exc).strip()[:160] or type(exc).__name__
            return self._set_unavailable(node, previous, "offline", message)

        latency_ms = max(0.0, (self._clock() - started) * 1000.0)
        node.status = "online"
        node.ping_ms = round(latency_ms, 1)
        node.last_error = None
        node.last_checked = self._clock()
        if isinstance(data, dict):
            reported = data.get("name")
            if isinstance(reported, str) and reported.strip():
                node.reported_name = reported.strip()[:60]
        if previous != "online":
            log.info("Bot server %s is online (%.0f ms)", node.name, node.ping_ms)

    def _set_unavailable(
        self, node: BotServerNode, previous: str, status: str, error: str
    ) -> None:
        node.status = status
        node.ping_ms = None
        node.last_error = error
        node.last_checked = self._clock()
        if previous != status:
            log.warning("Bot server %s (%s) is unavailable: %s", node.name, node.url, error)

    # ---------------------------------------------------------- synth requests
    def ordered_candidates(self, exclude: set[str] | None = None) -> list[BotServerNode]:
        """Ordem de tentativa: fixado (se manual) e depois online do menor ping."""
        excluded = exclude or set()
        now = self._clock()

        def ping_key(node: BotServerNode) -> tuple[float, int]:
            return (node.ping_ms if node.ping_ms is not None else float("inf"), node.order)

        ready = [
            node
            for node in self.nodes
            if node.status == "online" and node.ping_ms is not None and node.cooldown_until <= now
        ]
        cooling = [
            node
            for node in self.nodes
            if node.status == "online" and node.ping_ms is not None and node.cooldown_until > now
        ]
        unknown = [node for node in self.nodes if node.status == "unknown"]
        ready.sort(key=ping_key)
        cooling.sort(key=ping_key)

        ordered: list[BotServerNode] = []
        seen: set[str] = set()

        def push(node: BotServerNode) -> None:
            if node.url in seen or node.url in excluded:
                return
            seen.add(node.url)
            ordered.append(node)

        if self.mode == SELECTION_MANUAL and self.pinned_url:
            pinned = self.pinned_node
            if (
                pinned is not None
                and pinned.status in ("online", "unknown")
                and pinned.cooldown_until <= now
            ):
                push(pinned)
        for node in ready:
            push(node)
        for node in cooling:
            push(node)
        for node in unknown:
            push(node)
        return ordered

    async def _synth_remote(self, node: BotServerNode, request: SynthRequest) -> bytes:
        headers = {
            BOT_SERVER_SECRET_HEADER: self.secret or "",
            "Accept": "*/*",
            "User-Agent": BOT_SERVER_USER_AGENT,
        }
        timeout = aiohttp.ClientTimeout(total=self.synth_timeout)
        payload = {
            "text": request.text,
            "mode": request.mode,
            "voice": request.voice,
            "rate": request.rate,
            "pitch": request.pitch,
            "volume": request.volume,
        }
        session, temp_session = self._borrow_session()
        try:
            async with session.post(
                f"{node.url}/synth", json=payload, headers=headers, timeout=timeout
            ) as response:
                status = int(response.status)
                if status == 200:
                    data = await response.read()
                else:
                    detail = ""
                    with contextlib.suppress(Exception):
                        detail = (await response.text()).strip()[:200]
                    if status in (401, 403):
                        raise BotServerAuthError("unauthorized (check BOT_SERVER_SECRET)")
                    raise BotServerError(
                        f"HTTP {status} from /synth" + (f": {detail}" if detail else "")
                    )
        finally:
            if temp_session is not None:
                with contextlib.suppress(Exception):
                    await temp_session.close()
        if not data:
            raise BotServerError("server returned empty audio")
        return bytes(data)

    def _record_synth_failure(self, node: BotServerNode, exc: BaseException) -> None:
        node.synth_failed += 1
        node.last_synth_error = (str(exc).strip() or type(exc).__name__)[:160]
        node.cooldown_until = self._clock() + SYNTH_FAILURE_COOLDOWN_SECONDS
        log.warning(
            "Bot server %s failed TTS synthesis (%s); switching to another server",
            node.name,
            node.last_synth_error,
        )

    def _record_synth_success(self, node: BotServerNode) -> None:
        node.synth_ok += 1
        node.cooldown_until = 0.0
        node.last_synth_error = None

    def _warn_fallback(self, message: str) -> None:
        now = self._clock()
        if (
            self._last_fallback_log is not None
            and now - self._last_fallback_log < FALLBACK_LOG_INTERVAL_SECONDS
        ):
            return
        self._last_fallback_log = now
        log.warning("%s", message)

    async def synthesize(self, request: SynthRequest) -> Path:
        """Gera o audio: cache local -> servidores do bot -> sintese local."""
        local = self.local
        try:
            locally_cached = bool(local.is_cached(request))
        except Exception:
            locally_cached = False
        if locally_cached:
            return await local.synthesize(request)
        if not self.enabled:
            return await local.synthesize(request)

        tried: set[str] = set()
        errors: list[str] = []
        while True:
            candidates = self.ordered_candidates(tried)
            if not candidates:
                break
            node = candidates[0]
            tried.add(node.url)
            try:
                data = await self._synth_remote(node, request)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._record_synth_failure(node, exc)
                errors.append(f"{node.name}: {node.last_synth_error}")
                continue
            self._record_synth_success(node)
            return await local.store_cached(request, data)

        detail = "; ".join(errors) if errors else "no bot server is online"
        self._warn_fallback(
            f"All bot servers are unavailable ({detail}); using local TTS fallback"
        )
        return await local.synthesize(request)
