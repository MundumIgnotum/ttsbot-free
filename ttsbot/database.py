"""SQLite persistence layer (replaces the PostgreSQL database of the original bot).

Every write to a settings table (guilds, guild_voice, userinfo, user_voice and
nicknames) is also recorded in the ``sync_changes`` journal when sync is
enabled (``enable_sync``): one row per field with a hybrid logical clock stamp
and the name of the server that wrote it. That journal is what the servers
exchange in ``ttsbot/settings_sync.py``: a server that does not have a value
gets it from one that does, and when more than one server has a value the most
recent stamp wins (ties broken by the server name). Removing a value is stored
as a tombstone (``value = None``) so deletions also replicate.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from .catalog import (
    DEFAULT_MODE,
    DEFAULT_VOICES,
    MODES,
    PITCH_RANGE,
    SPEAKING_RATE_INFO,
    VOLUME_RANGE,
    normalize_mode,
)

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS guilds (
    guild_id        INTEGER PRIMARY KEY,
    channel         INTEGER,
    required_role   INTEGER,
    xsaid           INTEGER NOT NULL DEFAULT 1,
    auto_join       INTEGER NOT NULL DEFAULT 0,
    bot_ignore      INTEGER NOT NULL DEFAULT 1,
    skip_emoji      INTEGER NOT NULL DEFAULT 0,
    to_translate    INTEGER NOT NULL DEFAULT 0,
    require_voice   INTEGER NOT NULL DEFAULT 1,
    text_in_voice   INTEGER NOT NULL DEFAULT 0,
    audience_ignore INTEGER NOT NULL DEFAULT 1,
    msg_length      INTEGER NOT NULL DEFAULT 30,
    repeated_chars  INTEGER NOT NULL DEFAULT 0,
    char_limit      INTEGER NOT NULL DEFAULT 1500,
    queue_limit     INTEGER NOT NULL DEFAULT 20,
    prefix          TEXT    NOT NULL DEFAULT '-',
    target_lang     TEXT,
    required_prefix TEXT,
    voice_mode      TEXT    NOT NULL DEFAULT 'edge'
);

CREATE TABLE IF NOT EXISTS userinfo (
    user_id    INTEGER PRIMARY KEY,
    bot_banned INTEGER NOT NULL DEFAULT 0,
    voice_mode TEXT
);

CREATE TABLE IF NOT EXISTS guild_voice (
    guild_id INTEGER NOT NULL,
    mode     TEXT    NOT NULL,
    voice    TEXT    NOT NULL,
    PRIMARY KEY (guild_id, mode)
);

CREATE TABLE IF NOT EXISTS user_voice (
    user_id       INTEGER NOT NULL,
    mode          TEXT    NOT NULL,
    voice         TEXT,
    speaking_rate REAL,
    pitch         INTEGER,
    volume        INTEGER,
    PRIMARY KEY (user_id, mode)
);

CREATE TABLE IF NOT EXISTS nicknames (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    name     TEXT,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS sync_changes (
    entity TEXT    NOT NULL,
    "key"  TEXT    NOT NULL,
    field  TEXT    NOT NULL,
    value  TEXT,
    stamp  INTEGER NOT NULL,
    origin TEXT    NOT NULL,
    PRIMARY KEY (entity, "key", field)
);
"""

GUILD_BOOL_FIELDS = frozenset(
    {
        "xsaid",
        "auto_join",
        "bot_ignore",
        "skip_emoji",
        "to_translate",
        "require_voice",
        "text_in_voice",
        "audience_ignore",
    }
)

GUILD_FIELDS = frozenset(
    {
        "channel",
        "required_role",
        "xsaid",
        "auto_join",
        "bot_ignore",
        "skip_emoji",
        "to_translate",
        "require_voice",
        "text_in_voice",
        "audience_ignore",
        "msg_length",
        "repeated_chars",
        "char_limit",
        "queue_limit",
        "prefix",
        "target_lang",
        "required_prefix",
        "voice_mode",
    }
)

USER_FIELDS = frozenset({"bot_banned", "voice_mode"})
USER_VOICE_FIELDS = frozenset({"voice", "speaking_rate", "pitch", "volume"})
GUILD_VOICE_FIELDS = frozenset({"voice"})
NICKNAME_FIELDS = frozenset({"name"})

