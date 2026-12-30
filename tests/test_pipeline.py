"""Tests for the message -> TTS queue pipeline using fake Discord objects."""

from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest

from tests.fakes import (
    FakeGuild,
    FakeMember,
    FakeMessage,
    FakePerms,
    FakeStageChannel,
    FakeTextChannel,
    FakeVoiceChannel,
)
from ttsbot.catalog import Catalog
from ttsbot.pipeline import process_tts_message

GUILD_ID = 100
SETUP_CHANNEL_ID = 200
VOICE_CHANNEL_ID = 300
OTHER_VOICE_ID = 301
AUTHOR_ID = 444
ROLE_ID = 777
BOT_ID = 999


# ------------------------------------------------------------------- fakes
class FakeVC:
    def __init__(self, channel, connected: bool = True):
        self.channel = channel
        self._connected = connected

    def is_connected(self) -> bool:
        return self._connected


class FakePlayer:
    def __init__(self, channel, *, connected: bool = True, closed: bool = False):
        self.vc = FakeVC(channel, connected)
        self.closed = closed
        self.queue: list = []
        self.announce = True

    def is_full(self, limit: int) -> bool:
        return limit > 0 and len(self.queue) >= limit

    def enqueue(self, request) -> bool:
        self.queue.append(request)
        return True

    def should_announce(self, author_id: int) -> bool:
        return self.announce


class FakePlayers:
    def __init__(self):
        self.players: dict[int, FakePlayer] = {}
        self.connect_calls: list[int] = []
        self.disconnected: list[int] = []

    def get(self, guild_id: int):
        return self.players.get(guild_id)

    def active_channel_id(self, guild_id: int):
        player = self.players.get(guild_id)
        if player is None or not player.vc.is_connected() or player.vc.channel is None:
            return None
        return player.vc.channel.id

    async def handle_external_disconnect(self, guild_id: int):
        self.disconnected.append(guild_id)
        self.players.pop(guild_id, None)

    async def ensure_player(self, guild, vc):
        player = FakePlayer(vc.channel)
        self.players[guild.id] = player
        return player

    async def connect(self, guild, channel):
        self.connect_calls.append(channel.id)
        player = FakePlayer(channel)
        self.players[guild.id] = player
        return player, True


class PipelineBot:
    def __init__(self, db, catalog):
        self.db = db
        self.catalog = catalog
        self.gtts_disabled = False
        self.user = SimpleNamespace(id=BOT_ID)
        self.players = FakePlayers()


class Env:
    def __init__(self, bot, guild, text_channel, voice_channel):
        self.bot = bot
        self.guild = guild
        self.text_channel = text_channel
        self.voice_channel = voice_channel

    def voice_state(self, channel=None, *, suppress: bool = False):
        return SimpleNamespace(
            channel=channel, suppress=suppress, self_mute=False, self_deaf=False, mute=False, deaf=False
        )

    def author(self, **overrides) -> FakeMember:
        values = dict(id=AUTHOR_ID, name="alice", guild=self.guild, voice=None, roles=[], bot=False)
        values.update(overrides)
        return FakeMember(**values)

    def message(self, author, channel=None, content="Hello", **kwargs) -> FakeMessage:
        return FakeMessage(
            content, author, self.guild, channel or self.text_channel, **kwargs
        )

    def add_player(self, channel=None, **kwargs) -> FakePlayer:
        player = FakePlayer(channel or self.voice_channel, **kwargs)
        self.bot.players.players[GUILD_ID] = player
        return player


@pytest.fixture
async def env(tmp_path, db):
    catalog = Catalog(tmp_path / "catalog", refresh_hours=0.0)
    catalog.espeak_binary = None
    bot = PipelineBot(db, catalog)
    await db.update_guild(GUILD_ID, channel=SETUP_CHANNEL_ID)
    guild = FakeGuild(GUILD_ID)
    text_channel = FakeTextChannel(SETUP_CHANNEL_ID, guild)
    voice_channel = FakeVoiceChannel(VOICE_CHANNEL_ID, guild)
    guild.text_channels.append(text_channel)
    guild.voice_channels.append(voice_channel)
    return Env(bot, guild, text_channel, voice_channel)


