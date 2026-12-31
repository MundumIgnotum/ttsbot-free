"""Tests for the SQLite persistence layer."""

from __future__ import annotations

import pytest

from ttsbot.database import Database

GUILD = 1234567890
USER = 987654321


async def test_defaults_for_new_guild(db):
    settings = await db.get_guild(GUILD)
    assert settings.guild_id == GUILD
    assert settings.channel is None
    assert settings.required_role is None
    assert settings.xsaid is True
    assert settings.auto_join is False
    assert settings.bot_ignore is True
    assert settings.skip_emoji is False
    assert settings.to_translate is False
    assert settings.require_voice is True
    assert settings.text_in_voice is False
    assert settings.audience_ignore is True
    assert settings.msg_length == 30
    assert settings.repeated_chars == 0
    assert settings.char_limit == 1500
    assert settings.queue_limit == 20
    assert settings.prefix == "-"
    assert settings.target_lang is None
    assert settings.required_prefix is None
    assert settings.voice_mode == "edge"


async def test_get_guild_is_idempotent(db):
    first = await db.get_guild(GUILD)
    settings = await db.update_guild(GUILD, msg_length=99, auto_join=True)
    second = await db.get_guild(GUILD)
    assert second.msg_length == 99
    assert second.auto_join is True
    assert first.guild_id == second.guild_id


async def test_update_guild_roundtrip_all_fields(db):
    await db.update_guild(
        GUILD,
        channel=111,
        required_role=222,
        xsaid=False,
        auto_join=True,
        bot_ignore=False,
        skip_emoji=True,
        to_translate=True,
        require_voice=False,
        text_in_voice=True,
        audience_ignore=False,
        msg_length=0,
        repeated_chars=4,
        char_limit=0,
        queue_limit=0,
        prefix="!",
        target_lang="pt",
        required_prefix="tts",
        voice_mode="gtts",
    )
    settings = await db.get_guild(GUILD)
    assert settings.channel == 111
    assert settings.required_role == 222
    assert settings.xsaid is False
    assert settings.auto_join is True
    assert settings.bot_ignore is False
    assert settings.skip_emoji is True
    assert settings.to_translate is True
    assert settings.require_voice is False
    assert settings.text_in_voice is True
    assert settings.audience_ignore is False
    assert settings.msg_length == 0
    assert settings.repeated_chars == 4
    assert settings.char_limit == 0
    assert settings.queue_limit == 0
    assert settings.prefix == "!"
    assert settings.target_lang == "pt"
    assert settings.required_prefix == "tts"
    assert settings.voice_mode == "gtts"

    # Partial update keeps other fields, and None resets nullable fields.
    await db.update_guild(GUILD, msg_length=60, channel=None, required_role=None, target_lang=None, required_prefix=None)
    settings = await db.get_guild(GUILD)
    assert settings.msg_length == 60
    assert settings.channel is None
    assert settings.required_role is None
    assert settings.target_lang is None
    assert settings.required_prefix is None
    assert settings.char_limit == 0
    assert settings.prefix == "!"


async def test_update_guild_unknown_field_raises(db):
    with pytest.raises(ValueError):
        await db.update_guild(GUILD, nope=1)


async def test_update_guild_without_fields_creates_row(db):
    await db.update_guild(GUILD)
    settings = await db.get_guild(GUILD)
    assert settings.guild_id == GUILD


async def test_user_defaults_and_updates(db):
    info = await db.get_user(USER)
    assert info.user_id == USER
    assert info.bot_banned is False
    assert info.voice_mode is None

    await db.update_user(USER, bot_banned=True)
    info = await db.get_user(USER)
    assert info.bot_banned is True
    assert info.voice_mode is None

    await db.update_user(USER, voice_mode="gtts")
    info = await db.get_user(USER)
    assert info.bot_banned is True
    assert info.voice_mode == "gtts"

    await db.update_user(USER, bot_banned=False, voice_mode=None)
    info = await db.get_user(USER)
    assert info.bot_banned is False
    assert info.voice_mode is None

    with pytest.raises(ValueError):
        await db.update_user(USER, nope=True)