SYNC_ENTITIES = frozenset({"guild", "guild_voice", "user", "user_voice", "nickname"})
SYNC_FIELDS: dict[str, frozenset[str]] = {
    "guild": GUILD_FIELDS,
    "guild_voice": GUILD_VOICE_FIELDS,
    "user": USER_FIELDS,
    "user_voice": USER_VOICE_FIELDS,
    "nickname": NICKNAME_FIELDS,
}

# Defaults of a brand new guild row (used to seed the sync journal with the
# values that were configured before sync existed).
GUILD_DEFAULTS: dict[str, Any] = {
    "channel": None,
    "required_role": None,
    "xsaid": True,
    "auto_join": False,
    "bot_ignore": True,
    "skip_emoji": False,
    "to_translate": False,
    "require_voice": True,
    "text_in_voice": False,
    "audience_ignore": True,
    "msg_length": 30,
    "repeated_chars": 0,
    "char_limit": 1500,
    "queue_limit": 20,
    "prefix": "-",
    "target_lang": None,
    "required_prefix": None,
    "voice_mode": DEFAULT_MODE,
}

SYNC_SEEDED_META = "settings_sync_seeded"
_MAX_INT = 2**31 - 1


def _is_plain_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _parse_ids(key: str, count: int) -> list[int] | None:
    """Parse a ``"123"`` or ``"123:edge"`` style key into positive snowflake ids."""
    parts = key.split(":")
    if len(parts) != count:
        return None
    ids: list[int] = []
    for part in parts:
        if not part.isdigit() or not (1 <= len(part) <= 25):
            return None
        number = int(part)
        if number <= 0:
            return None
        ids.append(number)
    return ids


def _split_mode_key(key: str) -> tuple[int, str] | None:
    parts = key.split(":")
    if len(parts) != 2:
        return None
    ids = _parse_ids(parts[0], 1)
    if ids is None or parts[1] not in MODES:
        return None
    return ids[0], parts[1]


def _normalize_bool(value: Any) -> tuple[bool, Any]:
    if isinstance(value, bool):
        return True, int(value)
    if _is_plain_int(value) and value in (0, 1):
        return True, int(value)
    return False, None


def normalize_change_value(
    entity: str, key: str, field: str, value: Any
) -> tuple[bool, Any]:
    """Validate a value for ``(entity, key, field)`` from another server.

    Returns ``(True, normalized_value)`` or ``(False, None)`` when the entry is
    malformed (wrong entity/field, key or type) and must be ignored.
    """
    if entity == "guild":
        if _parse_ids(key, 1) is None or field not in GUILD_FIELDS:
            return False, None
        if field in GUILD_BOOL_FIELDS:
            return _normalize_bool(value)
        if field in ("channel", "required_role"):
            if value is None:
                return True, None
            if _is_plain_int(value) and 0 < value < 2**63:
                return True, int(value)
            return False, None
        if field in ("msg_length", "repeated_chars", "char_limit", "queue_limit"):
            if _is_plain_int(value) and 0 <= value <= _MAX_INT:
                return True, int(value)
            return False, None
        if field == "prefix":
            if isinstance(value, str) and 1 <= len(value) <= 20:
                return True, value
            return False, None
        if field in ("target_lang", "required_prefix"):
            if value is None:
                return True, None
            if isinstance(value, str) and 1 <= len(value) <= 32:
                return True, value
            return False, None
        if field == "voice_mode":
            if isinstance(value, str):
                mode = normalize_mode(value)
                if mode is not None:
                    return True, mode
            return False, None
        return False, None

    if entity == "user":
        if _parse_ids(key, 1) is None or field not in USER_FIELDS:
            return False, None
        if field == "bot_banned":
            return _normalize_bool(value)
        if field == "voice_mode":
            if value is None or value == "":
                return True, None
            if isinstance(value, str):
                mode = normalize_mode(value)
                if mode is not None:
                    return True, mode
            return False, None
        return False, None

    if entity == "guild_voice":
        if field not in GUILD_VOICE_FIELDS or _split_mode_key(key) is None:
            return False, None
        if value is None:
            return True, None
        if isinstance(value, str) and 1 <= len(value.strip()) <= 200:
            return True, value.strip()
        return False, None

    if entity == "user_voice":
        parsed = _split_mode_key(key)
        if field not in USER_VOICE_FIELDS or parsed is None:
            return False, None
        mode = parsed[1]
        if field == "voice":
            if value is None:
                return True, None
            if isinstance(value, str) and 1 <= len(value.strip()) <= 200:
                return True, value.strip()
            return False, None
        if field == "speaking_rate":
            if value is None:
                return True, None
            low, _default, high, _kind = SPEAKING_RATE_INFO[mode]
            if _is_finite_number(value) and low <= float(value) <= high:
                return True, float(value)
            return False, None
        if field == "pitch":
            if value is None:
                return True, None
            if _is_plain_int(value) and PITCH_RANGE[0] <= value <= PITCH_RANGE[1]:
                return True, int(value)
            return False, None
        if field == "volume":
            if value is None:
                return True, None
            if _is_plain_int(value) and VOLUME_RANGE[0] <= value <= VOLUME_RANGE[1]:
                return True, int(value)
            return False, None
        return False, None

    if entity == "nickname":
        if field not in NICKNAME_FIELDS or _parse_ids(key, 2) is None:
            return False, None
        if value is None:
            return True, None
        if isinstance(value, str) and 1 <= len(value) <= 100:
            return True, value
        return False, None

    return False, None


