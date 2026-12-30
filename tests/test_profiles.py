"""Tests for effective mode/profile resolution."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ttsbot.catalog import Catalog
from ttsbot.database import Database
from ttsbot.profiles import effective_mode, resolve_mode, resolve_profile

GUILD = 100
USER = 200


class FakeBot:
    def __init__(self, db: Database, catalog: Catalog, *, gtts_disabled: bool = False):
        self.db = db
        self.catalog = catalog
        self.gtts_disabled = gtts_disabled


@pytest.fixture
async def bot(tmp_path, db):
    catalog = Catalog(tmp_path / "catalog", refresh_hours=0.0)
    catalog.espeak_binary = None
    return FakeBot(db, catalog)


@pytest.mark.parametrize(
    "user_mode, guild_mode, disabled, expected",
    [
        (None, None, False, "edge"),
        ("gtts", None, False, "gtts"),
        (None, "gtts", False, "gtts"),
        ("edge", "gtts", False, "edge"),
        ("gtts", "edge", False, "gtts"),
        ("polly", None, False, "edge"),
        ("gcloud", None, False, "edge"),
        ("gtts", None, True, "edge"),
        (None, "gtts", True, "edge"),
        ("nonsense", "nonsense", False, "edge"),
        (None, "espeak", False, "espeak"),
        ("espeak", "gtts", False, "espeak"),
        ("gtts", "espeak", True, "edge"),
    ],
)
def test_effective_mode(user_mode, guild_mode, disabled, expected):
    assert (
        effective_mode(user_mode, guild_mode, gtts_disabled=disabled) == expected
    )


async def test_resolve_mode_default_is_edge(bot):
    assert await resolve_mode(bot, USER) == "edge"
    assert await resolve_mode(bot, USER, GUILD) == "edge"


async def test_resolve_mode_uses_guild_and_user_overrides(bot):
    await bot.db.update_guild(GUILD, voice_mode="gtts")
    assert await resolve_mode(bot, USER, GUILD) == "gtts"
    assert await resolve_mode(bot, USER) == "edge"  # no guild context

    await bot.db.update_user(USER, voice_mode="edge")
    assert await resolve_mode(bot, USER, GUILD) == "edge"

    await bot.db.update_user(USER, voice_mode="gtts")
    await bot.db.update_guild(GUILD, voice_mode="edge")
    assert await resolve_mode(bot, USER, GUILD) == "gtts"


async def test_resolve_mode_gtts_disabled_falls_back_to_edge(bot):
    await bot.db.update_user(USER, voice_mode="gtts")
    bot.gtts_disabled = True
    assert await resolve_mode(bot, USER, GUILD) == "edge"


async def test_resolve_mode_espeak_without_binary_falls_back_to_edge(bot):
    await bot.db.update_user(USER, voice_mode="espeak")
    assert await resolve_mode(bot, USER, GUILD) == "edge"
    bot.catalog.espeak_binary = "espeak-ng"
    assert await resolve_mode(bot, USER, GUILD) == "espeak"


async def test_resolve_profile_defaults(bot):
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.mode == "edge"
    assert profile.voice == "en-US-AriaNeural"
    assert profile.rate == 1.0
    assert profile.pitch == 0
    assert profile.volume == 0


async def test_resolve_profile_voice_precedence(bot):
    await bot.db.update_guild(GUILD, voice_mode="edge")
    await bot.db.set_guild_voice(GUILD, "edge", "en-US-AriaNeural")
    assert (await resolve_profile(bot, USER, GUILD)).voice == "en-US-AriaNeural"

    # user voice wins over guild voice
    await bot.db.update_user_voice(USER, "edge", voice="en-US-GuyNeural")
    assert (await resolve_profile(bot, USER, GUILD)).voice == "en-US-GuyNeural"

    # invalid stored voice falls back to the default voice
    await bot.db.update_user_voice(USER, "edge", voice="not-a-real-voice")
    assert (await resolve_profile(bot, USER, GUILD)).voice == "en-US-AriaNeural"


async def test_resolve_profile_gtts_guild_voice(bot):
    await bot.db.update_guild(GUILD, voice_mode="gtts")
    await bot.db.set_guild_voice(GUILD, "gtts", "pt")
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.mode == "gtts"
    assert profile.voice == "pt"
    assert profile.rate == 1.0


async def test_resolve_profile_ignores_other_mode_user_voice(bot):
    await bot.db.update_guild(GUILD, voice_mode="edge")
    await bot.db.update_user_voice(USER, "gtts", voice="pt", speaking_rate=2.0, pitch=10, volume=20)
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.mode == "edge"
    assert profile.voice == "en-US-AriaNeural"
    assert profile.rate == 1.0
    assert profile.pitch == 0
    assert profile.volume == 0


async def test_resolve_profile_tuning_is_clamped(bot):
    await bot.db.update_user_voice(USER, "edge", speaking_rate=10.0, pitch=999, volume=-999)
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.rate == 4.0
    assert profile.pitch == 50
    assert profile.volume == -90

    await bot.db.update_user_voice(USER, "edge", speaking_rate=0.01, pitch=-999, volume=999)
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.rate == 0.25
    assert profile.pitch == -50
    assert profile.volume == 100

    await bot.db.update_user_voice(USER, "edge", speaking_rate=1.5, pitch=12, volume=-30)
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.rate == 1.5
    assert profile.pitch == 12
    assert profile.volume == -30


async def test_resolve_profile_accepts_prefetched_guild_settings(bot):
    settings = await bot.db.get_guild(GUILD)
    settings.voice_mode = "gtts"
    profile = await resolve_profile(bot, USER, guild_settings=settings)
    assert profile.mode == "gtts"
    assert profile.voice == "en"  # no guild id -> default gtts voice


async def test_resolve_profile_espeak_rate_defaults(bot):
    bot.catalog.espeak_binary = "espeak-ng"
    await bot.db.update_user(USER, voice_mode="espeak")
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.mode == "espeak"
    assert profile.voice == "en"
    assert profile.rate == 150.0

    await bot.db.update_user_voice(USER, "espeak", voice="pt-br", speaking_rate=500.0)
    profile = await resolve_profile(bot, USER, GUILD)
    assert profile.voice == "pt-br"
    assert profile.rate == 450.0
