"""Sync of voice preferences saved on the site (auth-server) into the bot database.

The site stores per-user preferences (mode + per-mode presets) in the
auth-server. This background poller asks ``GET /api/bot/preferences?since=<rev>``
using the shared ``BOT_SYNC_SECRET`` and applies changed entries to the same
SQLite tables used by ``/set mode``, ``/set voice``, ``/set speaking_rate`` and
``/set voice_tuning``.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import TYPE_CHECKING, Any

import aiohttp

from .catalog import (
    MODES,
    PITCH_RANGE,
    SPEAKING_RATE_INFO,
    VOLUME_RANGE,
    normalize_mode,
)

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

log = logging.getLogger(__name__)

META_KEY = "prefs_sync_revision"
REQUEST_TIMEOUT_SECONDS = 15.0
WARN_INTERVAL_SECONDS = 300.0
DEFAULT_INTERVAL_SECONDS = 20.0
MIN_INTERVAL_SECONDS = 5.0
MAX_INTERVAL_SECONDS = 3600.0


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class PreferencesSync:
    """Polls the auth-server for site-saved preferences and applies them."""

    def __init__(self, bot: "TTSBot", *, warn_interval: float = WARN_INTERVAL_SECONDS):
        self.bot = bot
        self.warn_interval = warn_interval
        self._task: asyncio.Task[None] | None = None
        self._last_warning_at: float | None = None
        self._last_warning: str | None = None

    # -------------------------------------------------------------- properties
    @property
    def url(self) -> str:
        raw = getattr(self.bot.config, "auth_server_url", None) or ""
        return str(raw).strip().rstrip("/")

    @property
    def secret(self) -> str:
        raw = getattr(self.bot.config, "bot_sync_secret", None) or ""
        return str(raw).strip()

    @property
    def interval(self) -> float:
        raw = getattr(self.bot.config, "auth_sync_interval_seconds", DEFAULT_INTERVAL_SECONDS)
        if not _is_number(raw):
            return DEFAULT_INTERVAL_SECONDS
        return min(MAX_INTERVAL_SECONDS, max(MIN_INTERVAL_SECONDS, float(raw)))

    @property
    def enabled(self) -> bool:
        return bool(
            self.url and self.secret and self.url.startswith(("http://", "https://"))
        )

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if not self.enabled:
            log.info(
                "Preference sync disabled (set AUTH_SERVER_URL and BOT_SYNC_SECRET to enable)"
            )
            return
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run(), name="legere-prefs-sync")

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
            log.exception("Preference sync task crashed")

    async def _run(self) -> None:
        while True:
            await self.poll_once()
            await asyncio.sleep(self.interval)

    # ------------------------------------------------------------------ helpers
    def _warn(self, message: str) -> None:
        now = time.monotonic()
        if self._last_warning_at is not None and now - self._last_warning_at < self.warn_interval:
            return
        self._last_warning_at = now
        self._last_warning = message
        log.warning("%s", message)

    async def _cursor(self) -> int:
        raw = await self.bot.db.get_meta(META_KEY)
        if raw is None:
            return 0
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            return 0
        return value if value > 0 else 0

    async def _fetch(self, cursor: int) -> dict[str, Any] | None:
        url = f"{self.url}/api/bot/preferences?since={cursor}"
        headers = {"X-Bot-Secret": self.secret, "Accept": "application/json"}
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
        session = getattr(self.bot, "session", None)
        temp_session: aiohttp.ClientSession | None = None
        if session is None or getattr(session, "closed", False):
            temp_session = aiohttp.ClientSession(timeout=timeout)
            session = temp_session
        try:
            async with session.get(url, headers=headers, timeout=timeout) as response:
                if response.status != 200:
                    self._warn(
                        f"Preference sync got HTTP {response.status} from the auth server; "
                        "will retry"
                    )
                    return None
                try:
                    data = await response.json(content_type=None)
                except Exception as exc:
                    self._warn(f"Preference sync got invalid JSON from the auth server: {exc}")
                    return None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._warn(f"Preference sync request failed: {exc}")
            return None
        finally:
            if temp_session is not None:
                await temp_session.close()

        if not isinstance(data, dict) or data.get("ok") is not True:
            self._warn("Preference sync received an unexpected response from the auth server")
            return None
        revision = data.get("revision")
        preferences = data.get("preferences")
        if not _is_int(revision) or revision < 0 or not isinstance(preferences, list):
            self._warn("Preference sync response is missing revision/preferences")
            return None
        return {"revision": revision, "preferences": preferences}

    @staticmethod
    def _parse_preset_fields(catalog: Any, mode: str, raw: dict[str, Any]) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        if "voice" in raw:
            value = raw["voice"]
            if value is None or value == "":
                fields["voice"] = None
            elif isinstance(value, str):
                resolved = catalog.resolve_voice(mode, value)
                if resolved is not None:
                    fields["voice"] = resolved
        if "speaking_rate" in raw:
            value = raw["speaking_rate"]
            if value is None or value == "":
                fields["speaking_rate"] = None
            elif _is_number(value):
                low, _default, high, _kind = SPEAKING_RATE_INFO[mode]
                rate = float(value)
                if low <= rate <= high:
                    fields["speaking_rate"] = rate
        if mode == "edge":
            if "pitch" in raw:
                value = raw["pitch"]
                if value is None or value == "":
                    fields["pitch"] = None
                elif _is_int(value) and PITCH_RANGE[0] <= value <= PITCH_RANGE[1]:
                    fields["pitch"] = int(value)
            if "volume" in raw:
                value = raw["volume"]
                if value is None or value == "":
                    fields["volume"] = None
                elif _is_int(value) and VOLUME_RANGE[0] <= value <= VOLUME_RANGE[1]:
                    fields["volume"] = int(value)
        return fields

    async def _apply_entry(self, entry: Any) -> bool:
        if not isinstance(entry, dict):
            return False
        raw_user = entry.get("userId")
        if not isinstance(raw_user, str) or not raw_user.isdigit() or not (1 <= len(raw_user) <= 25):
            return False
        user_id = int(raw_user)
        db = self.bot.db
        changed = False

        if "mode" in entry:
            raw_mode = entry.get("mode")
            if raw_mode is None or raw_mode == "":
                await db.update_user(user_id, voice_mode=None)
                changed = True
            elif isinstance(raw_mode, str):
                mode = normalize_mode(raw_mode)
                if mode is not None:
                    await db.update_user(user_id, voice_mode=mode)
                    changed = True

        presets = entry.get("presets")
        if isinstance(presets, dict):
            for mode in MODES:
                raw_preset = presets.get(mode)
                if not isinstance(raw_preset, dict):
                    continue
                fields = self._parse_preset_fields(self.bot.catalog, mode, raw_preset)
                if fields:
                    await db.update_user_voice(user_id, mode, **fields)
                    changed = True
        return changed

    # --------------------------------------------------------------------- poll
    async def poll_once(self) -> bool:
        """Fetch and apply pending preferences. Returns True when the poll succeeded."""
        if not self.enabled:
            return False
        try:
            cursor = await self._cursor()
        except Exception as exc:
            self._warn(f"Preference sync could not read its cursor: {exc}")
            return False
        payload = await self._fetch(cursor)
        if payload is None:
            return False

        revision: int = payload["revision"]
        applied = 0
        for entry in payload["preferences"]:
            try:
                if await self._apply_entry(entry):
                    applied += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._warn(f"Preference sync skipped a malformed entry: {exc}")

        try:
            await self.bot.db.set_meta(META_KEY, str(revision))
        except Exception as exc:
            self._warn(f"Preference sync could not save its cursor: {exc}")
            return False
        if applied:
            log.info(
                "Applied %d voice preference update(s) from the site (revision %d)",
                applied,
                revision,
            )
        return True