def normalize_change(entry: Any) -> tuple[str, str, str, Any, int, str] | None:
    """Validate one journal entry; returns ``(entity, key, field, value, stamp, origin)``."""
    if not isinstance(entry, dict):
        return None
    entity = entry.get("entity")
    key = entry.get("key")
    field = entry.get("field")
    stamp = entry.get("stamp")
    origin = entry.get("origin")
    if not isinstance(entity, str) or not isinstance(key, str) or not isinstance(field, str):
        return None
    if entity not in SYNC_ENTITIES or field not in SYNC_FIELDS[entity]:
        return None
    if not _is_plain_int(stamp) or stamp < 0:
        return None
    if not isinstance(origin, str) or not origin.strip():
        return None
    if "value" not in entry:
        return None
    ok, value = normalize_change_value(entity, key, field, entry.get("value"))
    if not ok:
        return None
    return entity, key, field, value, int(stamp), origin.strip()[:60]


@dataclass
class GuildSettings:
    guild_id: int
    channel: int | None = None
    required_role: int | None = None
    xsaid: bool = True
    auto_join: bool = False
    bot_ignore: bool = True
    skip_emoji: bool = False
    to_translate: bool = False
    require_voice: bool = True
    text_in_voice: bool = False
    audience_ignore: bool = True
    msg_length: int = 30  # seconds, 0 = unlimited
    repeated_chars: int = 0  # 0 = disabled/unlimited
    char_limit: int = 1500  # characters, 0 = unlimited
    queue_limit: int = 20  # pending items, 0 = unlimited
    prefix: str = "-"
    target_lang: str | None = None
    required_prefix: str | None = None
    voice_mode: str = DEFAULT_MODE

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> "GuildSettings":
        return cls(
            guild_id=row["guild_id"],
            channel=row["channel"],
            required_role=row["required_role"],
            xsaid=bool(row["xsaid"]),
            auto_join=bool(row["auto_join"]),
            bot_ignore=bool(row["bot_ignore"]),
            skip_emoji=bool(row["skip_emoji"]),
            to_translate=bool(row["to_translate"]),
            require_voice=bool(row["require_voice"]),
            text_in_voice=bool(row["text_in_voice"]),
            audience_ignore=bool(row["audience_ignore"]),
            msg_length=row["msg_length"],
            repeated_chars=row["repeated_chars"],
            char_limit=row["char_limit"],
            queue_limit=row["queue_limit"],
            prefix=row["prefix"],
            target_lang=row["target_lang"],
            required_prefix=row["required_prefix"],
            voice_mode=row["voice_mode"],
        )


@dataclass
class UserInfo:
    user_id: int
    bot_banned: bool = False
    voice_mode: str | None = None

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> "UserInfo":
        return cls(
            user_id=row["user_id"],
            bot_banned=bool(row["bot_banned"]),
            voice_mode=row["voice_mode"],
        )


@dataclass
class UserVoice:
    user_id: int
    mode: str
    voice: str | None = None
    speaking_rate: float | None = None
    pitch: int | None = None
    volume: int | None = None

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> "UserVoice":
        return cls(
            user_id=row["user_id"],
            mode=row["mode"],
            voice=row["voice"],
            speaking_rate=row["speaking_rate"],
            pitch=row["pitch"],
            volume=row["volume"],
        )


