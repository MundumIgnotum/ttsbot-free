"""Premium commands (kept for compatibility; everything is free in this version)."""

from __future__ import annotations

from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

PREMIUM_INFO_MESSAGE = (
    "Legere Bot is completely free in this version! Every feature that used to be premium, "
    "including every voice mode (`/set mode`), all Edge Neural voices (`/set voice`), "
    "TTS translation (`/set translation`) and the extra server limits, is unlocked for "
    "everyone. No Patreon subscription is needed!"
)


class Premium(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_group(
        name="premium",
        description="Shows how you can help support Legere Bot's development and hosting!",
        aliases=["purchase", "donate"],
        case_insensitive=True,
        invoke_without_command=True,
        extras={"category": "Premium"},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def premium(self, ctx: commands.Context[Any]) -> None:
        await ctx.send(PREMIUM_INFO_MESSAGE)

    @premium.command(
        name="info",
        description="Shows how you can help support Legere Bot's development and hosting!",
        extras={"category": "Premium"},
    )
    @commands.bot_has_permissions(send_messages=True)
    async def premium_info(self, ctx: commands.Context[Any]) -> None:
        await ctx.send(PREMIUM_INFO_MESSAGE)

    @premium.command(
        name="list",
        description="Lists all servers you activated for Legere Bot Premium",
        extras={"category": "Premium"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def premium_list(self, ctx: commands.Context[Any]) -> None:
        await ctx.send(
            "Everything in this version of Legere Bot is free, so you don't have any premium "
            "servers — every server already has every feature unlocked!"
        )

    @premium.command(
        name="activate",
        description="Activates a server for Legere Bot Premium!",
        extras={"category": "Premium"},
    )
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    async def premium_activate(self, ctx: commands.Context[Any]) -> None:
        await ctx.send(
            "This server already has every feature unlocked for free, so there is no "
            "need to activate premium!"
        )

    @premium.command(
        name="deactivate",
        description="Deactivates a server from Legere Bot Premium.",
        extras={"category": "Premium"},
    )
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def premium_deactivate(self, ctx: commands.Context[Any]) -> None:
        await ctx.send(
            "The selected server isn't activated for premium, so I can't deactivate it!"
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Premium(bot))
