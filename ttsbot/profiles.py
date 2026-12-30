"""Resolution of the effective voice/mode/speed settings for a user in a guild."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .catalog import (
    DEFAULT_MODE,
    PITCH_RANGE,
    SPEAKING_RATE_INFO,
    VOLUME_RANGE,
    normalize_mode,
)
from .database import GuildSettings

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot


@dataclass(frozen=True)
class TTSProfile:
    mode: str
    voice: str
    rate: float
    pitch: int
    volume: int


def effective_mode(user_mode: str | None, guild_mode: str | None, *, gtts_disabled: bool = False) -> str:
    mode = normalize_mode(user_mode) if user_mode else None
    if mode is None and guild_mode:
        mode = normalize_mode(guild_mode)
    if mode is None:
        mode = DEFAULT_MODE
    if mode == "gtts" and gtts_disabled:
        # gTTS was disabled by the owner: fall back to the better free Edge voices.
        mode = "edge"
    return mode


def _available_mode(bot: "TTSBot", mode: str) -> str:
    """Fall back to Edge when the selected local engine is not installed."""
    if mode == "espeak" and not getattr(getattr(bot, "catalog", None), "espeak_binary", None):
        return "edge"
    return mode


async def resolve_mode(
    bot: "TTSBot", user_id: int, guild_id: int | None = None
) -> str:
    user = await bot.db.get_user(user_id)
    guild_mode: str | None = None
    if guild_id is not None:
        guild = await bot.db.get_guild(guild_id)
        guild_mode = guild.voice_mode
    mode = effective_mode(
        user.voice_mode, guild_mode, gtts_disabled=getattr(bot, "gtts_disabled", False)
    )
    return _available_mode(bot, mode)


async def resolve_profile(
    bot: "TTSBot",
    user_id: int,
    guild_id: int | None = None,
    guild_settings: GuildSettings | None = None,
) -> TTSProfile:
    if guild_settings is None and guild_id is not None:
        guild_settings = await bot.db.get_guild(guild_id)

    user = await bot.db.get_user(user_id)
    guild_mode = guild_settings.voice_mode if guild_settings is not None else None
    mode = effective_mode(
        user.voice_mode, guild_mode, gtts_disabled=getattr(bot, "gtts_disabled", False)
    )
    mode = _available_mode(bot, mode)

    catalog = bot.catalog
    user_voice = await bot.db.get_user_voice(user_id, mode)

    voice: str | None = user_voice.voice
    if not voice and guild_id is not None:
        voice = await bot.db.get_guild_voice(guild_id, mode)

    resolved: str | None = None
    if voice:
        resolved = catalog.resolve_voice(mode, voice)
    if not resolved:
        resolved = catalog.default_voice(mode)

    low, default, high, _ = SPEAKING_RATE_INFO[mode]
    rate = user_voice.speaking_rate if user_voice.speaking_rate is not None else default
    rate = max(low, min(high, float(rate)))

    pitch = user_voice.pitch if user_voice.pitch is not None else 0
    pitch = max(PITCH_RANGE[0], min(PITCH_RANGE[1], int(pitch)))

    volume = user_voice.volume if user_voice.volume is not None else 0
    volume = max(VOLUME_RANGE[0], min(VOLUME_RANGE[1], int(volume)))

    return TTSProfile(mode=mode, voice=resolved, rate=float(rate), pitch=pitch, volume=volume)
