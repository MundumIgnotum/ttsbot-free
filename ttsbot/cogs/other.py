"""Extra commands: help, tts, uptime, botstats, channel, ping, invite and context menus."""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import autocomplete, help as help_module, ui
from ..constants import OPTION_SEPERATORS
from ..profiles import resolve_profile
from ..tts.engines import SynthRequest
from ..tts.translate import translate_text

log = logging.getLogger(__name__)

REPOSITORY_URL = "https://github.com/Discord-TTS/Bot"


def _process_ram_mb() -> int:
    """Best effort resident set size of the current process in MiB."""
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        handle = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize // (1024 * 1024))
    except Exception:
        pass

    try:
        with open("/proc/self/statm", "r", encoding="ascii") as statm:
            resident_pages = int(statm.read().split()[1])
        page_size = os.sysconf("SC_PAGE_SIZE")
        return int(resident_pages * page_size // (1024 * 1024))
    except Exception:
        return 0


async def _tts_impl(ctx: commands.Context[Any], author: Any, text: str) -> None:
    """Generate TTS with ``author``'s profile and send it as a file."""
    bot = ctx.bot
    guild = ctx.guild
    guild_id = guild.id if guild is not None else None
    settings = await bot.db.get_guild(guild_id) if guild_id is not None else None
    profile = await resolve_profile(bot, author.id, guild_id, settings)

    if settings is not None and settings.to_translate and settings.target_lang:
        try:
            translated = await translate_text(bot.session, text, settings.target_lang)
            if translated:
                text = translated
        except Exception as exc:
            log.warning("Translation failed for /tts: %s", exc)

    if not text or not text.strip():
        await ui.send_error(ctx, "I cannot generate TTS from an empty message!")
        return

    await ctx.defer()

    servers = getattr(bot, "servers", None)
    synthesizer = (
        servers
        if servers is not None and callable(getattr(servers, "synthesize", None))
        else bot.synth
    )
    try:
        path = await synthesizer.synthesize(
            SynthRequest(
                text=text,
                mode=profile.mode,
                voice=profile.voice,
                rate=profile.rate,
                pitch=profile.pitch,
                volume=profile.volume,
            )
        )
    except Exception:
        log.exception("Failed to generate TTS for /tts")
        await ui.send_error(ctx, "I failed to generate TTS, please try again later!")
        return

    author_name = "".join(char for char in getattr(author, "name", "") if char.isalnum())
    extension = bot.synth.extension_for(profile.mode)
    identifier = ctx.interaction.id if ctx.interaction is not None else ctx.message.id
    filename = f"{author_name}-{identifier}.{extension}"

    await ctx.send(
        content="Generated some TTS!",
        file=discord.File(path, filename=filename),
    )


# ------------------------------------------------------------ context menus
@app_commands.context_menu(name="Speak with their voice!")
async def speak_with_their_voice(
    interaction: discord.Interaction, message: discord.Message
) -> None:
    ctx = await interaction.client.get_context(interaction)  # type: ignore[union-attr]
    await _tts_impl(ctx, message.author, message.content)


@app_commands.context_menu(name="Speak with your voice!")
async def speak_with_your_voice(
    interaction: discord.Interaction, message: discord.Message
) -> None:
    ctx = await interaction.client.get_context(interaction)  # type: ignore[union-attr]
    await _tts_impl(ctx, interaction.user, message.content)


class Other(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.tree.add_command(speak_with_their_voice)
        self.bot.tree.add_command(speak_with_your_voice)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(
            speak_with_their_voice.name, type=discord.AppCommandType.message
        )
        self.bot.tree.remove_command(
            speak_with_your_voice.name, type=discord.AppCommandType.message
        )

    # --------------------------------------------------------------- commands
    @commands.hybrid_command(
        name="help",
        description="Shows help for commands!",
        extras={"category": "Extra Commands"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.describe(command="The command to get help with")
    @app_commands.autocomplete(command=autocomplete.help_command_autocomplete)
    async def help(
        self, ctx: commands.Context[Any], *, command: Optional[str] = None
    ) -> None:
        await help_module.send_help(ctx, command)

    @commands.hybrid_command(
        name="tts",
        description="Generates TTS and sends it in the current text channel!",
        extras={"category": "Extra Commands"},
    )
    @commands.bot_has_permissions(send_messages=True, attach_files=True)
    @app_commands.describe(message="The text to TTS")
    async def tts(self, ctx: commands.Context[Any], *, message: str) -> None:
        # Prefix commands are unnecessary when the message would be read anyway.
        if ctx.interaction is None and ctx.guild is not None:
            author_vc_id = getattr(
                getattr(getattr(ctx.author, "voice", None), "channel", None), "id", None
            )
            bot_member = ctx.guild.me
            bot_vc = getattr(bot_member, "voice", None) if bot_member is not None else None
            bot_vc_id = bot_vc.channel.id if bot_vc is not None and bot_vc.channel else None
            if author_vc_id is not None and author_vc_id == bot_vc_id:
                settings = await ctx.bot.db.get_guild(ctx.guild.id)
                if settings.channel == ctx.channel.id:
                    await ctx.send(
                        "You don't need to include the `/tts` for messages to be said!"
                    )
                    return

        await _tts_impl(ctx, ctx.author, message)

    @commands.hybrid_command(
        name="uptime",
        description="Shows how long Legere Bot has been online",
        extras={"category": "Extra Commands"},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def uptime(self, ctx: commands.Context[Any]) -> None:
        bot = ctx.bot
        mention = bot.user.mention if bot.user is not None else "Legere Bot"
        await ctx.send(
            f"{mention} has been up since: <t:{int(bot.start_time)}:R>"
        )

    @commands.hybrid_command(
        name="botstats",
        description="Shows various different stats",
        extras={"category": "Extra Commands"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def botstats(self, ctx: commands.Context[Any]) -> None:
        bot = ctx.bot
        start = time.perf_counter()

        guilds = list(bot.guilds)
        total_guild_count = f"{len(guilds):,}"
        total_voice_clients = str(
            sum(
                1
                for guild in guilds
                if (
                    guild.me is not None
                    and guild.me.voice is not None
                    and guild.me.voice.channel is not None
                )
                or (guild.voice_client is not None and guild.voice_client.is_connected())
            )
        )
        total_members = f"{sum(guild.member_count or 0 for guild in guilds):,}"
        shard_count = bot.shard_count or 1
        ram_usage = f"{_process_ram_mb():,}"
        sep1, sep2 = OPTION_SEPERATORS[0], OPTION_SEPERATORS[1]

        bot_user = bot.user
        embed_title = bot_user.name if bot_user is not None else "Legere Bot"
        elapsed_ms = (time.perf_counter() - start) * 1000

        embed = discord.Embed(
            title=embed_title,
            url=REPOSITORY_URL,
            colour=ui.neutral_colour(ctx),
            description=(
                "Currently in:\n"
                f"{sep2} {total_voice_clients} voice channels\n"
                f"{sep2} {total_guild_count} servers\n"
                "Currently using:\n"
                f"{sep1} {shard_count} shards\n"
                f"{sep1} {ram_usage}MB of RAM\n"
                f"and can be used by {total_members} people!"
            ),
        )
        if bot_user is not None:
            embed.set_thumbnail(url=bot_user.display_avatar.url)
        embed.set_footer(
            text=(
                f"Time to fetch: {elapsed_ms:.2f}ms\n"
                f"{ui.support_footer(bot)}\n"
                f"Repository: {REPOSITORY_URL}"
            )
        )
        await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="channel",
        description="Shows the current setup channel!",
        extras={"category": "Extra Commands"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True)
    @app_commands.guild_only()
    async def channel(self, ctx: commands.Context[Any]) -> None:
        guild = ctx.guild
        settings = await ctx.bot.db.get_guild(guild.id)
        setup_channel = (
            guild.get_channel_or_thread(settings.channel)
            if settings.channel is not None
            else None
        )
        if (
            setup_channel is not None
            and guild.me is not None
            and ui.can_view(setup_channel, guild.me)
        ):
            if settings.channel == ctx.channel.id:
                message = "You are in the setup channel already!"
            else:
                message = f"The current setup channel is: <#{settings.channel}>"
        else:
            message = "The channel hasn't been setup or is inaccessible, do `/setup #textchannel`"
        await ctx.send(message)

    @commands.hybrid_command(
        name="ping",
        description="Gets current ping to discord!",
        aliases=["lag"],
        extras={"category": "Extra Commands"},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def ping(self, ctx: commands.Context[Any]) -> None:
        ping_before = time.perf_counter()
        ping_msg = await ctx.send("Loading!")
        elapsed_ms = (time.perf_counter() - ping_before) * 1000
        await ping_msg.edit(content=f"Current Latency: {elapsed_ms:.0f}ms")

    @commands.hybrid_command(
        name="invite",
        description="Sends the instructions to invite Legere Bot and join the support server!",
        extras={"category": "Extra Commands"},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def invite(self, ctx: commands.Context[Any]) -> None:
        bot = ctx.bot
        view = ui.InviteView(ui.invite_url(bot), bot.config.support_server_invite)
        await ctx.send(view=view)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Other(bot))
