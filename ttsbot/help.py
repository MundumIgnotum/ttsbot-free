"""Help command embed builder, ported from the original bot's ``help.rs``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

import discord
from discord import app_commands
from discord.ext import commands

from .ui import neutral_colour

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

MAX_DESCRIPTION = 4096


def _is_hidden(command: commands.Command[Any, Any, Any]) -> bool:
    return bool(command.extras.get("hidden")) or bool(getattr(command, "hidden", False))


def _is_owner_only(command: commands.Command[Any, Any, Any]) -> bool:
    return bool(command.extras.get("owner_only"))


def _unique_top_level(bot: "TTSBot") -> list[commands.Command[Any, Any, Any]]:
    seen: set[int] = set()
    result: list[commands.Command[Any, Any, Any]] = []
    for command in bot.commands:
        if id(command) in seen:
            continue
        seen.add(id(command))
        result.append(command)
    return result


def _visible_subcommands(group: commands.Group[Any, Any, Any]) -> list[commands.Command[Any, Any, Any]]:
    seen: set[int] = set()
    result: list[commands.Command[Any, Any, Any]] = []
    for sub in group.commands:
        if id(sub) in seen or _is_hidden(sub):
            continue
        seen.add(id(sub))
        result.append(sub)
    return result


def _visible_params(command: commands.Command[Any, Any, Any]) -> list[commands.Parameter]:
    hidden = set(command.extras.get("hide_params", ()) or ())
    params: list[commands.Parameter] = []
    for name, param in command.clean_params.items():
        if name in hidden or name.startswith("_"):
            continue
        params.append(param)
    return params


def _format_params(command: commands.Command[Any, Any, Any]) -> str:
    parts: list[str] = []
    for param in _visible_params(command):
        if param.required:
            parts.append(f" <{param.name}>")
        else:
            parts.append(f" [{param.name}]")
    return "".join(parts)


def _param_descriptions(command: commands.Command[Any, Any, Any]) -> dict[str, str]:
    descriptions: dict[str, str] = {}
    app_command = getattr(command, "app_command", None)
    if isinstance(app_command, app_commands.Command):
        for param in app_command.parameters:
            text = str(param.description) if param.description else ""
            if text and text != "No description provided":
                descriptions[param.name] = text
    for name, param in command.clean_params.items():
        if name in descriptions:
            continue
        text = getattr(param, "description", None)
        if text:
            descriptions[name] = str(text)
    return descriptions


def _command_description(command: commands.Command[Any, Any, Any]) -> str:
    description = command.description or command.help or ""
    description = description.strip()
    return description or "no description"


def _show_group_description(groups: Iterable[tuple[str, list[commands.Command[Any, Any, Any]]]]) -> str:
    lines: list[str] = []
    for category, cmds in groups:
        lines.append(f"**__{category}__**")
        for command in cmds:
            lines.append(
                f"`/{command.qualified_name}{_format_params(command)}`: {_command_description(command)}"
            )
    return "\n".join(lines)


def _group_mapping(bot: "TTSBot") -> list[tuple[str, list[commands.Command[Any, Any, Any]]]]:
    mapping: dict[str, list[commands.Command[Any, Any, Any]]] = {}
    for command in _unique_top_level(bot):
        if _is_hidden(command):
            continue
        category = command.extras.get("category") or "Uncategoried"
        mapping.setdefault(category, []).append(command)
    return list(mapping.items())


def _collect_help_entries(
    commands_iter: Iterable[commands.Command[Any, Any, Any]],
    entries: list[tuple[str, str]],
) -> None:
    seen: set[int] = set()
    for command in commands_iter:
        if id(command) in seen:
            continue
        seen.add(id(command))
        if _is_hidden(command) or _is_owner_only(command):
            continue
        if isinstance(command, commands.Group) and command.commands:
            _collect_help_entries(command.commands, entries)
        else:
            entries.append((command.qualified_name, _command_description(command)))


def help_entries(bot: "TTSBot") -> list[tuple[str, str]]:
    """(qualified_name, description) pairs for the help autocomplete."""
    entries: list[tuple[str, str]] = []
    _collect_help_entries(_unique_top_level(bot), entries)
    return entries


def _find_command(bot: "TTSBot", name: str) -> commands.Command[Any, Any, Any] | None:
    top = bot.get_command(name)
    return top


async def send_help(ctx: commands.Context[Any], command: str | None = None) -> None:
    """Send the help embed (root, group or single command), like ``/help [command]``."""
    bot: "TTSBot" = ctx.bot
    user = bot.user
    bot_name = user.name if user is not None else "Legere Bot"
    mode = "root"
    target: commands.Command[Any, Any, Any] | None = None
    target_group: commands.Group[Any, Any, Any] | None = None

    parts = command.split() if command else []
    if parts:
        top_name = parts[0]
        top = _find_command(bot, top_name)
        if top is None:
            await ctx.send(f"No command called {top_name} found!")
            return

        current: commands.Command[Any, Any, Any] = top
        for index, part in enumerate(parts[1:], start=1):
            remaining = " ".join(parts[index:])
            sub = None
            if isinstance(current, commands.Group):
                sub = current.get_command(part)
            if sub is None:
                await ctx.send(
                    f"The group {current.name} does not have a subcommand called {remaining}!"
                )
                return
            current = sub

        if _is_owner_only(current):
            is_owner = False
            try:
                is_owner = await bot.is_owner(ctx.author)
            except Exception:
                is_owner = False
            if not is_owner:
                await ctx.send("This command is only available to the bot owner!")
                return

        if isinstance(current, commands.Group) and current.commands:
            mode = "group"
            target = current
            target_group = current
        else:
            mode = "command"
            target = current

    if mode == "root":
        title = f"{bot_name} Help!"
        description = _show_group_description(_group_mapping(bot))
        footer = "Use `/help [command]` for more info on a command"
    elif mode == "group" and target is not None:
        assert target_group is not None
        title = f"{target.qualified_name} Help!"
        subcommands = _visible_subcommands(target_group)
        description = _show_group_description([(target.qualified_name, subcommands)])
        footer = f"Use `/help {target.qualified_name} [command]` for more info on a command"
    else:
        assert target is not None
        title = f"{target.qualified_name} Help!"
        description = f"{_command_description(target)}\n```/{target.qualified_name}{_format_params(target)}```\n"
        descriptions = _param_descriptions(target)
        params = _visible_params(target)
        if params:
            lines = ["__**Parameter Descriptions**__"]
            for param in params:
                lines.append(f"`{param.name}`: {descriptions.get(param.name, 'no description')}")
            description += "\n" + "\n".join(lines)
        footer = "Use `/help [command]` for more info on a command"

    embed = discord.Embed(
        title=title,
        description=description[:MAX_DESCRIPTION],
        colour=neutral_colour(ctx),
    )
    embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
    embed.set_footer(text=footer)
    await ctx.send(embed=embed)
