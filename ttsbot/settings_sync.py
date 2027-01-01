"""Inter-server sharing of saved settings (setup channel, voices, prefixes...).

Every instance keeps its settings in a local SQLite database (``ttsbot.db``).
With ``BOT_SERVERS`` and ``BOT_SERVER_SECRET`` configured, the instance that is
running the bot (the normal ``bot`` mode, or the elected leader in ``cluster``
mode) periodically exchanges its change journal with every peer:

- ``POST {peer}/settings/changes`` sends this server's journal and receives the
  peer's journal back;
- each side merges what it received (``Database.merge_changes``): a field this
  server does not have yet is copied from a server that has it, and when more
  than one server has a value the most recent change wins (per field, with the
  server name breaking ties), including deletions (tombstones).

Peers keep a replica of the settings in their own ``ttsbot.db``, so a fresh
server (or one whose database was reset) gets everything back from them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import secrets
import socket
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp

from .config import Config
from .constants import BOT_SERVER_SECRET_HEADER, BOT_SERVER_USER_AGENT
from .database import Database

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

log = logging.getLogger(__name__)

SETTINGS_SYNC_PATH = "/settings/changes"
REQUEST_TIMEOUT_SECONDS = 20.0
DEFAULT_INTERVAL_SECONDS = 20.0
MIN_INTERVAL_SECONDS = 5.0
MAX_INTERVAL_SECONDS = 3600.0
MAX_ENTRIES = 20_000
# O corpo do POST /settings/changes pode ser bem maior que o de /synth.
SETTINGS_MAX_BODY_BYTES = 4 * 1024 * 1024
ORIGIN_FILE_NAME = "sync_origin.txt"
CLOCK_FILE_NAME = "sync_clock.json"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def sync_state_path(config: Config) -> Path:
    return config.data_dir / CLOCK_FILE_NAME


def resolve_sync_origin(config: Config) -> str:
    """Stable name of this server in the change journal.

    Uses ``BOT_SERVER_NAME`` when set; otherwise a random name saved once in
    ``DATA_DIR/sync_origin.txt`` so it survives restarts.
    """
    configured = (config.bot_server_name or "").strip()
    if configured:
        return configured[:60]
    path = config.data_dir / ORIGIN_FILE_NAME
    with contextlib.suppress(OSError):
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing[:60]
    try:
        host = socket.gethostname().strip() or "node"
    except OSError:
        host = "node"
    origin = f"{host[:40]}-{secrets.token_hex(4)}"
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(origin, encoding="utf-8")
    return origin[:60]


class SettingsReplica:
    """Settings copy served by the HTTP app of workers/cluster nodes.

    Opens the local database per request so replacing ``ttsbot.db`` (cluster
    snapshot restore) never leaves the replica pointing at a stale file.
    """

    def __init__(self, config: Config):
        self.config = config
        self.origin = resolve_sync_origin(config)
        self.state_path = sync_state_path(config)

    async def _open(self) -> Database:
        db = Database(self.config.db_path)
        await db.connect()
        try:
            await db.enable_sync(self.origin, self.state_path)
        except BaseException:
            await db.close()
            raise
        return db

    async def export(self) -> list[dict[str, Any]]:
        db = await self._open()
        try:
            return await db.export_changes()
        finally:
            await db.close()

    async def merge(self, entries: list[Any]) -> tuple[int, int, list[dict[str, Any]]]:
        db = await self._open()
        try:
            applied, skipped = await db.merge_changes(entries)
            return applied, skipped, await db.export_changes()
        finally:
            await db.close()


class SettingsSync:
    """Bot side: exchanges the settings journal with every peer in BOT_SERVERS."""

    def __init__(self, bot: "TTSBot", *, interval: float | None = None):
        self.bot = bot
        self._interval_override = interval
        self._task: asyncio.Task[None] | None = None
        self._origin: str | None = None
        self._last_warning: str | None = None
        self._last_warning_at: float | None = None

    # -------------------------------------------------------------- properties
    @property
    def config(self) -> Config:
        return self.bot.config

    @property
    def secret(self) -> str:
        return str(getattr(self.config, "bot_server_secret", None) or "")

    @property
    def peers(self) -> list[tuple[str, str]]:
        entries = list(getattr(self.config, "bot_servers", ()) or ())
        if getattr(self.config, "is_cluster", False):
            # No modo cluster BOT_SERVERS inclui este no: nao falamos com nos mesmos.
            self_name = (getattr(self.config, "bot_server_name", "") or "").strip().casefold()
            if self_name:
                entries = [
                    (name, url)
                    for name, url in entries
                    if name.strip().casefold() != self_name
                ]
        return entries

    @property
    def interval(self) -> float:
        if self._interval_override is not None and _is_number(self._interval_override):
            raw: Any = self._interval_override
        else:
            raw = getattr(self.config, "bot_settings_sync_interval_seconds", DEFAULT_INTERVAL_SECONDS)
        if not _is_number(raw) or not math.isfinite(float(raw)):
            return DEFAULT_INTERVAL_SECONDS
        return min(MAX_INTERVAL_SECONDS, max(MIN_INTERVAL_SECONDS, float(raw)))

    @property
    def enabled(self) -> bool:
        return bool(self.peers) and len(self.secret) >= 16

    @property
    def origin(self) -> str:
        if self._origin is None:
            self._origin = resolve_sync_origin(self.config)
        return self._origin

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        db = getattr(self.bot, "db", None)
        if db is not None:
            await db.enable_sync(self.origin, sync_state_path(self.config))
        if not self.enabled:
            if not self.peers:
                log.info(
                    "Settings sync disabled (set BOT_SERVERS and BOT_SERVER_SECRET to "
                    "share settings between servers)"
                )
            else:
                log.warning(
                    "BOT_SERVERS is set but BOT_SERVER_SECRET is missing or shorter than "
                    "16 characters; settings will not be shared between servers"
                )
            return
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run(), name="legere-settings-sync")

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # pragma: no cover - defensive
            log.exception("Settings sync task crashed")

    async def _run(self) -> None:
        while True:
            try:
                await self.sync_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensive
                log.exception("Settings sync error")
            await asyncio.sleep(self.interval)

    # ------------------------------------------------------------------ helpers
    def _warn(self, message: str) -> None:
        # Tasks run forever, so repeat the same warning at most once per 60 s.
        now = asyncio.get_running_loop().time()
        if (
            self._last_warning_at is not None
            and message == self._last_warning
            and now - self._last_warning_at < 60.0
        ):
            return
        self._last_warning = message
        self._last_warning_at = now
        log.warning("%s", message)

    def _borrow_session(self) -> tuple[aiohttp.ClientSession, aiohttp.ClientSession | None]:
        session = getattr(self.bot, "session", None)
        if session is None or getattr(session, "closed", False):
            temp = aiohttp.ClientSession()
            return temp, temp
        return session, None

    async def _sync_peer(
        self,
        session: aiohttp.ClientSession,
        url: str,
        entries: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        headers = {
            BOT_SERVER_SECRET_HEADER: self.secret,
            "Accept": "application/json",
            "User-Agent": BOT_SERVER_USER_AGENT,
        }
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
        payload = {"origin": self.origin, "entries": entries}
        try:
            async with session.post(
                f"{url}{SETTINGS_SYNC_PATH}", json=payload, headers=headers, timeout=timeout
            ) as response:
                if int(response.status) != 200:
                    detail = ""
                    with contextlib.suppress(Exception):
                        body = await response.json(content_type=None)
                        if isinstance(body, dict) and body.get("error"):
                            detail = f" ({body['error']})"
                    self._warn(
                        f"Settings sync got HTTP {response.status} from {url}{detail}"
                    )
                    return None
                data = await response.json(content_type=None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._warn(f"Settings sync request to {url} failed: {exc}")
            return None
        if (
            not isinstance(data, dict)
            or data.get("ok") is not True
            or not isinstance(data.get("entries"), list)
        ):
            self._warn(f"Settings sync received an unexpected response from {url}")
            return None
        return data

    # --------------------------------------------------------------------- sync
    async def sync_once(self) -> bool:
        """Exchange settings with every peer. Returns True if any peer answered."""
        if not self.enabled:
            return False
        db = getattr(self.bot, "db", None)
        if db is None:
            return False
        if not db.sync_enabled:
            # start() normally does this; keep direct sync_once() calls working too
            # (and seed settings that were saved before sync existed).
            await db.enable_sync(self.origin, sync_state_path(self.config))
        try:
            entries = await db.export_changes()
        except Exception as exc:
            self._warn(f"Settings sync could not read the local journal: {exc}")
            return False
        if len(entries) > MAX_ENTRIES:
            entries = entries[-MAX_ENTRIES:]

        peers = self.peers
        session, temp_session = self._borrow_session()
        try:
            results = await asyncio.gather(
                *(self._sync_peer(session, url, entries) for _name, url in peers),
                return_exceptions=True,
            )
        finally:
            if temp_session is not None:
                with contextlib.suppress(Exception):
                    await temp_session.close()

        any_ok = False
        for (name, _url), result in zip(peers, results):
            if isinstance(result, BaseException):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                self._warn(f"Settings sync with server '{name}' failed: {result}")
                continue
            if result is None:
                continue
            any_ok = True
            try:
                applied, skipped = await db.merge_changes(result.get("entries"))
            except Exception as exc:
                self._warn(f"Settings sync could not merge changes from '{name}': {exc}")
                continue
            if applied:
                log.info(
                    "Settings sync: applied %d change(s) from server '%s' (%d already "
                    "up to date or invalid)",
                    applied,
                    name,
                    skipped,
                )
        return any_ok
