"""Environment based configuration for the bot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _parse_int(value: str | None, default: int) -> int:
    parsed = _parse_optional_int(value)
    return default if parsed is None else parsed


def _parse_float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    try:
        return float(value.strip())
    except ValueError:
        return default


def _parse_int_set(value: str | None) -> frozenset[int]:
    if not value:
        return frozenset()
    result: set[int] = set()
    for chunk in value.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            result.add(int(chunk))
    return frozenset(result)


@dataclass(frozen=True)
class Config:
    token: str
    bot_name: str = "Legere Bot"
    prefix: str = "-"
    owner_ids: frozenset[int] = frozenset()
    dev_guild_id: int | None = None
    ffmpeg_path: str = "ffmpeg"
    espeak_path: str | None = None
    data_dir: Path = Path("data")
    cache_max_mb: int = 256
    support_server_invite: str | None = None
    log_level: str = "INFO"
    edge_refresh_hours: float = 24.0

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ttsbot.db"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls, base_dir: Path | None = None, *, load_dotenv_file: bool = True) -> "Config":
        if base_dir is None:
            base_dir = Path(__file__).resolve().parent.parent
        if load_dotenv_file:
            load_dotenv(base_dir / ".env", override=False)

        data_dir_raw = os.getenv("DATA_DIR", "").strip() or "data"
        data_dir = Path(data_dir_raw)
        if not data_dir.is_absolute():
            data_dir = base_dir / data_dir

        espeak_path = os.getenv("ESPEAK_PATH", "").strip() or None
        support_invite = os.getenv("SUPPORT_SERVER_INVITE", "").strip() or None

        return cls(
            token=os.getenv("DISCORD_TOKEN", "").strip(),
            bot_name=os.getenv("BOT_NAME", "").strip() or "Legere Bot",
            prefix=os.getenv("PREFIX", "-").strip() or "-",
            owner_ids=_parse_int_set(os.getenv("OWNER_IDS")),
            dev_guild_id=_parse_optional_int(os.getenv("DEV_GUILD_ID")),
            ffmpeg_path=os.getenv("FFMPEG_PATH", "").strip() or "ffmpeg",
            espeak_path=espeak_path,
            data_dir=data_dir,
            cache_max_mb=max(16, _parse_int(os.getenv("CACHE_MAX_MB"), 256)),
            support_server_invite=support_invite,
            log_level=(os.getenv("LOG_LEVEL", "INFO").strip() or "INFO").upper(),
            edge_refresh_hours=max(0.0, _parse_float(os.getenv("EDGE_VOICES_REFRESH_HOURS"), 24.0)),
        )