async def test_guild_voice_crud(db):
    assert await db.get_guild_voice(GUILD, "edge") is None
    await db.set_guild_voice(GUILD, "edge", "en-US-GuyNeural")
    assert await db.get_guild_voice(GUILD, "edge") == "en-US-GuyNeural"
    assert await db.get_guild_voice(GUILD, "gtts") is None

    await db.set_guild_voice(GUILD, "edge", "en-US-AriaNeural")
    assert await db.get_guild_voice(GUILD, "edge") == "en-US-AriaNeural"

    await db.set_guild_voice(GUILD, "gtts", "pt")
    assert await db.get_guild_voice(GUILD, "gtts") == "pt"

    await db.set_guild_voice(GUILD, "edge", None)
    assert await db.get_guild_voice(GUILD, "edge") is None
    assert await db.get_guild_voice(GUILD, "gtts") == "pt"


async def test_user_voice_crud_and_partial_updates(db):
    voice = await db.get_user_voice(USER, "edge")
    assert voice.voice is None
    assert voice.speaking_rate is None
    assert voice.pitch is None
    assert voice.volume is None

    await db.update_user_voice(USER, "edge", voice="en-US-GuyNeural")
    await db.update_user_voice(USER, "edge", pitch=10)
    await db.update_user_voice(USER, "edge", volume=-20)
    await db.update_user_voice(USER, "edge", speaking_rate=1.5)

    voice = await db.get_user_voice(USER, "edge")
    assert voice.voice == "en-US-GuyNeural"
    assert voice.pitch == 10
    assert voice.volume == -20
    assert voice.speaking_rate == 1.5

    # Other modes are stored separately.
    other = await db.get_user_voice(USER, "gtts")
    assert other.voice is None

    # Resetting voice keeps tuning, resetting pitch works with None.
    await db.update_user_voice(USER, "edge", voice=None, pitch=None)
    voice = await db.get_user_voice(USER, "edge")
    assert voice.voice is None
    assert voice.pitch is None
    assert voice.volume == -20
    assert voice.speaking_rate == 1.5

    with pytest.raises(ValueError):
        await db.update_user_voice(USER, "edge", nope=1)


async def test_nicknames(db):
    assert await db.get_nickname(GUILD, USER) is None
    await db.set_nickname(GUILD, USER, "Ally")
    assert await db.get_nickname(GUILD, USER) == "Ally"
    await db.set_nickname(GUILD, USER, "Al")
    assert await db.get_nickname(GUILD, USER) == "Al"
    await db.delete_nickname(GUILD, USER)
    assert await db.get_nickname(GUILD, USER) is None
    await db.set_nickname(GUILD, USER, "Again")
    await db.set_nickname(GUILD, USER, None)
    assert await db.get_nickname(GUILD, USER) is None


async def test_operations_before_connect_raise(tmp_path):
    database = Database(tmp_path / "never.db")
    with pytest.raises(RuntimeError):
        await database.get_guild(GUILD)
    await database.close()  # closing a never-connected database is fine


async def test_meta_roundtrip_and_delete(db):
    assert await db.get_meta("prefs_sync_revision") is None
    await db.set_meta("prefs_sync_revision", "0")
    assert await db.get_meta("prefs_sync_revision") == "0"
    await db.set_meta("prefs_sync_revision", "7")
    assert await db.get_meta("prefs_sync_revision") == "7"
    await db.set_meta("other", "x")
    assert await db.get_meta("prefs_sync_revision") == "7"
    await db.set_meta("prefs_sync_revision", None)
    assert await db.get_meta("prefs_sync_revision") is None
    assert await db.get_meta("other") == "x"


async def test_meta_survives_reconnect(tmp_path):
    path = tmp_path / "meta.db"
    first = Database(path)
    await first.connect()
    await first.set_meta("prefs_sync_revision", "42")
    await first.close()

    second = Database(path)
    await second.connect()
    try:
        assert await second.get_meta("prefs_sync_revision") == "42"
    finally:
        await second.close()
