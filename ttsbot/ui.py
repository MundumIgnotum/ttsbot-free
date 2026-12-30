"""Discord UI helpers: embeds, confirmation dialogs, paginator and select menus."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from typing import Any, Awaitable, Callable

import discord
from discord.ext import commands

from .constants import FREE_NEUTRAL_COLOUR

log = logging.getLogger(__name__)


# ------------------------------------------------------------------- embeds
def neutral_colour(ctx: commands.Context[Any]) -> discord.Colour:
    guild = ctx.guild
    if guild is not None and guild.me is not None:
        try:
            colour = guild.me.color
            if colour is not None and colour.value:
                return colour
        except Exception:
            pass
    return discord.Colour(FREE_NEUTRAL_COLOUR)


def _brand_name(bot: Any) -> str:
    config = getattr(bot, "config", None)
    return getattr(config, "bot_name", None) or "Legere Bot"


def footer_text(bot: Any) -> str:
    invite = getattr(bot.config, "support_server_invite", None)
    if invite:
        return f"Support server: {invite}"
    return f"{_brand_name(bot)} • every feature is free"


def support_footer(bot: Any) -> str:
    invite = getattr(bot.config, "support_server_invite", None)
    if invite:
        return f"Support Server: {invite}"
    return f"{_brand_name(bot)} • every feature is free"


def random_footer(bot: Any) -> str:
    options = [
        "There are loads of customizable settings, check out `/help set`",
        "Every feature is free and unlocked for everyone, check out `/help set`!",
        "Check out `/voices` to see every free voice available!",
    ]
    invite = getattr(bot.config, "support_server_invite", None)
    if invite:
        options.append(
            f"If you find a bug or want to ask a question, join the support server: {invite}"
        )
    return random.choice(options)


def build_error_embed(bot: Any, author: Any, message: str) -> discord.Embed:
    embed = discord.Embed(
        title="An Error Occurred!",
        description=message,
        colour=discord.Colour(0xFF0000),
    )
    embed.set_author(
        name=getattr(author, "display_name", author.name),
        icon_url=author.display_avatar.url,
    )
    embed.set_footer(text=support_footer(bot))
    return embed


async def send_error(ctx: commands.Context[Any], message: str) -> Any:
    """Send the red "An Error Occurred!" embed (falls back to text without embed permission)."""
    guild = ctx.guild
    can_embed = True
    if guild is not None and guild.me is not None:
        try:
            can_embed = ctx.channel.permissions_for(guild.me).embed_links
        except Exception:
            can_embed = True
    ephemeral = ctx.interaction is not None
    if not can_embed:
        try:
            return await ctx.send(f"**An error occurred:** {message}", ephemeral=ephemeral)
        except Exception:
            return None
    embed = build_error_embed(ctx.bot, ctx.author, message)
    try:
        return await ctx.send(embed=embed, ephemeral=ephemeral)
    except Exception:
        return None


def error_embed(title: str, description: str | None = None) -> discord.Embed:
    embed = discord.Embed(title=title, colour=discord.Colour(0xFF0000))
    if description:
        embed.description = description
    return embed


def warning_embed(title: str, footer: str | None = None) -> discord.Embed:
    embed = discord.Embed(title=title, colour=discord.Colour(0xFEE75C))
    if footer:
        embed.set_footer(text=footer)
    return embed


# --------------------------------------------------------- confirm dialog UI
class ConfirmView(discord.ui.View):
    def __init__(self, author_id: int, yes_label: str, no_label: str, *, timeout: float = 300.0):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.result: bool | None = None
        self.future: asyncio.Future[bool | None] = asyncio.get_running_loop().create_future()
        self.message: Any = None

        yes_button = discord.ui.Button(label=yes_label[:80], style=discord.ButtonStyle.success)
        no_button = discord.ui.Button(label=no_label[:80], style=discord.ButtonStyle.danger)
        yes_button.callback = self._make_callback(True)
        no_button.callback = self._make_callback(False)
        self.add_item(yes_button)
        self.add_item(no_button)

    def _make_callback(self, value: bool) -> Callable[[discord.Interaction], Awaitable[None]]:
        async def callback(interaction: discord.Interaction) -> None:
            await self._choose(interaction, value)

        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "This confirmation is not for you!", ephemeral=True
            )
            return False
        return True

    async def _choose(self, interaction: discord.Interaction, value: bool) -> None:
        self.result = value
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        with contextlib.suppress(discord.HTTPException):
            await interaction.response.edit_message(view=self)
        if not self.future.done():
            self.future.set_result(value)
        self.stop()

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        if self.message is not None:
            with contextlib.suppress(Exception):
                await self.message.edit(view=self)
        if not self.future.done():
            self.future.set_result(None)


async def confirm_dialog(
    ctx: commands.Context[Any],
    question: str,
    yes_label: str = "Yes",
    no_label: str = "No",
    *,
    timeout: float = 300.0,
) -> bool | None:
    view = ConfirmView(ctx.author.id, yes_label, no_label, timeout=timeout)
    view.message = await ctx.send(
        question, view=view, ephemeral=ctx.interaction is not None
    )
    try:
        return await view.future
    except asyncio.CancelledError:
        return None


# ----------------------------------------------------------- voice paginator
class VoicePaginatorView(discord.ui.View):
    def __init__(
        self,
        pages: list[str],
        start: int,
        make_embed: Callable[[int], discord.Embed],
        author_id: int,
        *,
        timeout: float = 300.0,
    ):
        super().__init__(timeout=timeout)
        self.pages = pages
        self.index = max(0, min(start, len(pages) - 1)) if pages else 0
        self.make_embed = make_embed
        self.author_id = author_id
        self.message: Any = None

        specs: list[tuple[str, Callable[[discord.Interaction], Awaitable[None]]]] = [
            ("⏮️", self._jump_start),
            ("◀", self._prev),
            ("⏹️", self._stop),
            ("▶️", self._next),
            ("⏭️", self._jump_end),
        ]
        for emoji, handler in specs:
            button = discord.ui.Button(emoji=emoji, style=discord.ButtonStyle.primary)
            button.callback = handler  # type: ignore[method-assign]
            self.add_item(button)
        self._refresh()

    def _refresh(self) -> None:
        buttons = [c for c in self.children if isinstance(c, discord.ui.Button)]
        if len(buttons) < 5:
            return
        at_start = self.index <= 0
        at_end = self.index >= len(self.pages) - 1
        buttons[0].disabled = at_start
        buttons[1].disabled = at_start
        buttons[3].disabled = at_end
        buttons[4].disabled = at_end

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "This menu is not for you!", ephemeral=True
            )
            return False
        return True

    async def _update(self, interaction: discord.Interaction) -> None:
        self._refresh()
        await interaction.response.edit_message(embed=self.make_embed(self.index), view=self)

    async def _jump_start(self, interaction: discord.Interaction) -> None:
        self.index = 0
        await self._update(interaction)

    async def _prev(self, interaction: discord.Interaction) -> None:
        self.index = max(0, self.index - 1)
        await self._update(interaction)

    async def _next(self, interaction: discord.Interaction) -> None:
        self.index = min(len(self.pages) - 1, self.index + 1)
        await self._update(interaction)

    async def _jump_end(self, interaction: discord.Interaction) -> None:
        self.index = len(self.pages) - 1
        await self._update(interaction)

    async def _stop(self, interaction: discord.Interaction) -> None:
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        with contextlib.suppress(discord.HTTPException):
            await interaction.response.edit_message(view=self)
        self.stop()

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        if self.message is not None:
            with contextlib.suppress(Exception):
                await self.message.edit(view=self)


# ------------------------------------------------------------ channel select
class ChannelSelectView(discord.ui.View):
    def __init__(
        self,
        author_id: int,
        channels: list[discord.TextChannel],
        *,
        timeout: float = 300.0,
    ):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.selected_id: int | None = None
        self.future: asyncio.Future[int | None] = asyncio.get_running_loop().create_future()
        self.message: Any = None

        for row, start in enumerate(range(0, len(channels), 25)):
            chunk = channels[start : start + 25]
            select: discord.ui.Select = discord.ui.Select(
                placeholder="Select a channel!" if row == 0 else f"Select a channel! ({row + 1})",
                options=[
                    discord.SelectOption(label=channel.name[:100], value=str(channel.id))
                    for channel in chunk
                ],
                row=row,
            )
            select.callback = self._make_callback(select)  # type: ignore[method-assign]
            self.add_item(select)

    def _make_callback(self, select: discord.ui.Select) -> Callable[[discord.Interaction], Awaitable[None]]:
        async def callback(interaction: discord.Interaction) -> None:
            await self._choose(interaction, select)

        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "This menu is not for you!", ephemeral=True
            )
            return False
        return True

    async def _choose(self, interaction: discord.Interaction, select: discord.ui.Select) -> None:
        if not select.values:
            return
        self.selected_id = int(select.values[0])
        for item in self.children:
            if isinstance(item, discord.ui.Select):
                item.disabled = True
        with contextlib.suppress(discord.HTTPException):
            await interaction.response.edit_message(
                content=f"Selected <#{self.selected_id}>!", view=self
            )
        if not self.future.done():
            self.future.set_result(self.selected_id)
        self.stop()

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Select):
                item.disabled = True
        if self.message is not None:
            with contextlib.suppress(Exception):
                await self.message.edit(view=self)
        if not self.future.done():
            self.future.set_result(None)


async def pick_channel(ctx: commands.Context[Any], channels: list[discord.TextChannel]) -> int | None:
    view = ChannelSelectView(ctx.author.id, channels)
    view.message = await ctx.send("Select a channel!", view=view)
    try:
        return await view.future
    except asyncio.CancelledError:
        return None


# -------------------------------------------------------------------- invite
class InviteView(discord.ui.View):
    def __init__(self, invite_url: str, support_invite: str | None = None):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="Invite the Bot!", url=invite_url, style=discord.ButtonStyle.link))
        if support_invite:
            self.add_item(
                discord.ui.Button(label="Get Support!", url=support_invite, style=discord.ButtonStyle.link)
            )


def can_view(channel: Any, member: Any) -> bool:
    """Return whether ``member`` can view ``channel`` (falls back to the category)."""
    try:
        perms = channel.permissions_for(member)
        if perms.view_channel:
            return True
    except Exception:
        return False
    parent = getattr(channel, "parent", None)
    if parent is not None:
        try:
            return parent.permissions_for(member).view_channel
        except Exception:
            return False
    return False


def invite_url(bot: Any) -> str:
    permissions = discord.Permissions(
        view_channel=True,
        send_messages=True,
        embed_links=True,
        attach_files=True,
        add_reactions=True,
        read_message_history=True,
        connect=True,
        speak=True,
        manage_nicknames=True,
        use_application_commands=True,
    )
    return discord.utils.oauth_url(
        bot.user.id, permissions=permissions, scopes=("bot", "applications.commands")
    )
