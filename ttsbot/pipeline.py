"""Message processing pipeline: decides if a message should be read and queues it.

This mirrors ``tts_events/src/message/tts.rs`` from the original bot, with the
server configurable limits (``char_limit``, ``queue_limit``, ``msg_length`` and
``repeated_chars``) applied instead of the old hard coded values.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord

from .player import TTSRequest
from .profiles import resolve_profile
from .text import CleanInput, clean, content_safe, is_meaningful

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

log = logging.getLogger(__name__)


def _member_voice_channel_id(member: discord.Member | None) -> int | None:
    if member is None:
        return None
    voice = getattr(member, "voice", None)
    if voice is None or voice.channel is None:
        return None
    return voice.channel.id


def _bot_voice_channel_id(guild: discord.Guild, player: Any = None) -> int | None:
    """Channel id the bot is currently connected to, if any.

    Prefers the tracked guild player, then falls back to the guild's voice
    client (e.g. when the player bookkeeping got out of sync) and finally to
    the bot member's voice state.
    """
    vc = getattr(player, "vc", None) if player is not None else None
    if vc is not None and getattr(vc, "channel", None) is not None and vc.is_connected():
        return vc.channel.id
    guild_vc = getattr(guild, "voice_client", None)
    if (
        guild_vc is not None
        and guild_vc.is_connected()
        and getattr(guild_vc, "channel", None) is not None
    ):
        return guild_vc.channel.id
    return _member_voice_channel_id(getattr(guild, "me", None))


async def process_tts_message(bot: "TTSBot", message: discord.Message) -> bool:
    """Process a guild message. Returns ``True`` when it was queued for TTS."""
    guild = message.guild
    if guild is None or bot.user is None:
        return False
    if message.author.id == bot.user.id:
        return False
    if message.flags.suppress_notifications:
        return False

    settings = await bot.db.get_guild(guild.id)
    user = await bot.db.get_user(message.author.id)
    if user.bot_banned:
        return False

    # ------------------------------------------------------------------ channel
    # ``text_in_voice`` works by sending messages in the voice channel's text chat.
    if settings.channel != message.channel.id:
        if not settings.text_in_voice:
            return False

        author_vc_id = _member_voice_channel_id(message.author if isinstance(message.author, discord.Member) else None)
        bot_vc_id = _bot_voice_channel_id(guild, bot.players.get(guild.id))

        if author_vc_id != message.channel.id and (settings.require_voice or bot_vc_id != message.channel.id):
            return False

    # -------------------------------------------------------------- required role
    if settings.required_role is not None and isinstance(message.author, discord.Member):
        if settings.required_role not in {role.id for role in message.author.roles}:
            return False

    # ------------------------------------------------------------------- content
    kind = "default"
    if (
        message.reference is not None
        and message.reference.type == discord.MessageReferenceType.forward
    ):
        if not message.message_snapshots:
            return False
        snapshot = message.message_snapshots[0]
        content = snapshot.content or ""
        mentions = snapshot.mentions or []
        attachments = snapshot.attachments or []
        kind = "forward"
    else:
        content = message.content or ""
        mentions = message.mentions or []
        attachments = message.attachments or []

    content = content_safe(guild, content, mentions)

    # Server configurable character limit (0 = unlimited).
    if settings.char_limit > 0 and len(content) > settings.char_limit:
        return False

    content = content.lower()

    if settings.required_prefix:
        required = settings.required_prefix.lower()
        if kind != "forward" and content.startswith(required):
            content = content[len(required) :]
        else:
            return False

    if content.startswith(settings.prefix.lower()):
        return False

    # ------------------------------------------------------------- voice checks
    author_member = message.author if isinstance(message.author, discord.Member) else None
    author_voice = author_member.voice if author_member is not None else None
    author_vc = author_voice.channel if author_voice is not None else None
    author_vc_id = author_vc.id if author_vc is not None else None

    player = bot.players.get(guild.id)
    if player is not None and (player.closed or not player.vc.is_connected()):
        await bot.players.handle_external_disconnect(guild.id)
        player = None

    bot_vc_id = _bot_voice_channel_id(guild, player)

    if message.author.bot:
        # Bots/webhooks are ignored by default, or whenever Legere Bot isn't in a VC.
        if settings.bot_ignore or bot_vc_id is None:
            return False
    else:
        if bot_vc_id is not None:
            if settings.require_voice and author_vc_id != bot_vc_id:
                return False
        elif not settings.auto_join:
            return False

        # Ignore members of the audience in stage channels.
        if author_voice is not None and settings.audience_ignore:
            stage = author_voice.channel
            if isinstance(stage, discord.StageChannel) and author_voice.suppress:
                return False

    # ---------------------------------------------------------------- cleaning
    profile = await resolve_profile(bot, message.author.id, guild.id, settings)
    nickname = await bot.db.get_nickname(guild.id, message.author.id)

    existing_player = player

    def get_should_announce() -> bool:
        if (
            existing_player is None
            or existing_player.closed
            or not existing_player.vc.is_connected()
        ):
            return True
        return existing_player.should_announce(message.author.id)

    clean_input = CleanInput(
        voice=profile.voice,
        xsaid=settings.xsaid,
        skip_emoji=settings.skip_emoji,
        repeated_limit=settings.repeated_chars,
        nickname=nickname,
        member_nick=getattr(author_member, "nick", None),
        global_name=getattr(message.author, "global_name", None),
        username=message.author.name,
        kind=kind,
        attachments=tuple(attachments),
    )
    text = clean(content, clean_input, get_should_announce)
    if not is_meaningful(text):
        return False

    # ------------------------------------------------------------- auto joining
    if player is None:
        vc = guild.voice_client
        if vc is not None and vc.is_connected():
            player = await bot.players.ensure_player(guild, vc)
        else:
            if author_vc is None:
                return False
            if guild.me is not None and guild.me.is_timed_out():
                return False
            perms = author_vc.permissions_for(guild.me)
            if not (perms.view_channel and perms.connect and perms.speak):
                return False
            try:
                player, _ = await bot.players.connect(guild, author_vc)
            except Exception as exc:
                log.info("Could not auto-join voice channel in guild %s: %s", guild.id, exc)
                return False

    # ------------------------------------------------------------- queue limits
    if player.is_full(settings.queue_limit):
        log.debug(
            "Queue full in guild %s (limit=%s), dropping message %s",
            guild.id,
            settings.queue_limit,
            message.id,
        )
        return False

    translation_lang = (
        settings.target_lang
        if settings.to_translate and settings.target_lang
        else None
    )
    request = TTSRequest(
        message_id=message.id,
        text=text,
        mode=profile.mode,
        voice=profile.voice,
        rate=profile.rate,
        pitch=profile.pitch,
        volume=profile.volume,
        max_length=settings.msg_length,
        translation_lang=translation_lang,
        author_id=message.author.id,
    )
    return player.enqueue(request)