def _db_value(value: Any) -> Any:
    if isinstance(value, bool):
        return int(value)
    return value


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        # Settings sync (off until enable_sync is called).
        self._sync_origin: str | None = None
        self._sync_state_path: Path | None = None
        self._sync_last_stamp = 0

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ------------------------------------------------------------- settings sync
    @property
    def sync_enabled(self) -> bool:
        return self._sync_origin is not None

    @property
    def sync_origin(self) -> str | None:
        return self._sync_origin

    def configure_sync(
        self, origin: str, state_path: Path | str | None = None
    ) -> None:
        """Turn on the change journal for writes made through this connection."""
        origin = (origin or "").strip()[:60]
        if not origin:
            raise ValueError("sync origin must not be empty")
        self._sync_origin = origin
        self._sync_state_path = (
            Path(state_path)
            if state_path is not None
            else self.path.with_name(self.path.name + ".sync.json")
        )
        self._sync_last_stamp = 0
        try:
            data = json.loads(self._sync_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            last = data.get("last_stamp")
            if _is_plain_int(last) and last > 0:
                self._sync_last_stamp = last

    async def enable_sync(
        self, origin: str, state_path: Path | str | None = None
    ) -> None:
        """Configure the journal and seed it with the values already stored."""
        self.configure_sync(origin, state_path)
        await self._backfill_sync_changes()
        await self.sync_clock_to_journal()

    async def sync_clock_to_journal(self) -> int:
        """Raise the clock to at least the highest stamp stored in the journal.

        Needed after restoring a snapshot written by another server: the next
        local change must get a stamp newer than everything already known.
        Returns the resulting ``last_stamp``.
        """
        cursor = await self.conn.execute("SELECT MAX(stamp) FROM sync_changes")
        row = await cursor.fetchone()
        highest = int(row[0]) if row is not None and row[0] is not None else 0
        if highest > self._sync_last_stamp:
            self._sync_last_stamp = highest
            self._persist_sync_clock()
        return self._sync_last_stamp

    def _persist_sync_clock(self) -> None:
        path = self._sync_state_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(
                json.dumps({"last_stamp": self._sync_last_stamp}), encoding="utf-8"
            )
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("Could not save settings sync clock to %s: %s", path, exc)

    def _next_stamp(self) -> int:
        """Hybrid logical clock: always above every stamp seen so far."""
        now_ms = int(time.time() * 1000)
        stamp = max(now_ms, self._sync_last_stamp + 1)
        self._sync_last_stamp = stamp
        self._persist_sync_clock()
        return stamp

    async def _record_changes(
        self, rows: list[tuple[str, str, str, Any]], *, stamp: int | None = None
    ) -> None:
        if not rows or self._sync_origin is None:
            return
        if stamp is None:
            stamp = self._next_stamp()
        origin = self._sync_origin
        await self.conn.executemany(
            'INSERT INTO sync_changes (entity, "key", field, value, stamp, origin) '
            "VALUES (?, ?, ?, ?, ?, ?) "
            'ON CONFLICT(entity, "key", field) DO UPDATE SET '
            "value = excluded.value, stamp = excluded.stamp, origin = excluded.origin",
            [
                (entity, key, field, json.dumps(_db_value(value)), stamp, origin)
                for entity, key, field, value in rows
            ],
        )
        await self.conn.commit()

    async def _seed_changes(self, rows: list[tuple[str, str, str, Any]]) -> None:
        """Seed the journal with values saved before sync existed (stamp 0).

        Stamp 0 means "oldest": any change recorded later on any server wins.
        Existing journal rows are kept.
        """
        if not rows or self._sync_origin is None:
            return
        await self.conn.executemany(
            'INSERT OR IGNORE INTO sync_changes (entity, "key", field, value, stamp, origin) '
            "VALUES (?, ?, ?, ?, 0, ?)",
            [
                (entity, key, field, json.dumps(_db_value(value)), self._sync_origin)
                for entity, key, field, value in rows
            ],
        )
        await self.conn.commit()

    async def _backfill_sync_changes(self) -> None:
        if await self.get_meta(SYNC_SEEDED_META) is not None:
            return
        rows: list[tuple[str, str, str, Any]] = []
        conn = self.conn
        cursor = await conn.execute("SELECT * FROM guilds")
        for row in await cursor.fetchall():
            key = str(row["guild_id"])
            for field, default in GUILD_DEFAULTS.items():
                value = row[field]
                if field in GUILD_BOOL_FIELDS:
                    value = bool(value)
                if value != default:
                    rows.append(("guild", key, field, value))
        cursor = await conn.execute("SELECT guild_id, mode, voice FROM guild_voice")
        for row in await cursor.fetchall():
            rows.append(
                ("guild_voice", f"{row['guild_id']}:{row['mode']}", "voice", row["voice"])
            )
        cursor = await conn.execute("SELECT user_id, bot_banned, voice_mode FROM userinfo")
        for row in await cursor.fetchall():
            key = str(row["user_id"])
            if row["bot_banned"]:
                rows.append(("user", key, "bot_banned", 1))
            if row["voice_mode"] is not None:
                rows.append(("user", key, "voice_mode", row["voice_mode"]))
        cursor = await conn.execute(
            "SELECT user_id, mode, voice, speaking_rate, pitch, volume FROM user_voice"
        )
        for row in await cursor.fetchall():
            key = f"{row['user_id']}:{row['mode']}"
            for field in ("voice", "speaking_rate", "pitch", "volume"):
                if row[field] is not None:
                    rows.append(("user_voice", key, field, row[field]))
        cursor = await conn.execute("SELECT guild_id, user_id, name FROM nicknames")
        for row in await cursor.fetchall():
            if row["name"] is not None:
                rows.append(
                    ("nickname", f"{row['guild_id']}:{row['user_id']}", "name", row["name"])
                )
        await self._seed_changes(rows)
        await self.set_meta(SYNC_SEEDED_META, self._sync_origin or "")
        if rows:
            log.info(
                "Seeded %d saved setting(s) into the settings sync journal (%s)",
                len(rows),
                self._sync_origin,
            )

    async def export_changes(self) -> list[dict[str, Any]]:
        """Return the whole journal (newest last) to send to another server."""
        cursor = await self.conn.execute(
            'SELECT entity, "key", field, value, stamp, origin FROM sync_changes '
            "ORDER BY stamp, origin, entity, \"key\", field"
        )
        entries: list[dict[str, Any]] = []
        for row in await cursor.fetchall():
            raw = row["value"]
            if raw is None:
                value: Any = None
            else:
                try:
                    value = json.loads(raw)
                except ValueError:
                    continue
            entries.append(
                {
                    "entity": row["entity"],
                    "key": row["key"],
                    "field": row["field"],
                    "value": value,
                    "stamp": int(row["stamp"]),
                    "origin": row["origin"],
                }
            )
        return entries

    async def _apply_remote_change(
        self, entity: str, key: str, field: str, value: Any
    ) -> None:
        conn = self.conn
        if entity == "guild":
            guild_id = int(key)
            await conn.execute(
                "INSERT OR IGNORE INTO guilds (guild_id) VALUES (?)", (guild_id,)
            )
            await conn.execute(
                f"UPDATE guilds SET {field} = ? WHERE guild_id = ?",
                (_db_value(value), guild_id),
            )
        elif entity == "user":
            user_id = int(key)
            await conn.execute(
                "INSERT OR IGNORE INTO userinfo (user_id) VALUES (?)", (user_id,)
            )
            await conn.execute(
                f"UPDATE userinfo SET {field} = ? WHERE user_id = ?",
                (_db_value(value), user_id),
            )
        elif entity == "guild_voice":
            guild_part, mode = key.split(":")
            guild_id = int(guild_part)
            if value is None:
                await conn.execute(
                    "DELETE FROM guild_voice WHERE guild_id = ? AND mode = ?",
                    (guild_id, mode),
                )
            else:
                await conn.execute(
                    "INSERT INTO guild_voice (guild_id, mode, voice) VALUES (?, ?, ?) "
                    "ON CONFLICT(guild_id, mode) DO UPDATE SET voice = excluded.voice",
                    (guild_id, mode, value),
                )
        elif entity == "user_voice":
            user_part, mode = key.split(":")
            user_id = int(user_part)
            # The row must exist for the UPDATE to hit (also when resetting a field).
            await conn.execute(
                "INSERT INTO user_voice (user_id, mode) VALUES (?, ?) "
                "ON CONFLICT(user_id, mode) DO NOTHING",
                (user_id, mode),
            )
            await conn.execute(
                f"UPDATE user_voice SET {field} = ? WHERE user_id = ? AND mode = ?",
                (_db_value(value), user_id, mode),
            )
        elif entity == "nickname":
            guild_part, user_part = key.split(":")
            guild_id, user_id = int(guild_part), int(user_part)
            if value is None:
                await conn.execute(
                    "DELETE FROM nicknames WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id),
                )
            else:
                await conn.execute(
                    "INSERT INTO nicknames (guild_id, user_id, name) VALUES (?, ?, ?) "
                    "ON CONFLICT(guild_id, user_id) DO UPDATE SET name = excluded.name",
                    (guild_id, user_id, value),
                )

    async def merge_changes(
        self, entries: Any, *, max_entries: int = 50_000
    ) -> tuple[int, int]:
        """Merge journal entries received from another server.

        For every ``(entity, key, field)`` the entry with the highest
        ``(stamp, origin)`` wins. Returns ``(applied, skipped)`` where
        ``skipped`` counts malformed or older entries that changed nothing.
        """
        if not isinstance(entries, (list, tuple)):
            return 0, 0
        conn = self.conn
        applied = 0
        skipped = 0
        highest = self._sync_last_stamp
        for raw in entries[:max_entries]:
            change = normalize_change(raw)
            if change is None:
                skipped += 1
                continue
            entity, key, field, value, stamp, origin = change
            cursor = await conn.execute(
                'SELECT stamp, origin FROM sync_changes '
                'WHERE entity = ? AND "key" = ? AND field = ?',
                (entity, key, field),
            )
            row = await cursor.fetchone()
            if row is not None and (int(row["stamp"]), str(row["origin"])) >= (
                stamp,
                origin,
            ):
                skipped += 1
                continue
            await self._apply_remote_change(entity, key, field, value)
            await conn.execute(
                'INSERT INTO sync_changes (entity, "key", field, value, stamp, origin) '
                "VALUES (?, ?, ?, ?, ?, ?) "
                'ON CONFLICT(entity, "key", field) DO UPDATE SET '
                "value = excluded.value, stamp = excluded.stamp, origin = excluded.origin",
                (entity, key, field, json.dumps(value), stamp, origin),
            )
            applied += 1
            if stamp > highest:
                highest = stamp
        if applied:
            await conn.commit()
            if highest > self._sync_last_stamp:
                self._sync_last_stamp = highest
                self._persist_sync_clock()
        return applied, skipped

    # ------------------------------------------------------------------ guilds
    async def get_guild(self, guild_id: int) -> GuildSettings:
        conn = self.conn
        cursor = await conn.execute("SELECT * FROM guilds WHERE guild_id = ?", (guild_id,))
        row = await cursor.fetchone()
        if row is None:
            await conn.execute("INSERT OR IGNORE INTO guilds (guild_id) VALUES (?)", (guild_id,))
            await conn.commit()
            cursor = await conn.execute("SELECT * FROM guilds WHERE guild_id = ?", (guild_id,))
            row = await cursor.fetchone()
        return GuildSettings.from_row(row)

    async def update_guild(self, guild_id: int, **fields: Any) -> None:
        unknown = set(fields) - GUILD_FIELDS
        if unknown:
            raise ValueError(f"Unknown guild fields: {sorted(unknown)}")
        if not fields:
            await self.get_guild(guild_id)
            return

        columns = list(fields)
        values = [_db_value(fields[c]) for c in columns]
        insert_cols = ["guild_id", *columns]
        placeholders = ", ".join("?" for _ in insert_cols)
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns)
        sql = (
            f"INSERT INTO guilds ({', '.join(insert_cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(guild_id) DO UPDATE SET {updates}"
        )
        await self.conn.execute(sql, [guild_id, *values])
        await self.conn.commit()
        await self._record_changes(
            [("guild", str(guild_id), c, v) for c, v in zip(columns, values)]
        )

    # ------------------------------------------------------------------- users
    async def get_user(self, user_id: int) -> UserInfo:
        conn = self.conn
        cursor = await conn.execute("SELECT * FROM userinfo WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        if row is None:
            await conn.execute("INSERT OR IGNORE INTO userinfo (user_id) VALUES (?)", (user_id,))
            await conn.commit()
            cursor = await conn.execute("SELECT * FROM userinfo WHERE user_id = ?", (user_id,))
            row = await cursor.fetchone()
        return UserInfo.from_row(row)

    async def update_user(self, user_id: int, **fields: Any) -> None:
        unknown = set(fields) - USER_FIELDS
        if unknown:
            raise ValueError(f"Unknown user fields: {sorted(unknown)}")
        if not fields:
            await self.get_user(user_id)
            return
        columns = list(fields)
        values = [_db_value(fields[c]) for c in columns]
        insert_cols = ["user_id", *columns]
        placeholders = ", ".join("?" for _ in insert_cols)
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns)
        sql = (
            f"INSERT INTO userinfo ({', '.join(insert_cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(user_id) DO UPDATE SET {updates}"
        )
        await self.conn.execute(sql, [user_id, *values])
        await self.conn.commit()
        await self._record_changes(
            [("user", str(user_id), c, v) for c, v in zip(columns, values)]
        )

    # ------------------------------------------------------------- guild voice
    async def get_guild_voice(self, guild_id: int, mode: str) -> str | None:
        cursor = await self.conn.execute(
            "SELECT voice FROM guild_voice WHERE guild_id = ? AND mode = ?", (guild_id, mode)
        )
        row = await cursor.fetchone()
        return row["voice"] if row else None

    async def set_guild_voice(self, guild_id: int, mode: str, voice: str | None) -> None:
        if voice is None:
            await self.conn.execute(
                "DELETE FROM guild_voice WHERE guild_id = ? AND mode = ?", (guild_id, mode)
            )
        else:
            await self.conn.execute(
                "INSERT INTO guild_voice (guild_id, mode, voice) VALUES (?, ?, ?) "
                "ON CONFLICT(guild_id, mode) DO UPDATE SET voice = excluded.voice",
                (guild_id, mode, voice),
            )
        await self.conn.commit()
        await self._record_changes([("guild_voice", f"{guild_id}:{mode}", "voice", voice)])

    # -------------------------------------------------------------- user voice
    async def get_user_voice(self, user_id: int, mode: str) -> UserVoice:
        cursor = await self.conn.execute(
            "SELECT * FROM user_voice WHERE user_id = ? AND mode = ?", (user_id, mode)
        )
        row = await cursor.fetchone()
        if row is None:
            return UserVoice(user_id=user_id, mode=mode)
        return UserVoice.from_row(row)

    async def update_user_voice(self, user_id: int, mode: str, **fields: Any) -> None:
        unknown = set(fields) - USER_VOICE_FIELDS
        if unknown:
            raise ValueError(f"Unknown user voice fields: {sorted(unknown)}")
        if not fields:
            await self.conn.execute(
                "INSERT INTO user_voice (user_id, mode) VALUES (?, ?) "
                "ON CONFLICT(user_id, mode) DO NOTHING",
                (user_id, mode),
            )
            await self.conn.commit()
            return
        columns = list(fields)
        values = [_db_value(fields[c]) for c in columns]
        insert_cols = ["user_id", "mode", *columns]
        placeholders = ", ".join("?" for _ in insert_cols)
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns)
        sql = (
            f"INSERT INTO user_voice ({', '.join(insert_cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(user_id, mode) DO UPDATE SET {updates}"
        )
        await self.conn.execute(sql, [user_id, mode, *values])
        await self.conn.commit()
        await self._record_changes(
            [("user_voice", f"{user_id}:{mode}", c, v) for c, v in zip(columns, values)]
        )

    # --------------------------------------------------------------- nicknames
    async def get_nickname(self, guild_id: int, user_id: int) -> str | None:
        cursor = await self.conn.execute(
            "SELECT name FROM nicknames WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        row = await cursor.fetchone()
        return row["name"] if row else None

    async def set_nickname(self, guild_id: int, user_id: int, name: str | None) -> None:
        if name is None:
            await self.delete_nickname(guild_id, user_id)
            return
        await self.conn.execute(
            "INSERT INTO nicknames (guild_id, user_id, name) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET name = excluded.name",
            (guild_id, user_id, name),
        )
        await self.conn.commit()
        await self._record_changes(
            [("nickname", f"{guild_id}:{user_id}", "name", name)]
        )

    async def delete_nickname(self, guild_id: int, user_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM nicknames WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        await self.conn.commit()
        await self._record_changes(
            [("nickname", f"{guild_id}:{user_id}", "name", None)]
        )

    # -------------------------------------------------------------------- meta
    async def get_meta(self, key: str) -> str | None:
        cursor = await self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,))
        row = await cursor.fetchone()
        return row["value"] if row is not None else None

    async def set_meta(self, key: str, value: str | None) -> None:
        if value is None:
            await self.conn.execute("DELETE FROM meta WHERE key = ?", (key,))
        else:
            await self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        await self.conn.commit()