# ------------------------------------------------------------------- tests
async def test_basic_message_is_enqueued(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    message = env.message(author, content="Hello", message_id=555)
    assert await process_tts_message(env.bot, message) is True
    queue = env.bot.players.players[GUILD_ID].queue
    assert len(queue) == 1
    request = queue[0]
    assert request.message_id == 555
    assert request.text == "alice said hello"
    assert request.mode == "edge"
    assert request.voice == "en-US-AriaNeural"
    assert request.rate == 1.0
    assert request.pitch == 0
    assert request.volume == 0
    assert request.max_length == 30
    assert request.translation_lang is None
    assert request.author_id == AUTHOR_ID


async def test_ignores_bot_own_messages(env):
    author = env.author(id=BOT_ID, name="TTS Bot", bot=True, voice=env.voice_state(env.voice_channel))
    env.add_player()
    assert await process_tts_message(env.bot, env.message(author)) is False


async def test_ignores_other_channels(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    other = FakeTextChannel(999, env.guild, name="other")
    assert await process_tts_message(env.bot, env.message(author, channel=other)) is False


async def test_ignores_suppressed_notifications(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    message = env.message(author, suppress_notifications=True)
    assert await process_tts_message(env.bot, message) is False


async def test_ignores_banned_users(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_user(AUTHOR_ID, bot_banned=True)
    assert await process_tts_message(env.bot, env.message(author)) is False


async def test_ignores_messages_without_guild(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    message = env.message(author)
    message.guild = None
    assert await process_tts_message(env.bot, message) is False


async def test_char_limit_and_unlimited(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, char_limit=5)

    assert await process_tts_message(env.bot, env.message(author, content="Hello!")) is False
    assert await process_tts_message(env.bot, env.message(author, content="Hello")) is True

    # 0 / unlimited removes the character limit entirely
    await env.bot.db.update_guild(GUILD_ID, char_limit=0)
    long_content = "Hello! " + ("word " * 500)
    assert await process_tts_message(env.bot, env.message(author, content=long_content)) is True
    queue = env.bot.players.players[GUILD_ID].queue
    assert queue[-1].text.startswith("alice said hello!")
    assert len(queue[-1].text) > 1500


async def test_msg_length_zero_is_passed_as_unlimited(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, msg_length=0)
    assert await process_tts_message(env.bot, env.message(author)) is True
    request = env.bot.players.players[GUILD_ID].queue[-1]
    assert request.max_length == 0

    await env.bot.db.update_guild(GUILD_ID, msg_length=45)
    assert await process_tts_message(env.bot, env.message(author)) is True
    request = env.bot.players.players[GUILD_ID].queue[-1]
    assert request.max_length == 45


async def test_queue_limit_and_unlimited(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    player = env.add_player()
    player.queue.append(object())  # one message already waiting

    await env.bot.db.update_guild(GUILD_ID, queue_limit=1)
    assert await process_tts_message(env.bot, env.message(author)) is False
    assert len(player.queue) == 1

    await env.bot.db.update_guild(GUILD_ID, queue_limit=0)
    assert await process_tts_message(env.bot, env.message(author)) is True
    assert len(player.queue) == 2

    await env.bot.db.update_guild(GUILD_ID, queue_limit=2)
    assert await process_tts_message(env.bot, env.message(author)) is False
    await env.bot.db.update_guild(GUILD_ID, queue_limit=3)
    assert await process_tts_message(env.bot, env.message(author)) is True


async def test_skips_command_prefix_messages(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    assert await process_tts_message(env.bot, env.message(author, content="-join")) is False


async def test_required_prefix_is_required_and_stripped(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, required_prefix="tts")

    assert await process_tts_message(env.bot, env.message(author, content="Hello")) is False
    assert await process_tts_message(env.bot, env.message(author, content="TTS Hello")) is True
    request = env.bot.players.players[GUILD_ID].queue[-1]
    assert request.text == "alice said hello"


async def test_required_role(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, required_role=ROLE_ID)

    assert await process_tts_message(env.bot, env.message(author)) is False

    member_with_role = env.author(
        voice=env.voice_state(env.voice_channel), roles=[SimpleNamespace(id=ROLE_ID)]
    )
    assert await process_tts_message(env.bot, env.message(member_with_role)) is True


async def test_require_voice_true_and_false(env):
    env.add_player()
    other_vc = FakeVoiceChannel(OTHER_VOICE_ID, env.guild, name="Other")

    author_elsewhere = env.author(voice=env.voice_state(other_vc))
    assert await process_tts_message(env.bot, env.message(author_elsewhere)) is False

    await env.bot.db.update_guild(GUILD_ID, require_voice=False)
    assert await process_tts_message(env.bot, env.message(author_elsewhere)) is True


async def test_bot_not_in_voice_and_auto_join_disabled(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    # no player, auto_join defaults to False
    assert await process_tts_message(env.bot, env.message(author)) is False
    assert env.bot.players.connect_calls == []


async def test_auto_join_connects_when_enabled(env):
    env.bot.db.update_guild  # sanity attribute
    await env.bot.db.update_guild(GUILD_ID, auto_join=True)
    author = env.author(voice=env.voice_state(env.voice_channel))

    assert await process_tts_message(env.bot, env.message(author)) is True
    assert env.bot.players.connect_calls == [VOICE_CHANNEL_ID]
    assert len(env.bot.players.players[GUILD_ID].queue) == 1


async def test_auto_join_requires_author_in_voice(env):
    await env.bot.db.update_guild(GUILD_ID, auto_join=True)
    author = env.author(voice=None)
    assert await process_tts_message(env.bot, env.message(author)) is False
    assert env.bot.players.connect_calls == []


async def test_auto_join_respects_timeout_and_permissions(env):
    await env.bot.db.update_guild(GUILD_ID, auto_join=True)
    author = env.author(voice=env.voice_state(env.voice_channel))

    env.guild.me._fake_timed_out = True
    assert await process_tts_message(env.bot, env.message(author)) is False
    env.guild.me._fake_timed_out = False

    env.voice_channel._perms = FakePerms(connect=False)
    assert await process_tts_message(env.bot, env.message(author)) is False
    env.voice_channel._perms = FakePerms(speak=False)
    assert await process_tts_message(env.bot, env.message(author)) is False
    env.voice_channel._perms = FakePerms(view_channel=False)
    assert await process_tts_message(env.bot, env.message(author)) is False
    assert env.bot.players.connect_calls == []

    env.voice_channel._perms = FakePerms()
    assert await process_tts_message(env.bot, env.message(author)) is True
    assert env.bot.players.connect_calls == [VOICE_CHANNEL_ID]


async def test_bot_ignore_behaviour(env):
    bot_author = env.author(name="otherbot", bot=True, voice=None)
    env.add_player()

    # ignored by default
    assert await process_tts_message(env.bot, env.message(bot_author)) is False

    # when bot_ignore is off and the bot is in a voice channel, bots are read
    await env.bot.db.update_guild(GUILD_ID, bot_ignore=False)
    assert await process_tts_message(env.bot, env.message(bot_author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].text == "otherbot said hello"

    # ...but never when TTS Bot isn't in a voice channel
    env.bot.players.players.clear()
    assert await process_tts_message(env.bot, env.message(bot_author)) is False


async def test_repeated_characters_limit(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, repeated_chars=3)

    assert await process_tts_message(env.bot, env.message(author, content="heeeeello")) is True
    request = env.bot.players.players[GUILD_ID].queue[-1]
    assert request.text == "alice said heeello"

    await env.bot.db.update_guild(GUILD_ID, repeated_chars=0)
    assert await process_tts_message(env.bot, env.message(author, content="heeeeello")) is True
    request = env.bot.players.players[GUILD_ID].queue[-1]
    assert request.text == "alice said heeeeello"


async def test_xsaid_false(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, xsaid=False)
    assert await process_tts_message(env.bot, env.message(author, content="Hello")) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].text == "hello"


async def test_xsaid_name_priority(env):
    env.add_player()

    nick_author = env.author(voice=env.voice_state(env.voice_channel), nick="Nick")
    assert await process_tts_message(env.bot, env.message(nick_author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].text == "Nick said hello"

    global_author = env.author(
        voice=env.voice_state(env.voice_channel), global_name="Alice G"
    )
    assert await process_tts_message(env.bot, env.message(global_author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].text == "Alice G said hello"

    await env.bot.db.set_nickname(GUILD_ID, AUTHOR_ID, "Ally")
    assert await process_tts_message(env.bot, env.message(nick_author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].text == "Ally said hello"


async def test_message_with_mention_is_made_safe(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    message = env.message(
        author,
        content="<@777> Hello",
        mentions=[SimpleNamespace(id=777, display_name="Bob")],
    )
    assert await process_tts_message(env.bot, message) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].text == "alice said @bob hello"


async def test_translation_lang_only_when_enabled(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()

    await env.bot.db.update_guild(GUILD_ID, target_lang="pt", to_translate=True)
    assert await process_tts_message(env.bot, env.message(author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].translation_lang == "pt"

    await env.bot.db.update_guild(GUILD_ID, to_translate=False)
    assert await process_tts_message(env.bot, env.message(author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].translation_lang is None

    await env.bot.db.update_guild(GUILD_ID, to_translate=True, target_lang=None)
    assert await process_tts_message(env.bot, env.message(author)) is True
    assert env.bot.players.players[GUILD_ID].queue[-1].translation_lang is None


async def test_forwarded_message_uses_snapshot(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    reference = SimpleNamespace(type=discord.MessageReferenceType.forward)
    snapshot = SimpleNamespace(content="Forwarded Hello", mentions=[], attachments=[])

    message = env.message(author, content="", reference=reference, snapshots=[snapshot])
    assert await process_tts_message(env.bot, message) is True
    request = env.bot.players.players[GUILD_ID].queue[-1]
    assert request.text == "alice forwarded a message that says forwarded hello"


async def test_forwarded_message_without_snapshot_is_ignored(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    reference = SimpleNamespace(type=discord.MessageReferenceType.forward)
    message = env.message(author, content="", reference=reference, snapshots=[])
    assert await process_tts_message(env.bot, message) is False


async def test_forwarded_message_with_required_prefix_matches_original(env):
    # Original bot rejects forwards whenever a required prefix is configured.
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, required_prefix="!")
    reference = SimpleNamespace(type=discord.MessageReferenceType.forward)
    snapshot = SimpleNamespace(content="!hello", mentions=[], attachments=[])
    message = env.message(author, content="", reference=reference, snapshots=[snapshot])
    assert await process_tts_message(env.bot, message) is False


async def test_text_in_voice_requires_author_in_that_channel(env):
    env.add_player()
    voice_as_text = env.voice_channel

    author_elsewhere = env.author(voice=env.voice_state(env.voice_channel))
    # wrong-channel message with text_in_voice disabled is ignored
    assert await process_tts_message(env.bot, env.message(author_elsewhere, channel=voice_as_text)) is False

    await env.bot.db.update_guild(GUILD_ID, text_in_voice=True)
    # author's voice channel == message channel => allowed
    assert await process_tts_message(env.bot, env.message(author_elsewhere, channel=voice_as_text)) is True


async def test_text_in_voice_uses_bot_channel_when_require_voice_off(env):
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, text_in_voice=True, require_voice=False)

    author_no_voice = env.author(voice=None)
    assert await process_tts_message(env.bot, env.message(author_no_voice, channel=env.voice_channel)) is True


async def test_text_in_voice_ignores_other_voice_text_channels(env):
    env.add_player()
    await env.bot.db.update_guild(GUILD_ID, text_in_voice=True)
    other_vc = FakeVoiceChannel(OTHER_VOICE_ID, env.guild, name="Other")
    author = env.author(voice=env.voice_state(other_vc))
    # message is in a voice channel that is neither the author's nor the bot's
    assert await process_tts_message(env.bot, env.message(author, channel=env.voice_channel)) is False


async def test_stage_audience_ignore(env):
    stage = FakeStageChannel(VOICE_CHANNEL_ID, env.guild)
    author = env.author(voice=env.voice_state(stage, suppress=True))
    env.add_player(stage)

    assert await process_tts_message(env.bot, env.message(author)) is False

    await env.bot.db.update_guild(GUILD_ID, audience_ignore=False)
    assert await process_tts_message(env.bot, env.message(author)) is True


async def test_stage_speaker_is_not_ignored(env):
    stage = FakeStageChannel(VOICE_CHANNEL_ID, env.guild)
    author = env.author(voice=env.voice_state(stage, suppress=False))
    env.add_player(stage)
    assert await process_tts_message(env.bot, env.message(author)) is True


async def test_stale_player_is_disconnected(env):
    env.add_player(connected=False)
    author = env.author(voice=env.voice_state(env.voice_channel))
    assert await process_tts_message(env.bot, env.message(author)) is False
    assert env.bot.players.disconnected == [GUILD_ID]
    assert env.bot.players.players == {}


async def test_closed_player_is_disconnected_and_external_vc_is_adopted(env):
    author = env.author(voice=env.voice_state(env.voice_channel))
    env.add_player(closed=True)

    # Simulate a voice client that is connected in the guild (e.g. joined earlier).
    class ExternalVC:
        def __init__(self, channel):
            self.channel = channel

        def is_connected(self):
            return True

    external_vc = ExternalVC(env.voice_channel)
    env.guild.voice_client = external_vc
    assert await process_tts_message(env.bot, env.message(author)) is True
    assert env.bot.players.disconnected == [GUILD_ID]
    assert len(env.bot.players.players[GUILD_ID].queue) == 1
    assert env.guild.voice_client is external_vc


async def test_announce_flag_controls_xsaid(env):
    from ttsbot.text import CleanInput, clean

    data = CleanInput(
        voice="en-US-AriaNeural",
        xsaid=True,
        skip_emoji=False,
        repeated_limit=0,
        nickname=None,
        member_nick=None,
        global_name=None,
        username="alice",
    )
    assert clean("hello", data, lambda: True) == "alice said hello"
    assert clean("hello", data, lambda: False) == "hello"
