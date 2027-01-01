"""Main voice commands: join, leave, clear and the message/voice listeners."""

from __future__ import annotations

import logging
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..constants import RED
from ..database import GuildSettings
from ..pipeline import process_tts_message

log = logging.getLogger(__name__)

REQUIRED_VC_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("view_channel", "View Channel"),
    ("connect", "Connect"),
    ("speak", "Speak"),
)


def _voice_channel_id(member: Any) -> int | None:
    voice = getattr(member, "voice", None)
    channel = getattr(voice, "channel", None)
    return channel.id if channel is not None else None


class Main(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---------------------------------------------------------------- helpers
    async def channel_check(
        self, ctx: commands.Context[Any], author_vc_id: int | None
    ) -> GuildSettings | None:
        """Return the guild settings when the command was used in the right channel."""
        guild = ctx.guild
        if guild is None:
            return None
        settings = await ctx.bot.db.get_guild(guild.id)
        channel_id = ctx.channel.id
        if settings.channel == channel_id or author_vc_id == channel_id:
            return settings

        if settings.channel is not None:
            setup_channel = guild.get_channel_or_thread(settings.channel)
            if (
                setup_channel is not None
                and guild.me is not None
                and ui.can_view(setup_channel, guild.me)
            ):
                message = (
                    "You ran this command in the wrong channel, please move to "
                    f"<#{settings.channel}>."
                )
            else:
                message = "Your setup channel is inaccessible/deleted, please run /setup!"
        else:
            message = "You haven't setup the bot, please run /setup!"

        await ui.send_error(ctx, message)
        return None

    # --------------------------------------------------------------- commands
    @commands.hybrid_command(
        name="join",
        description="Joins the voice channel you're in!",
        extras={"category": "Main Commands"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    async def join(self, ctx: commands.Context[Any]) -> None:
        guild = ctx.guild
        author = ctx.author
        author_vc = getattr(getattr(author, "voice", None), "channel", None)
        if author_vc is None:
            await ui.send_error(
                ctx, "I cannot join your voice channel unless you are in one!"
            )
            return

        settings = await self.channel_check(ctx, author_vc.id)
        if settings is None:
            return

        bot_member = guild.me
        if bot_member is not None and bot_member.is_timed_out():
            await ui.send_error(
                ctx, "I am timed out, please ask a moderator to remove the timeout."
            )
            return

        perms = author_vc.permissions_for(bot_member) if bot_member is not None else None
        missing = [
            label
            for attr, label in REQUIRED_VC_PERMISSIONS
            if perms is None or not getattr(perms, attr)
        ]
        if missing:
            await ui.send_error(
                ctx,
                "I do not have permission to TTS in your voice channel, please ask a "
                "server administrator to give me: " + ", ".join(missing),
            )
            return

        players = ctx.bot.players
        player = players.get(guild.id)
        if player is not None and (player.closed or not player.vc.is_connected()):
            await players.handle_external_disconnect(guild.id)
            player = None

        existing_vc = player.vc if player is not None else None
        external_vc = guild.voice_client
        if (
            existing_vc is None
            and external_vc is not None
            and external_vc.is_connected()
        ):
            existing_vc = external_vc

        if existing_vc is not None and existing_vc.channel is not None:
            bot_channel = existing_vc.channel
            channel_exists = (
                guild.get_channel_or_thread(bot_channel.id) is not None
                and bot_member is not None
                and ui.can_view(bot_channel, bot_member)
            )
            voice_state = getattr(bot_member, "voice", None) if bot_member else None
            voice_state_matches = (
                voice_state is not None
                and voice_state.channel is not None
                and voice_state.channel.id == bot_channel.id
            )

            if channel_exists and voice_state_matches:
                if author_vc.id == bot_channel.id:
                    message = "I am already in your voice channel!"
                else:
                    message = f"I am already in <#{bot_channel.id}>!"
            elif not channel_exists:
                log.warning(
                    "Channel %s didn't exist in %s in `/join`", bot_channel.id, guild.id
                )
                await players.handle_external_disconnect(guild.id)
                if external_vc is not None and external_vc.is_connected():
                    try:
                        await external_vc.disconnect(force=True)
                    except Exception:
                        log.exception("Could not disconnect stale voice client")
                message = (
                    "I was in a deleted/inaccessible voice channel, but I have left now. "
                    "Please try again."
                )
            else:
                log.warning("Voice task was in the wrong channel in %s in `/join`", guild.id)
                await players.handle_external_disconnect(guild.id)
                if external_vc is not None and external_vc.is_connected():
                    try:
                        await external_vc.disconnect(force=True)
                    except Exception:
                        log.exception("Could not disconnect stale voice client")
                message = (
                    "I was confused about what voice channel I was in, but I have left "
                    "now. Please try again."
                )

            await ui.send_error(ctx, message)
            return

        # Slash commands expire in 3 s; the voice handshake can take longer than that on
        # slow hosts, so acknowledge the interaction before connecting.
        await ctx.defer()
        try:
            await players.connect(guild, author_vc)
        except Exception as exc:
            log.warning(
                "Failed to join voice channel %s in guild %s: %s",
                author_vc.id,
                guild.id,
                exc,
            )
            await ui.send_error(
                ctx,
                "I failed to join your voice channel, please check I have the right "
                "permissions and try again!",
            )
            return

        bot_user = ctx.bot.user
        embed = discord.Embed(
            title="Joined your voice channel!",
            description="Just type normally and Legere Bot will say your messages!",
        )
        if bot_user is not None:
            embed.set_thumbnail(url=bot_user.display_avatar.url)
        embed.set_author(
            name=getattr(author, "display_name", author.name),
            icon_url=author.display_avatar.url,
        )
        embed.set_footer(text=ui.random_footer(ctx.bot))

        reply_embed = embed
        if ctx.bot.gtts_disabled:
            reply_embed = discord.Embed(
                title="The `gTTS` voice mode is globally disabled due to maintainance",
                description=(
                    "Any usage of this mode will instead use the free `Edge` neural "
                    "voice mode."
                ),
                colour=discord.Colour(RED),
            )
            reply_embed.set_footer(text=ui.support_footer(ctx.bot))
        if settings.required_prefix:
            reply_embed = ui.warning_embed(
                f"Your TTS required prefix is set to: `{settings.required_prefix}`",
                "To disable the required prefix, use /set required_prefix with no options.",
            )
        if settings.required_role is not None:
            role = guild.get_role(settings.required_role)
            role_name = role.name if role is not None else "Unknown"
            reply_embed = ui.warning_embed(
                f"The required role for TTS is: `@{role_name}`",
                "To disable the required role, use /set required_role with no options.",
            )

        await ctx.send(embed=reply_embed)

    @commands.hybrid_command(
        name="leave",
        description="Leaves voice channel Legere Bot is in!",
        extras={"category": "Main Commands"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    async def leave(self, ctx: commands.Context[Any]) -> None:
        guild = ctx.guild
        author_vc_id = _voice_channel_id(ctx.author)
        settings = await self.channel_check(ctx, author_vc_id)
        if settings is None:
            return

        if author_vc_id is None:
            result = "mismatch"
        else:
            result = await ctx.bot.players.leave(guild.id, author_vc_id)

        if result == "left":
            await ctx.send("Left voice channel!")
        elif result == "mismatch":
            await ui.send_error(
                ctx, "You need to be in the same voice channel as me to make me leave!"
            )
        else:
            await ui.send_error(ctx, "I'm not in a voice channel, so can't leave one!")

    @commands.hybrid_command(
        name="clear",
        description="Clears the message queue!",
        aliases=["skip"],
        extras={"category": "Main Commands"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True, add_reactions=True)
    @app_commands.guild_only()
    async def clear(self, ctx: commands.Context[Any]) -> None:
        guild = ctx.guild
        author_vc_id = _voice_channel_id(ctx.author)
        settings = await self.channel_check(ctx, author_vc_id)
        if settings is None:
            return

        player = ctx.bot.players.get(guild.id)
        if player is None or player.closed or not player.vc.is_connected():
            await ctx.send("**Error**: I am not in a voice channel!")
            return

        player.clear()
        if ctx.interaction is not None:
            await ctx.send("👍")
        else:
            try:
                await ctx.message.add_reaction("👍")
            except Exception:
                log.warning("Could not add reaction to clear command", exc_info=True)

    # -------------------------------------------------------------- listeners
    @commands.Cog.listener("on_message")
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or self.bot.user is None:
            return
        if message.author.id == self.bot.user.id:
            return

        ctx = await self.bot.get_context(message)
        if ctx.command is not None:
            await self.bot.invoke(ctx)
            return

        try:
            await process_tts_message(self.bot, message)
        except Exception:
            log.exception("Error while processing TTS for message %s", message.id)

    @commands.Cog.listener("on_voice_state_update")
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if self.bot.user is None or member.id != self.bot.user.id:
            return
        if after.channel is None and before.channel is not None:
            await self.bot.players.handle_external_disconnect(member.guild.id)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Main(bot))
