"""Bot server selection command: /setserverviaping (pool de servidores de TTS)."""

from __future__ import annotations

import contextlib
import logging
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..server_pool import SELECTION_MANUAL

log = logging.getLogger(__name__)

AUTO_OPTION_VALUE = "auto"
NODE_OPTION_PREFIX = "node:"

STATUS_EMOJI = {
    "online": "✅",
    "offline": "❌",
    "unauthorized": "🔒",
    "error": "⚠️",
    "unknown": "❓",
}


def _short_status(node: Any) -> str:
    if node.status == "online":
        if node.ping_ms is not None:
            return f"{node.ping_ms:.0f} ms"
        return "online"
    return {
        "offline": "offline",
        "unauthorized": "unauthorized",
        "error": "error",
    }.get(node.status, "not checked")


def status_text(node: Any, *, cooling_down: bool = False) -> str:
    """Texto de status de um servidor (usado no embed e nos testes)."""
    if node.status == "online":
        ping = f"{node.ping_ms:.0f} ms" if node.ping_ms is not None else "online"
        text = f"Online — {ping}"
        if cooling_down:
            text += " (temporarily skipped after a TTS error)"
        return text
    if node.status == "offline":
        return "Offline" + (f" — {node.last_error}" if node.last_error else "")
    if node.status == "unauthorized":
        return "Unauthorized — check BOT_SERVER_SECRET"
    if node.status == "error":
        return "Error" + (f" — {node.last_error}" if node.last_error else "")
    return "Not checked yet"


def build_select_options(pool: Any) -> list[discord.SelectOption]:
    """Opcoes do menu: Automatico + um servidor por opcao (com o ping)."""
    options = [
        discord.SelectOption(
            label="Automatic (lowest ping)",
            value=AUTO_OPTION_VALUE,
            description="Use the online server with the lowest ping (failover automatic)",
            emoji="⚙️",
            default=pool.mode != SELECTION_MANUAL,
        )
    ]
    for node in pool.nodes[:24]:
        status = _short_status(node)
        label = f"{node.name} — {status}"[:100]
        description = f"{status_text(node, cooling_down=False)} · {node.url}"[:100]
        options.append(
            discord.SelectOption(
                label=label,
                value=f"{NODE_OPTION_PREFIX}{node.order}",
                description=description,
                emoji=STATUS_EMOJI.get(node.status, "❓"),
                default=pool.mode == SELECTION_MANUAL and pool.pinned_url == node.url,
            )
        )
    return options


def build_server_embed(pool: Any) -> discord.Embed:
    """Embed com o modo atual, o servidor em uso e o ping de cada servidor."""
    embed = discord.Embed(title="Bot Servers", colour=discord.Colour(0x3498DB))
    if not pool.enabled:
        if not pool.configured:
            embed.description = (
                "No bot servers are configured. TTS audio is generated locally by this bot.\n"
                "Set `BOT_SERVERS` and `BOT_SERVER_SECRET` in the bot's environment to use "
                "extra TTS servers."
            )
        else:
            embed.description = (
                "Bot servers are configured, but `BOT_SERVER_SECRET` is missing or shorter "
                "than 16 characters, so they are disabled.\n"
                "TTS audio is generated locally by this bot."
            )
        embed.set_footer(
            text="Configure the bot servers and restart the bot to enable this menu."
        )
        return embed

    lines: list[str] = []
    pinned = pool.pinned_node
    if pool.mode == SELECTION_MANUAL and pinned is not None:
        line = f"Selection: **Manual** — pinned to **{pinned.name}**"
        if pinned.status != "online":
            line += f" (currently {_short_status(pinned)}; failover is active)"
        elif pool.is_cooling_down(pinned):
            line += " (temporarily skipped after a TTS error; failover is active)"
        lines.append(line)
    else:
        lines.append("Selection: **Automatic** (online server with the lowest ping)")
    current = pool.active_node()
    if current is not None:
        lines.append(f"Currently using: **{current.name}** ({current.ping_ms:.0f} ms)")
    else:
        lines.append("Currently using: **Local TTS** (no bot server is online)")
    embed.description = "\n".join(lines)[:4096]

    for node in pool.nodes:
        marker = ""
        if pool.mode == SELECTION_MANUAL and pool.pinned_url == node.url:
            marker = " · pinned"
        name = f"{STATUS_EMOJI.get(node.status, '❓')} {node.name}{marker}"[:256]
        cooling = pool.is_cooling_down(node)
        value = status_text(node, cooling_down=cooling)
        value += f"\n`{node.url}`"
        if cooling and node.last_synth_error:
            value += f"\nLast TTS error: {node.last_synth_error}"
        embed.add_field(name=name, value=value[:1024], inline=False)

    embed.set_footer(
        text=(
            "Pick a server in the menu below. Automatic uses the lowest ping and "
            "fails over if a server goes down."
        )
    )
    return embed


class ServerSelectView(discord.ui.View):
    """Menu de selecao do servidor do bot (apenas o autor do comando pode usar)."""

    def __init__(self, author_id: int, pool: Any, *, timeout: float = 300.0):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.pool = pool
        self.message: Any = None
        self.select: discord.ui.Select = discord.ui.Select(
            placeholder="Select a server...",
            min_values=1,
            max_values=1,
            options=build_select_options(pool),
            row=0,
        )
        self.select.callback = self._on_select  # type: ignore[method-assign]
        self.add_item(self.select)

    def refresh(self) -> None:
        self.select.options = build_select_options(self.pool)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "This menu is not for you!", ephemeral=True
            )
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        values = list(getattr(self.select, "values", None) or [])
        if not values:
            return
        choice = values[0]
        if choice == AUTO_OPTION_VALUE:
            await self.pool.set_auto()
        else:
            node = None
            if choice.startswith(NODE_OPTION_PREFIX):
                with contextlib.suppress(ValueError):
                    node = self.pool.node_for_order(
                        int(choice[len(NODE_OPTION_PREFIX) :])
                    )
            if node is None:
                await interaction.response.send_message(
                    "That bot server is no longer configured.", ephemeral=True
                )
                return
            await self.pool.set_pinned(node.url)
        self.refresh()
        await interaction.response.edit_message(
            embed=build_server_embed(self.pool), view=self
        )

    async def on_timeout(self) -> None:
        self.select.disabled = True
        if self.message is not None:
            with contextlib.suppress(Exception):
                await self.message.edit(view=self)


class Servers(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(
        name="setserverviaping",
        description=(
            "Shows the bot servers with their ping and lets you choose one (or Automatic)"
        ),
        extras={"category": "Settings"},
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def setserverviaping(self, ctx: commands.Context[Any]) -> None:
        bot = ctx.bot
        pool = getattr(bot, "servers", None)
        if pool is None:
            await ui.send_error(ctx, "Bot server selection is not available on this bot.")
            return
        ephemeral = ctx.interaction is not None
        await ctx.defer(ephemeral=ephemeral)
        if pool.enabled:
            # Pings frescos antes de montar o menu (o embed mostra os valores atuais).
            with contextlib.suppress(Exception):
                await pool.ping_all()
        embed = build_server_embed(pool)
        if not pool.enabled:
            await ctx.send(embed=embed, ephemeral=ephemeral)
            return
        view = ServerSelectView(ctx.author.id, pool)
        view.message = await ctx.send(embed=embed, view=view, ephemeral=ephemeral)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Servers(bot))
