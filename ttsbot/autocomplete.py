"""Slash command autocomplete callbacks shared by the cogs."""

from __future__ import annotations

from typing import Any, Callable, Iterable

import discord
from discord import app_commands

from .catalog import DEFAULT_MODE, normalize_mode
from .profiles import resolve_mode


def _choice(label: str, value: str) -> app_commands.Choice[str]:
    return app_commands.Choice(name=label[:100], value=value[:100])


async def _user_mode(interaction: discord.Interaction) -> str:
    bot = interaction.client
    try:
        return await resolve_mode(bot, interaction.user.id, interaction.guild_id)
    except Exception:
        return DEFAULT_MODE


async def voice_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    """Voices for the user's effective mode (used by ``/set voice``)."""
    try:
        bot = interaction.client
        mode = await _user_mode(interaction)
        return [
            _choice(label, value)
            for label, value in bot.catalog.autocomplete_voices(mode, current)
        ]
    except Exception:
        return []


async def server_voice_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    """Voices for the guild's default mode (used by ``/set server_voice``)."""
    try:
        bot = interaction.client
        mode = DEFAULT_MODE
        if interaction.guild_id is not None:
            settings = await bot.db.get_guild(interaction.guild_id)
            mode = normalize_mode(settings.voice_mode) or DEFAULT_MODE
        return [
            _choice(label, value)
            for label, value in bot.catalog.autocomplete_voices(mode, current)
        ]
    except Exception:
        return []


async def translation_lang_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    try:
        bot = interaction.client
        return [
            _choice(label, value)
            for label, value in bot.catalog.autocomplete_translation_langs(current)
        ]
    except Exception:
        return []


async def help_command_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    try:
        from .help import help_entries

        cur = (current or "").strip().lower()
        entries = help_entries(interaction.client)
        scored: list[tuple[int, int, str, str]] = []
        for name, description in entries:
            low = name.lower()
            if cur and cur not in low:
                continue
            if not cur or low.startswith(cur):
                score = 0
            elif any(part.startswith(cur) for part in low.split(" ")):
                score = 1
            else:
                score = 2
            scored.append((score, len(name), name, description))
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return [_choice(name, name) for _, _, name, _ in scored[:25]]
    except Exception:
        return []


def limit_autocomplete(suggestions: Iterable[str]) -> Callable[..., Any]:
    """Build an autocomplete callback that offers fixed limit suggestions."""
    options = tuple(suggestions)

    async def _autocomplete(
        interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        cur = (current or "").strip().lower()
        if not cur:
            return [_choice(option, option) for option in options[:25]]
        matching = [option for option in options if cur in option.lower()]
        matching.sort(key=lambda option: (0 if option.lower().startswith(cur) else 1, options.index(option)))
        return [_choice(option, option) for option in matching[:25]]

    return _autocomplete


async def empty_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    return []
