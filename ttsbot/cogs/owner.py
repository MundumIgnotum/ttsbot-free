"""Owner-only prefix commands."""

from __future__ import annotations

from typing import Any

from discord.ext import commands


class Owner(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(
        name="sync",
        hidden=True,
        extras={"hidden": True, "owner_only": True, "category": "Owner"},
    )
    @commands.is_owner()
    async def sync(self, ctx: commands.Context[Any]) -> None:
        synced = await self.bot.sync_commands(global_sync=True)
        await ctx.send(f"Synced {len(synced)} application commands.")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Owner(bot))
