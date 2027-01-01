"""Tests for the loaded bot: command tree, help embeds and autocomplete."""

from __future__ import annotations

import re
from types import SimpleNamespace

import discord
import pytest
from discord.ext import commands

from tests.fakes import FakeGuild, FakeMember, FakeMessage, FakeTextChannel
from ttsbot import autocomplete
from ttsbot import help as help_module
from ttsbot.bot_core import EXTENSIONS, TTSBot
from ttsbot.config import Config

EXPECTED_SET_CHILDREN = sorted(
    [
        "audience_ignore",
        "autojoin",
        "avatar",
        "botignore",
        "channel",
        "char_limit",
        "command_prefix",
        "mode",
        "msg_length",
        "nick",
        "queue_limit",
        "repeated_characters",
        "require_voice",
        "required_prefix",
        "required_role",
        "server_mode",
        "server_voice",
        "skip_emoji",
        "speaking_rate",
        "text_in_voice",
        "translation",
        "translation_lang",
        "voice",
        "voice_tuning",
        "xsaid",
    ]
)

EXPECTED_TOP_LEVEL = {
    "help",
    "join",
    "leave",
    "clear",
    "settings",
    "setup",
    "voices",
    "tts",
    "uptime",
    "botstats",
    "channel",
    "ping",
    "invite",
    "set",
    "premium",
    "setserverviaping",
}

CONTEXT_MENU_NAMES = {"Speak with their voice!", "Speak with your voice!"}
NAME_RE = re.compile(r"^[-_\w]{1,32}$")


@pytest.fixture
async def bot(tmp_path):
    cfg = Config(
        token="test-token",
        data_dir=tmp_path / "botdata",
        ffmpeg_path="ffmpeg",
        edge_refresh_hours=0.0,
    )
    cfg.ensure_dirs()
    instance = TTSBot(cfg)
    instance._connection.user = SimpleNamespace(id=999, name="TTS Bot")
    await instance.db.connect()
    await instance.catalog.load()
    for extension in EXTENSIONS:
        await instance.load_extension(extension)
    try:
        yield instance
    finally:
        await instance.close()


@pytest.fixture
def ctx(bot):
    guild = FakeGuild(100)
    channel = FakeTextChannel(200, guild)
    guild.text_channels.append(channel)
    author = FakeMember(id=444, name="tester", guild=guild)
    message = FakeMessage("", author, guild, channel)
    context = commands.Context(
        message=message, bot=bot, view=commands.view.StringView(""), prefix="-"
    )
    context.command = bot.get_command("help")
    # Bypass discord.py's HTTP send machinery and record sends on the channel.
    context.send = channel.send  # type: ignore[method-assign]
    return context


async def test_command_prefix_callback_matches_discordpy_signature(bot):
    guild = FakeGuild(100)
    channel = FakeTextChannel(200, guild)
    guild.text_channels.append(channel)
    author = FakeMember(id=444, name="tester", guild=guild)
    message = FakeMessage("", author, guild, channel)

    # discord.py 2.7 chama command_prefix(bot, message); o bot precisa aceitar
    # os dois argumentos e devolver o prefixo global ou o do servidor.
    assert await bot.get_prefix(message) == "-"

    await bot.db.update_guild(100, prefix="!")
    assert await bot.get_prefix(message) == "!"

    dm_message = FakeMessage("", author, None, channel)
    assert await bot.get_prefix(dm_message) == "-"


def sent_embed(ctx) -> discord.Embed:
    assert ctx.channel.sent, "nothing was sent"
    _args, kwargs = ctx.channel.sent[-1]
    embed = kwargs.get("embed")
    if embed is None:
        args, _kw = ctx.channel.sent[-1]
        embed = next((a for a in args if isinstance(a, discord.Embed)), None)
    assert embed is not None, f"no embed in {ctx.channel.sent[-1]!r}"
    return embed


def sent_text(ctx) -> str:
    assert ctx.channel.sent, "nothing was sent"
    args, kwargs = ctx.channel.sent[-1]
    if "content" in kwargs and kwargs["content"] is not None:
        return str(kwargs["content"])
    if args:
        return str(args[0])
    embed = kwargs.get("embed")
    if embed is not None:
        return f"{embed.title or ''}\n{embed.description or ''}"
    return ""


# -------------------------------------------------------------- command tree
async def test_expected_extensions_and_cogs_loaded(bot):
    for extension in EXTENSIONS:
        assert extension in bot.extensions
    for cog_name in ("Main", "Other", "Settings", "Premium", "Owner", "Servers"):
        assert bot.get_cog(cog_name) is not None, cog_name


