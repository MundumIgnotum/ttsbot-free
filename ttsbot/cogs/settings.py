"""Settings commands: /settings, /setup, /voices, /translation_languages and the /set group."""

from __future__ import annotations

import logging
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import autocomplete, help as help_module, limits, ui
from ..catalog import (
    DEFAULT_MODE,
    MODE_CHOICES,
    PITCH_RANGE,
    SPEAKING_RATE_INFO,
    VOLUME_RANGE,
    normalize_mode,
)
from ..constants import GTTS_DISABLED_ERROR, OPTION_SEPERATORS
from ..profiles import resolve_mode, resolve_profile

log = logging.getLogger(__name__)

_MODE_OPTIONS = [
    app_commands.Choice(name=name[:100], value=value) for value, name in MODE_CHOICES
]


def _fmt_num(value: float) -> str:
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


def _fmt_signed(value: int, unit: str) -> str:
    if value == 0:
        return f"0{unit}"
    return f"{value:+d}{unit}"


def _b(value: bool) -> str:
    return "true" if value else "false"


def _chunk_text(text: str, limit: int = 1024) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


class Settings(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ------------------------------------------------------------- internals
    async def _check_mode_allowed(self, ctx: commands.Context[Any], mode: str) -> bool:
        bot = ctx.bot
        if mode == "gtts" and bot.gtts_disabled:
            await ui.send_error(ctx, GTTS_DISABLED_ERROR)
            return False
        if mode == "espeak" and not bot.catalog.espeak_binary:
            await ui.send_error(
                ctx,
                "The `espeak` voice mode is unavailable because eSpeak NG is not installed.",
            )
            return False
        return True

    async def _apply_bool_setting(
        self, ctx: commands.Context[Any], key: str, value: Optional[bool]
    ) -> None:
        if value is None:
            value = await ui.confirm_dialog(
                ctx, "What would you like to set this to?", "True", "False"
            )
            if value is None:
                return
        await ctx.bot.db.update_guild(ctx.guild.id, **{key: bool(value)})
        await ctx.send(
            f"The setting `{key}` is now {'enabled' if value else 'disabled'}."
        )

    async def _setup_impl(
        self, ctx: commands.Context[Any], channel: Optional[discord.TextChannel]
    ) -> None:
        bot = ctx.bot
        guild = ctx.guild
        bot_name = bot.user.name if bot.user is not None else "Legere Bot"

        if channel is None:
            bot_member = guild.me
            eligible: list[discord.TextChannel] = []
            for candidate in guild.text_channels:
                if bot_member is None:
                    continue
                try:
                    author_perms = candidate.permissions_for(ctx.author)
                    bot_perms = candidate.permissions_for(bot_member)
                except Exception:
                    continue
                if (
                    author_perms.view_channel
                    and author_perms.send_messages
                    and bot_perms.view_channel
                    and bot_perms.send_messages
                ):
                    eligible.append(candidate)

            if not eligible:
                await ctx.send(
                    "**Error**: This server doesn't have any text channels that we both "
                    "have Read/Send Messages in!"
                )
                return
            if len(eligible) >= 25 * 5:
                await ctx.send(
                    "**Error**: This server has too many text channels to show in a menu! "
                    "Please run `/setup #channel`"
                )
                return

            eligible.sort(key=lambda ch: (ch.position, ch.id))
            selected = await ui.pick_channel(ctx, eligible)
            if selected is None:
                return
            channel_id = selected
        else:
            channel_id = channel.id

        await bot.db.update_guild(guild.id, channel=channel_id)

        embed = discord.Embed(
            title=f"{bot_name} has been setup!",
            description=(
                f"Legere Bot will now accept commands and read from <#{channel_id}>.\n"
                "Just do `/join` and start talking!"
            ),
        )
        if bot.user is not None:
            embed.set_thumbnail(url=bot.user.display_avatar.url)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.set_footer(text=ui.random_footer(bot))
        await ctx.send(embed=embed)

    # ------------------------------------------------------- top level commands
    @commands.hybrid_command(
        name="settings",
        description="Displays the current settings!",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    async def settings(self, ctx: commands.Context[Any]) -> None:
        bot = ctx.bot
        guild = ctx.guild
        author = ctx.author
        catalog = bot.catalog

        guild_row = await bot.db.get_guild(guild.id)
        user_row = await bot.db.get_user(author.id)
        nickname = await bot.db.get_nickname(guild.id, author.id) or "none"

        setup_channel = (
            guild.get_channel_or_thread(guild_row.channel)
            if guild_row.channel is not None
            else None
        )
        if (
            setup_channel is not None
            and guild.me is not None
            and ui.can_view(setup_channel, guild.me)
        ):
            channel_mention = f"<#{guild_row.channel}>"
        else:
            channel_mention = "none"

        prefix = guild_row.prefix
        guild_mode = normalize_mode(guild_row.voice_mode) or DEFAULT_MODE
        target_lang = guild_row.target_lang or "none"
        role_mention = (
            f"<@&{guild_row.required_role}>"
            if guild_row.required_role is not None
            else "none"
        )
        required_prefix = guild_row.required_prefix or "none"

        guild_voice = await bot.db.get_guild_voice(guild.id, guild_mode)
        if guild_voice:
            default_voice = catalog.voice_display(guild_mode, guild_voice)
        else:
            default_voice = catalog.default_voice(guild_mode)

        user_mode = normalize_mode(user_row.voice_mode) if user_row.voice_mode else None
        currently_set_mode = user_mode or guild_mode
        user_voice_row = await bot.db.get_user_voice(author.id, currently_set_mode)
        if user_voice_row.voice:
            user_voice = catalog.voice_display(currently_set_mode, user_voice_row.voice)
        else:
            user_voice = "none"

        if user_mode is not None:
            rate_row = await bot.db.get_user_voice(author.id, user_mode)
            _low, default_rate, _high, rate_kind = SPEAKING_RATE_INFO.get(
                user_mode, (0.25, 1.0, 4.0, "x")
            )
            speaking_rate = (
                rate_row.speaking_rate if rate_row.speaking_rate is not None else default_rate
            )
            pitch = rate_row.pitch or 0
            volume = rate_row.volume or 0
        else:
            speaking_rate, rate_kind = 1.0, "x"
            pitch, volume = 0, 0

        sep1, sep2, sep3, sep4 = OPTION_SEPERATORS
        msg_length = limits.format_limit(guild_row.msg_length, " seconds")
        repeated_chars = (
            str(guild_row.repeated_chars) if guild_row.repeated_chars > 0 else "Disabled"
        )
        char_limit = limits.format_limit(guild_row.char_limit, " characters")
        queue_limit = limits.format_limit(guild_row.queue_limit, " messages")

        embed = discord.Embed(
            title="Current Settings",
            colour=ui.neutral_colour(ctx),
            description=None,
        )
        invite = bot.config.support_server_invite
        if invite and invite.startswith("http"):
            embed.url = invite
        embed.set_footer(
            text=(
                "Change these settings with `/set {property} {value}`!\n"
                "None = setting has not been set yet!"
            )
        )
        embed.add_field(
            name="**General Server Settings**",
            value=(
                f"\n{sep1} Setup Channel: {channel_mention}"
                f"\n{sep1} Required Role: {role_mention}"
                f"\n{sep1} Command Prefix: `{prefix}`"
                f"\n{sep1} Auto Join: `{_b(guild_row.auto_join)}`"
            ),
            inline=False,
        )
        embed.add_field(
            name="**TTS Settings**",
            value=(
                f"\n{sep2} <User> said: message: `{_b(guild_row.xsaid)}`"
                f"\n{sep2} Ignore bot's messages: `{_b(guild_row.bot_ignore)}`"
                f"\n{sep2} Ignore audience messages: `{_b(guild_row.audience_ignore)}`"
                f"\n{sep2} Require users in voice channel: `{_b(guild_row.require_voice)}`"
                f"\n{sep2} Required prefix for TTS: `{required_prefix}`"
                f"\n{sep2} Read from Text in Voice channels: `{_b(guild_row.text_in_voice)}`"
                f"\n{sep2} Skip emojis when reading messages: `{_b(guild_row.skip_emoji)}`"
                f"\n\n**{sep2} Default Server Voice Mode: `{guild_mode}`**"
                f"\n**{sep2} Default Server Voice: `{default_voice}`**"
                f"\n\n{sep2} Max Time to Read: `{msg_length}`"
                f"\n{sep2} Max Repeated Characters: `{repeated_chars}`"
                f"\n{sep2} Max Message Characters: `{char_limit}`"
                f"\n{sep2} Max Queue Size: `{queue_limit}`"
            ),
            inline=False,
        )
        embed.add_field(
            name="**Translation Settings**",
            value=(
                f"\n{sep4} Translation: `{_b(guild_row.to_translate)}`"
                f"\n{sep4} Translation Language: `{target_lang}`"
            ),
            inline=False,
        )
        embed.add_field(
            name="**User Specific**",
            value=(
                f"\n{sep3} Voice: `{user_voice}`"
                f"\n{sep3} Voice Mode: `{user_mode or 'none'}`"
                f"\n{sep3} Nickname: `{nickname}`"
                f"\n{sep3} Speaking Rate: `{_fmt_num(speaking_rate)}{rate_kind}`"
                f"\n{sep3} Pitch: `{_fmt_signed(int(pitch), 'Hz')}`"
                f"\n{sep3} Volume: `{_fmt_signed(int(volume), '%')}`"
            ),
            inline=False,
        )
        await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="setup",
        description="Setup the bot to read messages from the given channel",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(channel="The channel for the bot to read messages from")
    async def setup(
        self, ctx: commands.Context[Any], channel: Optional[discord.TextChannel] = None
    ) -> None:
        await self._setup_impl(ctx, channel)

    @commands.hybrid_command(
        name="voices",
        description="Lists all the voices that Legere Bot accepts for the current mode",
        aliases=["langs", "languages"],
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.describe(mode="The mode to see the voices for, leave blank for current")
    @app_commands.choices(mode=_MODE_OPTIONS)
    async def voices(
        self, ctx: commands.Context[Any], mode: Optional[str] = None
    ) -> None:
        bot = ctx.bot
        catalog = bot.catalog
        guild_id = ctx.guild.id if ctx.guild is not None else None

        if mode is None:
            resolved_mode = await resolve_mode(bot, ctx.author.id, guild_id)
        else:
            normalized = normalize_mode(mode)
            if normalized is None:
                raise commands.BadArgument("mode")
            resolved_mode = normalized

        if resolved_mode == "espeak" and not catalog.espeak_binary:
            await ui.send_error(
                ctx,
                "The `espeak` voice mode is unavailable because eSpeak NG is not installed.",
            )
            return

        profile = await resolve_profile(bot, ctx.author.id, guild_id)
        if profile.mode == resolved_mode:
            current_voice = profile.voice
        else:
            current_voice = catalog.default_voice(resolved_mode)

        bot_name = bot.user.name if bot.user is not None else "Legere Bot"

        if resolved_mode == "edge":
            pages = catalog.edge_pages()
            if not pages:
                await ui.send_error(ctx, "No voices are available right now.")
                return

            def make_embed(index: int) -> discord.Embed:
                _locale, _language, body = pages[index]
                embed = discord.Embed(
                    title=f"{bot_name} Voices | Mode: `edge`",
                    description=f"**Currently Supported Voice**\n{body}",
                    colour=ui.neutral_colour(ctx),
                )
                embed.add_field(
                    name="Current voice used",
                    value=catalog.voice_display("edge", current_voice),
                    inline=False,
                )
                embed.set_author(
                    name=ctx.author.name, icon_url=ctx.author.display_avatar.url
                )
                embed.set_footer(text=ui.random_footer(bot))
                return embed

            view = ui.VoicePaginatorView(
                pages=[body for (_locale, _language, body) in pages],
                start=catalog.page_for_voice("edge", current_voice),
                make_embed=make_embed,
                author_id=ctx.author.id,
            )
            view.message = await ctx.send(embed=make_embed(view.index), view=view)
            return

        codes = ", ".join(
            f"`{code}`" for code in catalog.supported_voice_codes(resolved_mode)
        )
        user_voice_row = await bot.db.get_user_voice(ctx.author.id, resolved_mode)
        embed = discord.Embed(
            title=f"{bot_name} Voices | Mode: `{resolved_mode}`",
            colour=ui.neutral_colour(ctx),
        )
        embed.add_field(
            name="Currently supported voices",
            value=_chunk_text(codes) or "None",
            inline=True,
        )
        embed.add_field(
            name="Current voice used",
            value=user_voice_row.voice or "None",
            inline=False,
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.set_footer(text=ui.random_footer(bot))
        await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="translation_languages",
        description="Lists all the languages that Legere Bot accepts for translation",
        aliases=["trans_langs"],
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def translation_languages(self, ctx: commands.Context[Any]) -> None:
        bot = ctx.bot
        bot_name = bot.user.name if bot.user is not None else "Legere Bot"
        codes = ", ".join(f"`{code}`" for code in bot.catalog.translation_langs.keys())
        embed = discord.Embed(
            title=f"{bot_name} Translation Languages",
            colour=ui.neutral_colour(ctx),
        )
        embed.add_field(
            name="Currently Supported Languages",
            value=_chunk_text(codes) or "None",
            inline=False,
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.set_footer(text=ui.random_footer(bot))
        await ctx.send(embed=embed)

    # ------------------------------------------------------------- /set group
    @commands.hybrid_group(
        name="set",
        description="Changes a setting!",
        case_insensitive=True,
        invoke_without_command=True,
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def set_group(self, ctx: commands.Context[Any]) -> None:
        await help_module.send_help(ctx, "set")

    @set_group.command(
        name="channel",
        description="Setup the bot to read messages from the given channel",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(channel="The channel for the bot to read messages from")
    async def set_channel(
        self, ctx: commands.Context[Any], channel: Optional[discord.TextChannel] = None
    ) -> None:
        await self._setup_impl(ctx, channel)

    # ------------------------------------------------------------- bool options
    @set_group.command(
        name="xsaid",
        description='Makes the bot say "<user> said" before each message',
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_xsaid(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "xsaid", value)

    @set_group.command(
        name="autojoin",
        description=(
            "Makes the bot join the voice channel automatically when a message is sent "
            "in the setup channel"
        ),
        aliases=["auto_join"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_autojoin(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "auto_join", value)

    @set_group.command(
        name="botignore",
        description="Makes the bot ignore messages sent by bots and webhooks",
        aliases=["bot_ignore", "ignore_bots", "ignorebots"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_botignore(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "bot_ignore", value)

    @set_group.command(
        name="require_voice",
        description="Makes the bot require people to be in the voice channel to TTS",
        aliases=["voice_require", "require_in_vc"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_require_voice(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "require_voice", value)

    @set_group.command(
        name="audience_ignore",
        description=(
            "Makes the bot ignore messages sent by members of the audience in stage "
            "channels"
        ),
        aliases=["audienceignore", "ignore_audience", "ignoreaudience"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_audience_ignore(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "audience_ignore", value)

    @set_group.command(
        name="text_in_voice",
        description="Makes the bot read messages from text-in-voice channels",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_text_in_voice(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "text_in_voice", value)

    @set_group.command(
        name="skip_emoji",
        description="Makes the bot skip emoji within messages",
        aliases=["skip_emojis"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_skip_emoji(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "skip_emoji", value)

    @set_group.command(
        name="translation",
        description="Makes the bot translate all TTS messages to the same language",
        aliases=["translate", "to_translate", "should_translate"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="True or False?")
    async def set_translation(
        self, ctx: commands.Context[Any], value: Optional[bool] = None
    ) -> None:
        await self._apply_bool_setting(ctx, "to_translate", value)

    # ---------------------------------------------------------- roles / prefixes
    @set_group.command(
        name="required_role",
        description="Changes the required role to use the bot.",
        aliases=["require_role"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(required_role="The required role for all bot usage")
    async def set_required_role(
        self, ctx: commands.Context[Any], required_role: Optional[discord.Role] = None
    ) -> None:
        bot = ctx.bot
        guild = ctx.guild
        bot_name = bot.user.name if bot.user is not None else "Legere Bot"

        if required_role is not None and required_role.id == guild.id:
            required_role = None

        settings = await bot.db.get_guild(guild.id)
        currently: Optional[str] = None
        if settings.required_role is not None:
            current_role = guild.get_role(settings.required_role)
            if current_role is not None:
                currently = current_role.name

        if required_role is not None:
            if currently is not None:
                question = "Are you sure you want to change the required role?"
                negative = f"No, keep {currently} as the required role."
            else:
                question = "Are you sure you want to set the required role?"
                negative = f"No, keep {bot_name} usable by everyone."
        elif currently is not None:
            question = "Are you sure you want to remove the required role?"
            negative = f"No, keep {bot_name} restricted to {currently}."
        else:
            await ctx.send("**Error:** Cannot reset the required role if there isn't one set!")
            return

        confirmed = await ui.confirm_dialog(ctx, question, "Yes, I'm sure.", negative)
        if confirmed is None:
            return

        if confirmed:
            await bot.db.update_guild(
                guild.id,
                required_role=required_role.id if required_role is not None else None,
            )
            if required_role is not None:
                await ctx.send(f"{bot_name} now requires {required_role.mention} to use.")
            else:
                await ctx.send(f"{bot_name} is now usable by everyone!")
        else:
            await ctx.send("Cancelled!")

    @set_group.command(
        name="required_prefix",
        description="Changes the required prefix for TTS.",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(tts_prefix="The required prefix for TTS")
    async def set_required_prefix(
        self, ctx: commands.Context[Any], *, tts_prefix: Optional[str] = None
    ) -> None:
        mistakes = {"none", "null", "true", "false"}
        prefix: Optional[str] = None
        if tts_prefix is not None:
            error = limits.check_prefix(tts_prefix)
            if error is not None:
                await ctx.send(error)
                return
            stripped = tts_prefix.strip()
            if stripped and stripped.lower() not in mistakes:
                prefix = stripped

        await ctx.bot.db.update_guild(ctx.guild.id, required_prefix=prefix)
        if prefix is not None:
            await ctx.send(f"The required prefix for TTS is now: {prefix}")
        else:
            await ctx.send("Reset your required prefix.")

    @set_group.command(
        name="command_prefix",
        description="Changes the prefix used before commands",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(prefix="The prefix to be used before commands")
    async def set_command_prefix(
        self, ctx: commands.Context[Any], *, prefix: str
    ) -> None:
        if not prefix:
            await ctx.send(
                "**Error**: Invalid Prefix, please use 5 or less characters with "
                "maximum 1 space"
            )
            return
        error = limits.check_prefix(prefix)
        if error is not None:
            await ctx.send(error)
            return
        await ctx.bot.db.update_guild(ctx.guild.id, prefix=prefix)
        await ctx.send(f"Command prefix for this server is now: {prefix}")

    # ------------------------------------------------------------ voice options
    @set_group.command(
        name="voice",
        description="Changes the voice your messages are read in, full list in `/voices`",
        aliases=["language"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.describe(voice="The voice to read messages in, leave blank to reset")
    @app_commands.autocomplete(voice=autocomplete.voice_autocomplete)
    async def set_voice(
        self, ctx: commands.Context[Any], *, voice: Optional[str] = None
    ) -> None:
        bot = ctx.bot
        guild = ctx.guild
        mode = await resolve_mode(bot, ctx.author.id, guild.id)

        if voice is not None:
            resolved = bot.catalog.resolve_voice(mode, voice)
            if resolved is None:
                await ctx.send("Invalid voice, do `/voices`")
                return
            await bot.db.update_user_voice(ctx.author.id, mode, voice=resolved)
            await ctx.send(
                f"Changed your voice to {bot.catalog.voice_label(mode, resolved)}"
            )
        else:
            await bot.db.update_user_voice(ctx.author.id, mode, voice=None)
            await ctx.send("Reset your voice")

    @set_group.command(
        name="server_voice",
        description="Changes the default language messages are read in",
        aliases=["defaultlang", "default_lang", "slang", "serverlanguage"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(voice="The default voice to read messages in")
    @app_commands.autocomplete(voice=autocomplete.server_voice_autocomplete)
    async def set_server_voice(
        self, ctx: commands.Context[Any], *, voice: str
    ) -> None:
        bot = ctx.bot
        guild = ctx.guild
        settings = await bot.db.get_guild(guild.id)
        mode = normalize_mode(settings.voice_mode) or DEFAULT_MODE
        if mode == "espeak" and not bot.catalog.espeak_binary:
            mode = DEFAULT_MODE

        resolved = bot.catalog.resolve_voice(mode, voice)
        if resolved is None:
            await ctx.send("Invalid voice, do `/voices`")
            return
        await bot.db.set_guild_voice(guild.id, mode, resolved)
        await ctx.send(
            f"Changed the server voice to: {bot.catalog.voice_label(mode, resolved)}"
        )

    @set_group.command(
        name="mode",
        description="Changes the voice mode that messages are read in for you",
        aliases=["voice_mode", "tts_mode", "ttsmode"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    @app_commands.describe(mode="The TTS Mode to change to, leave blank for server default")
    @app_commands.choices(mode=_MODE_OPTIONS)
    async def set_mode(
        self, ctx: commands.Context[Any], mode: Optional[str] = None
    ) -> None:
        mode_value: Optional[str] = None
        if mode is not None:
            mode_value = normalize_mode(mode)
            if mode_value is None:
                raise commands.BadArgument("mode")
            if not await self._check_mode_allowed(ctx, mode_value):
                return
        await ctx.bot.db.update_user(ctx.author.id, voice_mode=mode_value)
        if mode_value is not None:
            await ctx.send(f"Set your voice mode to: {mode_value}")
        else:
            await ctx.send("Reset your voice mode")

    @set_group.command(
        name="server_mode",
        description="Changes the default mode for TTS that messages are read in",
        aliases=["server_voice_mode", "server_tts_mode", "server_ttsmode"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(mode="The TTS Mode to change to")
    @app_commands.choices(mode=_MODE_OPTIONS)
    async def set_server_mode(
        self, ctx: commands.Context[Any], mode: Optional[str] = None
    ) -> None:
        mode_value: Optional[str] = None
        if mode is not None:
            mode_value = normalize_mode(mode)
            if mode_value is None:
                raise commands.BadArgument("mode")
            if not await self._check_mode_allowed(ctx, mode_value):
                return
        await ctx.bot.db.update_guild(
            ctx.guild.id, voice_mode=mode_value or DEFAULT_MODE
        )
        if mode_value is not None:
            await ctx.send(f"Set your server's voice mode to: {mode_value}")
        else:
            await ctx.send("Reset your server's voice mode")

    # ------------------------------------------------------------------ limits
    @set_group.command(
        name="msg_length",
        description="Changes the max length of a TTS message in seconds",
        aliases=["max_length", "message_length"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        seconds="Max length of TTS message in seconds (use `unlimited` for no limit)"
    )
    @app_commands.autocomplete(
        seconds=autocomplete.limit_autocomplete(
            ["unlimited", "15", "30", "60", "120", "300", "600"]
        )
    )
    async def set_msg_length(self, ctx: commands.Context[Any], seconds: str) -> None:
        try:
            parsed = limits.parse_limit(seconds, duration=True, min_value=1)
        except ValueError:
            await ui.send_error(
                ctx,
                "**Error**: Invalid max message length, please provide a positive number "
                "of seconds or `unlimited`",
            )
            return
        await ctx.bot.db.update_guild(ctx.guild.id, msg_length=parsed)
        await ctx.send(
            f"Max message length is now: {limits.format_limit(parsed, ' seconds')}"
        )

    @set_group.command(
        name="char_limit",
        description="Changes the max length of a TTS message in characters",
        aliases=["max_characters", "message_characters"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="Max message characters (use `unlimited` for no limit)")
    @app_commands.autocomplete(
        value=autocomplete.limit_autocomplete(
            ["unlimited", "500", "1500", "4000", "8000", "20000"]
        )
    )
    async def set_char_limit(self, ctx: commands.Context[Any], value: str) -> None:
        try:
            parsed = limits.parse_limit(value)
        except ValueError:
            await ui.send_error(
                ctx,
                "**Error**: Invalid max message characters, please provide a whole number "
                "or `unlimited`",
            )
            return
        await ctx.bot.db.update_guild(ctx.guild.id, char_limit=parsed)
        await ctx.send(f"Max message characters is now: {limits.format_limit(parsed)}")

    @set_group.command(
        name="queue_limit",
        description="Changes the max amount of messages waiting in the TTS queue",
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(value="Max queue size (use `unlimited` for no limit)")
    @app_commands.autocomplete(
        value=autocomplete.limit_autocomplete(
            ["unlimited", "5", "10", "20", "50", "100"]
        )
    )
    async def set_queue_limit(self, ctx: commands.Context[Any], value: str) -> None:
        try:
            parsed = limits.parse_limit(value)
        except ValueError:
            await ui.send_error(
                ctx,
                "**Error**: Invalid max queue size, please provide a whole number or "
                "`unlimited`",
            )
            return
        await ctx.bot.db.update_guild(ctx.guild.id, queue_limit=parsed)
        await ctx.send(f"Max queue size is now: {limits.format_limit(parsed)}")

    @set_group.command(
        name="repeated_characters",
        description="Changes the max repetion of a character (0 = off)",
        aliases=["repeated_chars", "repeated_letters", "chars"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        value="The max repeated characters (use `off` or `unlimited` to disable)"
    )
    @app_commands.autocomplete(
        value=autocomplete.limit_autocomplete(
            ["off", "unlimited", "3", "5", "10", "20", "50"]
        )
    )
    async def set_repeated_characters(
        self, ctx: commands.Context[Any], value: str
    ) -> None:
        try:
            parsed = limits.parse_limit(value)
        except ValueError:
            await ui.send_error(
                ctx,
                "**Error**: Invalid max repeated characters, please provide a whole "
                "number or `off`/`unlimited`",
            )
            return
        await ctx.bot.db.update_guild(ctx.guild.id, repeated_chars=parsed)
        if parsed > 0:
            await ctx.send(f"Max repeated characters is now: {parsed}")
        else:
            await ctx.send("Max repeated characters is now: Disabled")

    # ------------------------------------------------------------- translation
    @set_group.command(
        name="translation_lang",
        description="Changes the target language for translation",
        aliases=["tlang", "tvoice", "target_lang", "target_voice", "target_language"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(target_lang="The language to translate all TTS messages to")
    @app_commands.autocomplete(target_lang=autocomplete.translation_lang_autocomplete)
    async def set_translation_lang(
        self, ctx: commands.Context[Any], target_lang: Optional[str] = None
    ) -> None:
        bot = ctx.bot
        guild = ctx.guild
        if target_lang is None or not target_lang.strip():
            await bot.db.update_guild(guild.id, target_lang=None)
            await ctx.send("Reset the target translation language")
            return

        resolved = bot.catalog.resolve_translation_lang(target_lang)
        if resolved is None:
            await ctx.send("Invalid translation language, do `/translation_languages`")
            return

        await bot.db.update_guild(guild.id, target_lang=resolved)
        settings = await bot.db.get_guild(guild.id)
        message = f"The target translation language is now: `{resolved}`"
        if not settings.to_translate:
            message += "\nYou may want to enable translation with `/set translation on`"
        await ctx.send(message)

    # ------------------------------------------------------- user voice options
    @set_group.command(
        name="speaking_rate",
        description="Changes the multiplier for how fast to speak",
        aliases=[
            "speed",
            "speed_multiplier",
            "speaking_rate_multiplier",
            "speaking_speed",
            "tts_speed",
        ],
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.describe(speaking_rate="The speed to speak at")
    async def set_speaking_rate(
        self, ctx: commands.Context[Any], speaking_rate: float
    ) -> None:
        bot = ctx.bot
        guild_id = ctx.guild.id if ctx.guild is not None else None
        mode = await resolve_mode(bot, ctx.author.id, guild_id)
        low, _default, high, kind = SPEAKING_RATE_INFO[mode]
        rate = float(speaking_rate)

        if rate > high:
            await ctx.send(
                f"**Error**: Cannot set the speaking rate multiplier above "
                f"{_fmt_num(high)}{kind}"
            )
            return
        if rate < low:
            await ctx.send(
                f"**Error**: Cannot set the speaking rate multiplier below "
                f"{_fmt_num(low)}{kind}"
            )
            return

        await bot.db.update_user_voice(ctx.author.id, mode, speaking_rate=rate)
        await ctx.send(f"Your speaking rate is now: {_fmt_num(rate)}{kind}")

    async def _apply_pitch(self, ctx: commands.Context[Any], value: Optional[int]) -> None:
        bot = ctx.bot
        guild_id = ctx.guild.id if ctx.guild is not None else None
        mode = await resolve_mode(bot, ctx.author.id, guild_id)

        if mode != "edge":
            await ctx.send(f"**Error**: Cannot set pitch for the {mode} mode")
            return

        if value is None:
            await bot.db.update_user_voice(ctx.author.id, mode, pitch=None)
            await ctx.send("Reset your pitch")
            return

        low, high = PITCH_RANGE
        if value < low or value > high:
            await ctx.send(f"**Error**: Cannot set pitch below {low}Hz or above {high}Hz")
            return

        await bot.db.update_user_voice(ctx.author.id, mode, pitch=int(value))
        await ctx.send(f"Your pitch is now: {_fmt_signed(int(value), 'Hz')}")

    async def _apply_volume(self, ctx: commands.Context[Any], value: Optional[int]) -> None:
        bot = ctx.bot
        guild_id = ctx.guild.id if ctx.guild is not None else None
        mode = await resolve_mode(bot, ctx.author.id, guild_id)

        if mode != "edge":
            await ctx.send(f"**Error**: Cannot set volume for the {mode} mode")
            return

        if value is None:
            await bot.db.update_user_voice(ctx.author.id, mode, volume=None)
            await ctx.send("Reset your volume")
            return

        low, high = VOLUME_RANGE
        if value < low or value > high:
            await ctx.send(f"**Error**: Cannot set volume below {low}% or above {high}%")
            return

        await bot.db.update_user_voice(ctx.author.id, mode, volume=int(value))
        await ctx.send(f"Your volume is now: {_fmt_signed(int(value), '%')}")

    # Discord allows at most 25 application subcommands per group, so pitch and
    # volume live under `/set voice_tuning pitch|volume` on slash commands.
    @set_group.group(
        name="voice_tuning",
        description="Changes the pitch and volume offsets of your TTS voice (Edge mode only)",
        case_insensitive=True,
        invoke_without_command=True,
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def voice_tuning(self, ctx: commands.Context[Any]) -> None:
        await help_module.send_help(ctx, "set voice_tuning")

    @voice_tuning.command(
        name="pitch",
        description="Changes the pitch offset of your TTS voice (Edge mode only)",
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.describe(value="The pitch offset in Hz (-50 to 50), leave blank to reset")
    async def voice_tuning_pitch(
        self, ctx: commands.Context[Any], value: Optional[int] = None
    ) -> None:
        await self._apply_pitch(ctx, value)

    @voice_tuning.command(
        name="volume",
        description="Changes the volume offset of your TTS voice (Edge mode only)",
        extras={"category": "Settings"},
    )
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.describe(value="The volume offset in % (-90 to 100), leave blank to reset")
    async def voice_tuning_volume(
        self, ctx: commands.Context[Any], value: Optional[int] = None
    ) -> None:
        await self._apply_volume(ctx, value)

    # Prefix-only shortcuts so `-set pitch 5` / `-set volume 20` keep working
    # without counting toward Discord's 25 slash subcommand limit.
    @set_group.command(
        name="pitch",
        description="Changes the pitch offset of your TTS voice (Edge mode only)",
        with_app_command=False,
        hidden=True,
        extras={"category": "Settings", "hidden": True},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def set_pitch_alias(
        self, ctx: commands.Context[Any], value: Optional[int] = None
    ) -> None:
        await self._apply_pitch(ctx, value)

    @set_group.command(
        name="volume",
        description="Changes the volume offset of your TTS voice (Edge mode only)",
        with_app_command=False,
        hidden=True,
        extras={"category": "Settings", "hidden": True},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def set_volume_alias(
        self, ctx: commands.Context[Any], value: Optional[int] = None
    ) -> None:
        await self._apply_volume(ctx, value)

    @set_group.command(
        name="nick",
        description='Replaces your username in "<user> said" with a given name',
        aliases=["nick_name", "nickname", "name"],
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.describe(
        user="The user to set the nick for, defaults to you",
        nickname="The nickname to set, leave blank to reset",
    )
    async def set_nick(
        self,
        ctx: commands.Context[Any],
        user: Optional[discord.Member] = None,
        *,
        nickname: Optional[str] = None,
    ) -> None:
        guild = ctx.guild
        author = ctx.author
        target = user or author

        if target.id != author.id:
            perms = ctx.channel.permissions_for(author)
            if not perms.manage_nicknames:
                await ctx.send(
                    "**Error**: You need permission to set other people's nicknames!"
                )
                return

        if nickname is not None:
            if len(nickname) > 100:
                await ctx.send(
                    "**Error**: You can't have more than 100 characters in your nickname!"
                )
                return
            if "<" in nickname and ">" in nickname:
                await ctx.send(
                    "**Error**: You can't have mentions/emotes in your nickname!"
                )
                return
            await ctx.bot.db.set_nickname(guild.id, target.id, nickname)
            await ctx.send(f"Changed {target.name}'s nickname to {nickname}")
        else:
            await ctx.bot.db.delete_nickname(guild.id, target.id)
            await ctx.send(f"Reset {target.name}'s nickname")

    # ------------------------------------------------------------------- avatar
    @set_group.command(
        name="avatar",
        description="Changes the bot's avatar for this server",
        extras={"category": "Extra Commands"},
    )
    @commands.guild_only()
    @commands.has_permissions(manage_nicknames=True)
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_nicknames=True)
    @app_commands.describe(new_avatar="The new avatar for the bot (PNG or JPEG)")
    async def set_avatar(
        self, ctx: commands.Context[Any], new_avatar: Optional[discord.Attachment] = None
    ) -> None:
        guild = ctx.guild
        if new_avatar is None:
            await guild.me.edit(avatar=None)
            await ctx.send("Reset the bot's avatar to default!")
            return

        content_type = (new_avatar.content_type or "").split(";")[0].strip().lower()
        if content_type not in ("image/png", "image/jpeg"):
            await ui.send_error(ctx, "The bot's avatar can only be a PNG/JPEG file.")
            return

        await ctx.defer()
        data = await new_avatar.read()
        try:
            await guild.me.edit(avatar=data)
        except discord.HTTPException as exc:
            if "AVATAR_RATE_LIMIT" in str(exc):
                await ui.send_error(
                    ctx, "You are changing the avatar too fast. Try again later."
                )
                return
            raise
        await ctx.send("Set the bot's avatar!")

    # ------------------------------------------------------- hidden owner options
    @set_group.command(
        name="bot_ban",
        with_app_command=False,
        hidden=True,
        extras={"hidden": True, "owner_only": True, "category": "Settings"},
    )
    @commands.is_owner()
    @commands.bot_has_permissions(send_messages=True)
    async def set_bot_ban(
        self, ctx: commands.Context[Any], user: discord.User, value: bool
    ) -> None:
        await ctx.bot.db.update_user(user.id, bot_banned=value)
        await ctx.send(
            f"Set bot ban status for user {user.id} to `{str(value).lower()}`."
        )

    @set_group.command(
        name="gtts_disabled",
        with_app_command=False,
        hidden=True,
        extras={"hidden": True, "owner_only": True, "category": "Settings"},
    )
    @commands.is_owner()
    @commands.bot_has_permissions(send_messages=True)
    async def set_gtts_disabled(
        self, ctx: commands.Context[Any], value: bool
    ) -> None:
        bot = ctx.bot
        if bot.gtts_disabled == value:
            await ctx.send("It's already set that way, silly.")
            return
        bot.gtts_disabled = value
        if value:
            await ctx.send("Disabled gTTS globally, womp womp")
        else:
            await ctx.send(
                "Re-enabled gTTS globally, yippee!\n"
                "Make sure to check the config file though."
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Settings(bot))
