"""SQLite persistence layer (replaces the PostgreSQL database of the original bot)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from .catalog import DEFAULT_MODE, DEFAULT_VOICES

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

    async def delete_nickname(self, guild_id: int, user_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM nicknames WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        await self.conn.commit()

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