async def test_global_tree_has_all_top_level_and_context_menus(bot):
    payload = [command.to_dict(bot.tree) for command in bot.tree.get_commands()]
    by_name = {entry["name"]: entry for entry in payload}

    missing = EXPECTED_TOP_LEVEL - set(by_name)
    assert not missing, missing
    for context_name in CONTEXT_MENU_NAMES:
        assert context_name in by_name
        assert by_name[context_name]["type"] in (2, 3)
        assert "options" not in by_name[context_name]

    # The context menus must not leak into the prefix command registry as
    # top-level commands, and hidden prefix-only commands are not in the tree.
    tree_names = set(by_name)
    assert "pitch" not in tree_names
    assert "volume" not in tree_names
    assert "bot_ban" not in tree_names
    assert "sync" not in tree_names


async def test_set_group_has_25_children_with_voice_tuning(bot):
    set_payload = next(
        command.to_dict(bot.tree)
        for command in bot.tree.get_commands()
        if command.name == "set"
    )
    children = set_payload["options"]
    assert len(children) == 25
    names = sorted(child["name"] for child in children)
    assert names == EXPECTED_SET_CHILDREN
    assert "pitch" not in names
    assert "volume" not in names
    assert "help" not in names

    voice_tuning = next(child for child in children if child["name"] == "voice_tuning")
    assert voice_tuning["type"] == 2  # SUB_COMMAND_GROUP
    assert len(voice_tuning["options"]) == 2
    vt_by_name = {opt["name"]: opt for opt in voice_tuning["options"]}
    assert set(vt_by_name) == {"pitch", "volume"}
    for name, (low, high, unit) in {
        "pitch": (-50, 50, "Hz"),
        "volume": (-90, 100, "%"),
    }.items():
        option = vt_by_name[name]
        assert option["type"] == 1  # SUB_COMMAND
        assert len(option["options"]) == 1
        value = option["options"][0]
        assert value["name"] == "value"
        assert value["type"] == 4  # INTEGER
        assert value["required"] is False
        assert f"({low} to {high})" in value["description"]
        assert unit in value["description"]


async def test_tree_payload_is_valid(bot):
    payload = [command.to_dict(bot.tree) for command in bot.tree.get_commands()]
    assert len([p for p in payload if p.get("type", 1) in (2, 3)]) == 2

    def check_options(options, path):
        assert len(options) <= 25, f"{path}: too many options"
        names = set()
        for opt in options:
            name = opt["name"]
            assert NAME_RE.match(name), f"{path}: invalid option name {name!r}"
            assert name not in names, f"{path}: duplicate option {name!r}"
            names.add(name)
            assert len(opt.get("description", "")) <= 100, f"{path}/{name}: long description"
            if opt["type"] in (1, 2):
                assert opt.get("description"), f"{path}/{name}: missing description"
                check_options(opt.get("options", []), f"{path}/{name}")

    for entry in payload:
        if entry.get("type", 1) in (2, 3):
            assert entry["name"] in CONTEXT_MENU_NAMES
            continue
        assert NAME_RE.match(entry["name"]), entry["name"]
        assert len(entry["description"]) <= 100, entry["name"]
        check_options(entry.get("options", []), entry["name"])


async def test_set_prefix_children_and_hidden_aliases(bot):
    set_command = bot.get_command("set")
    assert isinstance(set_command, commands.Group)
    assert set_command.cog is bot.get_cog("Settings")

    # pitch/volume remain reachable from prefix commands as hidden aliases,
    # while the slash commands live under voice_tuning.
    alias_pitch = bot.get_command("set pitch")
    alias_volume = bot.get_command("set volume")
    nested_pitch = bot.get_command("set voice_tuning pitch")
    nested_volume = bot.get_command("set voice_tuning volume")
    assert alias_pitch is not None and alias_pitch is not nested_pitch
    assert alias_volume is not None and alias_volume is not nested_volume
    assert alias_pitch.hidden and alias_volume.hidden
    assert not nested_pitch.hidden and not nested_volume.hidden
    assert alias_pitch.callback.__name__ == "set_pitch_alias"
    assert alias_volume.callback.__name__ == "set_volume_alias"
    assert nested_pitch.callback.__name__ == "voice_tuning_pitch"
    assert nested_volume.callback.__name__ == "voice_tuning_volume"

    # case-insensitive prefix lookups still work
    assert bot.get_command("SET VOICE_TUNING PITCH") is nested_pitch
    assert bot.get_command("set PITCH") is alias_pitch
    assert bot.get_command("set bogus") is None

    # prefix-only commands must not have app command equivalents
    assert getattr(alias_pitch, "app_command", None) is None
    assert getattr(alias_volume, "app_command", None) is None
    assert nested_pitch.app_command is not None
    assert nested_volume.app_command is not None
    assert nested_pitch.app_command.parent.name == "voice_tuning"
    assert nested_pitch.app_command.parent.parent.name == "set"

    # parameter defaults: optional value (blank resets)
    assert nested_pitch.app_command.parameters[0].required is False
    assert nested_volume.app_command.parameters[0].required is False

    # `set` itself stays a hybrid group whose callback shows help
    assert set_command.invoke_without_command is True
    assert bot.get_command("set help") is None
    assert bot.get_command("set bot_ban").hidden is True
    assert bot.get_command("set gtts_disabled").hidden is True


# ---------------------------------------------------------------- help entries
async def test_help_entries_nested_leaves_and_exclusions(bot):
    entries = help_module.help_entries(bot)
    names = [name for name, _desc in entries]
    assert len(names) == len(set(names))

    assert "set voice_tuning pitch" in names
    assert "set voice_tuning volume" in names
    assert "set" not in names  # groups are represented by their leaves
    assert "set pitch" not in names
    assert "set volume" not in names
    assert "set help" not in names
    assert "set bot_ban" not in names
    assert "set gtts_disabled" not in names
    assert "sync" not in names
    assert "premium" not in names  # group with subcommands -> leaves only
    assert "premium info" in names
    assert "help" in names
    assert "join" in names

    descriptions = dict(entries)
    assert "pitch" in descriptions["set voice_tuning pitch"].lower()
    assert "volume" in descriptions["set voice_tuning volume"].lower()


# --------------------------------------------------------------------- send_help
async def test_send_help_root(bot, ctx):
    await help_module.send_help(ctx)
    embed = sent_embed(ctx)
    assert embed.title == "TTS Bot Help!"
    assert "**__Settings__**" in embed.description
    assert "**__Main__**" in embed.description or "**__Extra Commands__**" in embed.description
    assert "`/set`" in embed.description or "`/set " in embed.description
    assert "/join" in embed.description
    assert embed.footer.text.startswith("Use `/help [command]`")
    assert embed.author.name == "tester"


async def test_send_help_group_set(bot, ctx):
    await help_module.send_help(ctx, "set")
    embed = sent_embed(ctx)
    assert embed.title == "set Help!"
    assert "`/set voice_tuning`" in embed.description
    assert "`/set xsaid" in embed.description
    assert "`/set msg_length" in embed.description
    assert "`/set char_limit" in embed.description
    assert "`/set queue_limit" in embed.description
    assert "`/set repeated_characters" in embed.description
    assert "`/set speaking_rate" in embed.description
    # hidden / owner-only / prefix-only entries must not be listed
    assert "`/set pitch" not in embed.description
    assert "`/set volume" not in embed.description
    assert "`/set help" not in embed.description
    assert "`/set bot_ban" not in embed.description
    assert "`/set gtts_disabled" not in embed.description
    assert embed.footer.text == "Use `/help set [command]` for more info on a command"


async def test_send_help_group_voice_tuning(bot, ctx):
    await help_module.send_help(ctx, "set voice_tuning")
    embed = sent_embed(ctx)
    assert embed.title == "set voice_tuning Help!"
    assert "`/set voice_tuning pitch" in embed.description
    assert "`/set voice_tuning volume" in embed.description
    assert "pitch" in embed.description.lower()
    assert "volume" in embed.description.lower()
    assert embed.footer.text == (
        "Use `/help set voice_tuning [command]` for more info on a command"
    )


async def test_send_help_command_voice_tuning_pitch(bot, ctx):
    await help_module.send_help(ctx, "set voice_tuning pitch")
    embed = sent_embed(ctx)
    assert embed.title == "set voice_tuning pitch Help!"
    assert "```/set voice_tuning pitch [value]```" in embed.description
    assert "__**Parameter Descriptions**__" in embed.description
    assert "`value`: The pitch offset in Hz (-50 to 50), leave blank to reset" in embed.description
    assert embed.footer.text == "Use `/help [command]` for more info on a command"


async def test_send_help_command_voice_tuning_volume(bot, ctx):
    await help_module.send_help(ctx, "set voice_tuning volume")
    embed = sent_embed(ctx)
    assert embed.title == "set voice_tuning volume Help!"
    assert "```/set voice_tuning volume [value]```" in embed.description
    assert "`value`: The volume offset in % (-90 to 100), leave blank to reset" in embed.description


async def test_send_help_command_leaf(bot, ctx):
    await help_module.send_help(ctx, "set msg_length")
    embed = sent_embed(ctx)
    assert embed.title == "set msg_length Help!"
    assert "```/set msg_length <seconds>```" in embed.description
    assert "__**Parameter Descriptions**__" in embed.description
    assert (
        "`seconds`: Max length of TTS message in seconds (use `unlimited` for no limit)"
        in embed.description
    )


async def test_send_help_unknown_command(bot, ctx):
    await help_module.send_help(ctx, "nope")
    assert sent_text(ctx) == "No command called nope found!"


async def test_send_help_unknown_nested_subcommand(bot, ctx):
    await help_module.send_help(ctx, "set voice_tuning bogus")
    assert sent_text(ctx) == (
        "The group voice_tuning does not have a subcommand called bogus!"
    )


async def test_send_help_unknown_subcommand_on_command(bot, ctx):
    await help_module.send_help(ctx, "join extra")
    assert sent_text(ctx) == "The group join does not have a subcommand called extra!"


async def test_send_help_unknown_deep_subcommand_keeps_remainder(bot, ctx):
    await help_module.send_help(ctx, "set voice_tuning pitch extra details")
    assert sent_text(ctx) == (
        "The group pitch does not have a subcommand called extra details!"
    )


async def test_send_help_hidden_prefix_alias_renders_command(bot, ctx):
    await help_module.send_help(ctx, "set pitch")
    embed = sent_embed(ctx)
    assert embed.title == "set pitch Help!"
    assert "```/set pitch [value]```" in embed.description
    assert "`value`: no description" in embed.description or "`value`:" in embed.description


async def test_send_help_owner_only_hidden_from_non_owner(bot, ctx):
    async def not_owner(_user):
        return False

    bot.is_owner = not_owner  # type: ignore[method-assign]
    await help_module.send_help(ctx, "set bot_ban")
    assert sent_text(ctx) == "This command is only available to the bot owner!"


async def test_send_help_owner_only_visible_to_owner(bot, ctx):
    async def owner(_user):
        return True

    bot.is_owner = owner  # type: ignore[method-assign]
    await help_module.send_help(ctx, "set bot_ban")
    embed = sent_embed(ctx)
    assert embed.title == "set bot_ban Help!"
    assert "```/set bot_ban <user> <value>```" in embed.description


async def test_send_help_empty_and_whitespace_is_root(bot, ctx):
    await help_module.send_help(ctx, "   ")
    assert sent_embed(ctx).title == "TTS Bot Help!"


async def test_send_help_group_case_insensitive(bot, ctx):
    await help_module.send_help(ctx, "SET VOICE_TUNING PITCH")
    embed = sent_embed(ctx)
    assert embed.title == "set voice_tuning pitch Help!"


# ------------------------------------------------------------------ autocomplete
async def test_limit_autocomplete():
    callback = autocomplete.limit_autocomplete(["10", "30", "60", "Unlimited"])
    all_choices = await callback(SimpleNamespace(), "")
    assert [c.value for c in all_choices] == ["10", "30", "60", "Unlimited"]
    assert all(c.name == c.value for c in all_choices)

    filtered = await callback(SimpleNamespace(), "1")
    assert [c.value for c in filtered] == ["10"]
    limited = await callback(SimpleNamespace(), "unlim")
    assert [c.value for c in limited] == ["Unlimited"]
    assert await callback(SimpleNamespace(), "zzz") == []


async def test_limit_autocomplete_caps_at_25_and_orders_prefix_matches_first():
    values = [str(i) for i in range(1, 41)]
    callback = autocomplete.limit_autocomplete(values)
    choices = await callback(SimpleNamespace(), "")
    assert len(choices) == 25
    prefix = await callback(SimpleNamespace(), "2")
    assert [c.value for c in prefix][0] == "2"
    assert all("2" in c.value for c in prefix)


async def test_empty_autocomplete():
    assert await autocomplete.empty_autocomplete(SimpleNamespace(), "anything") == []


async def test_help_command_autocomplete(bot):
    interaction = SimpleNamespace(client=bot, user=SimpleNamespace(id=1), guild_id=None)

    results = await autocomplete.help_command_autocomplete(interaction, "voice_tuning")
    values = [choice.value for choice in results]
    assert "set voice_tuning pitch" in values
    assert "set voice_tuning volume" in values
    assert all("voice_tuning" in value for value in values)
    assert all(len(choice.name) <= 100 for choice in results)

    everything = await autocomplete.help_command_autocomplete(interaction, "")
    assert len(everything) == 25

    assert await autocomplete.help_command_autocomplete(interaction, "zzzzzz") == []

    aliases = await autocomplete.help_command_autocomplete(interaction, "set pitch")
    assert "set pitch" not in [choice.value for choice in aliases]


async def test_voice_autocomplete_uses_default_mode(bot):
    interaction = SimpleNamespace(
        client=bot, user=SimpleNamespace(id=555), guild_id=None, channel=None
    )
    choices = await autocomplete.voice_autocomplete(interaction, "en-US-Aria")
    assert [c.value for c in choices] == ["en-US-AriaNeural"]

    lang_choices = await autocomplete.translation_lang_autocomplete(interaction, "port")
    assert [c.value for c in lang_choices] == ["pt"]
    assert lang_choices[0].name == "pt — Portuguese"

    server_choices = await autocomplete.server_voice_autocomplete(interaction, "en-US-Aria")
    assert [c.value for c in server_choices] == ["en-US-AriaNeural"]
