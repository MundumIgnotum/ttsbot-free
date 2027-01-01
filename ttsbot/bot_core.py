"""Core bot class: checks, command syncing and error handling."""

from __future__ import annotations

import logging
import time
import traceback
from pathlib import Path
from typing import Any

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from . import ui
from .catalog import Catalog
from .config import Config
from .constants import BAN_MESSAGE, RED
from .database import Database
from .opus_support import ensure_opus_loaded
from .player import PlayerManager
from .prefs_sync import PreferencesSync
from .server_pool import ServerPool
from .settings_sync import SettingsSync
from .tts.engines import Synthesizer

log = logging.getLogger(__name__)

EXTENSIONS: tuple[str, ...] = (
    "ttsbot.cogs.main",
    "ttsbot.cogs.other",
    "ttsbot.cogs.settings",
    "ttsbot.cogs.premium",
    "ttsbot.cogs.owner",
    "ttsbot.cogs.servers",
)

UNKNOWN_ERROR_MESSAGE = (
    "An unknown error occurred, please report this on the support server!"
)
COMMAND_ERROR_LOG_NAME = "command_errors.log"


def _error_detail(error: BaseException) -> str:
    detail = f"{type(error).__name__}: {error}"
    return " ".join(detail.splitlines())[:500]


def _append_command_error_log(
    config: Config, qualified: str, original: BaseException, error: BaseException
) -> Path:
    """Salva o traceback completo em data/command_errors.log (paineis as vezes omitem)."""
    path = config.data_dir / COMMAND_ERROR_LOG_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    lines = traceback.format_exception(type(error), error, error.__traceback__)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"===== {stamp} UTC command={qualified} =====\n")
        handle.write(
            f"Unhandled error in command {qualified}: {_error_detail(error)}\n"
        )
        handle.write("".join(lines))
        if not lines or not lines[-1].endswith("\n"):
            handle.write("\n")
        if original is not error:
            handle.write(f"Wrapper: {type(original).__name__}: {original}\n")
        handle.write("\n")
    return path


def _pretty_permission(permission: str) -> str:
    return permission.replace("_", " ").replace("guild", "server").title()


def _format_permissions(permissions: list[str] | tuple[str, ...]) -> str:
    return ", ".join(_pretty_permission(permission) for permission in permissions)


class TTSBot(commands.Bot):
    def __init__(self, config: Config, **kwargs: Any):
        intents = discord.Intents.default()
        intents.message_content = True

        super().__init__(
            command_prefix=self._get_prefix,
            intents=intents,
            help_command=None,
            case_insensitive=True,
            owner_ids=set(config.owner_ids) if config.owner_ids else None,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=True, replied_user=False
            ),
            activity=discord.Activity(type=discord.ActivityType.listening, name="/help"),
            **kwargs,
        )
        self.config = config
        self.db = Database(config.db_path)
        self.catalog = Catalog(
            config.data_dir,
            refresh_hours=config.edge_refresh_hours,
            espeak_path=config.espeak_path,
        )
        self.synth = Synthesizer(config, self.catalog)
        self.servers = ServerPool(self)
        self.players = PlayerManager(self)
        self.session: aiohttp.ClientSession | None = None
        self.start_time = time.time()
        self.gtts_disabled = False
        self.prefs_sync = PreferencesSync(self)
        self.settings_sync = SettingsSync(self)

        self.add_check(self._global_check)
        self.tree.interaction_check = self._tree_check
        self.tree.on_error = self._on_tree_error

    # ------------------------------------------------------------------ prefix
    async def _get_prefix(self, _bot: "TTSBot", message: discord.Message) -> str:
        # Callback de command_prefix: o discord.py chama com (bot, message). Como
        # este metodo ja e um metodo ligado, o primeiro parametro e o proprio bot.
        prefix = self.config.prefix or "-"
        if message.guild is None:
            return prefix
        try:
            settings = await self.db.get_guild(message.guild.id)
        except Exception:
            log.exception("Failed to fetch prefix for guild %s", message.guild.id)
            return prefix
        return settings.prefix or prefix

    # ------------------------------------------------------------- ban helpers
    def _ban_embed(self, user: Any) -> discord.Embed:
        embed = discord.Embed(description=BAN_MESSAGE, colour=discord.Colour(RED))
        try:
            embed.set_author(name=user.name, icon_url=user.display_avatar.url)
        except Exception:
            embed.set_author(name=getattr(user, "name", str(user)))
        if self.user is not None:
            try:
                embed.set_thumbnail(url=self.user.display_avatar.url)
            except Exception:
                pass
        embed.set_footer(
            text="Do not join the support server to appeal this. You are not wanted."
        )
        return embed

    async def _notify_banned(self, ctx: commands.Context[Any]) -> None:
        try:
            await ctx.send(embed=self._ban_embed(ctx.author))
        except Exception:
            log.exception("Could not notify banned user %s", ctx.author.id)

    # ------------------------------------------------------------------ checks
    @staticmethod
    def _is_required_role_command(command: Any) -> bool:
        if command is None:
            return False
        qualified = getattr(command, "qualified_name", None)
        if not qualified:
            return False
        return str(qualified).split()[-1] == "required_role"

    async def _global_check(self, ctx: commands.Context[Any]) -> bool:
        author = ctx.author
        if getattr(author, "bot", False):
            return False

        try:
            user = await self.db.get_user(author.id)
        except Exception:
            log.exception("Global check could not fetch user %s", author.id)
            return True

        if user.bot_banned:
            await self._notify_banned(ctx)
            return False

        if ctx.guild is not None and not self._is_required_role_command(ctx.command):
            try:
                settings = await self.db.get_guild(ctx.guild.id)
            except Exception:
                log.exception("Global check could not fetch guild %s", ctx.guild.id)
                return True
            if settings.required_role is not None:
                role_ids = {role.id for role in getattr(author, "roles", ())}
                if settings.required_role not in role_ids:
                    await ui.send_error(
                        ctx,
                        "You do not have the required role to use this bot, ask a server "
                        f"administrator for <@&{settings.required_role}>.",
                    )
                    return False
        return True

    async def _tree_check(self, interaction: discord.Interaction) -> bool:
        if interaction.type is discord.InteractionType.autocomplete:
            return True

        user = interaction.user
        if getattr(user, "bot", False):
            return False

        async def respond_ephemeral(embed: discord.Embed) -> None:
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(embed=embed, ephemeral=True)
                else:
                    await interaction.response.send_message(embed=embed, ephemeral=True)
            except Exception:
                log.exception("Could not send interaction check error")

        try:
            info = await self.db.get_user(user.id)
        except Exception:
            log.exception("Tree check could not fetch user %s", user.id)
            return True

        if info.bot_banned:
            await respond_ephemeral(self._ban_embed(user))
            return False

        if interaction.guild_id is not None and not self._is_required_role_command(
            interaction.command
        ):
            try:
                settings = await self.db.get_guild(interaction.guild_id)
            except Exception:
                log.exception("Tree check could not fetch guild %s", interaction.guild_id)
                return True
            if settings.required_role is not None:
                role_ids = {role.id for role in getattr(user, "roles", ()) or ()}
                if settings.required_role not in role_ids:
                    message = (
                        "You do not have the required role to use this bot, ask a server "
                        f"administrator for <@&{settings.required_role}>."
                    )
                    await respond_ephemeral(ui.build_error_embed(self, user, message))
                    return False
        return True

    # ---------------------------------------------------------------- lifecycle
    async def setup_hook(self) -> None:
        ensure_opus_loaded()
        self.config.ensure_dirs()
        self.synth.cleanup_tmp()
        await self.db.connect()
        await self.catalog.load()
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()

        for extension in EXTENSIONS:
            await self.load_extension(extension)
            log.info("Loaded extension %s", extension)

        await self.servers.start()
        await self.settings_sync.start()
        await self.sync_commands()
        await self.prefs_sync.start()

    async def sync_commands(
        self, *, global_sync: bool | None = None
    ) -> list[app_commands.AppCommand]:
        synced: list[app_commands.AppCommand] = []
        dev_guild_id = self.config.dev_guild_id

        if dev_guild_id:
            dev_guild = discord.Object(id=dev_guild_id)
            self.tree.copy_global_to(guild=dev_guild)
            try:
                synced = await self.tree.sync(guild=dev_guild)
                log.info("Synced %d commands to dev guild %s", len(synced), dev_guild_id)
            except Exception:
                log.exception("Failed to sync commands to dev guild %s", dev_guild_id)
            if global_sync:
                try:
                    synced = await self.tree.sync()
                    log.info("Synced %d global commands", len(synced))
                except Exception:
                    log.exception("Failed to sync global commands")
        elif global_sync is None or global_sync:
            try:
                synced = await self.tree.sync()
                log.info("Synced %d global commands", len(synced))
            except Exception:
                log.exception("Failed to sync global commands")

        return synced

    async def on_ready(self) -> None:
        log.info(
            "Logged in as %s (ID: %s) | %d guilds",
            self.user,
            self.user.id if self.user else "?",
            len(self.guilds),
        )

    async def close(self) -> None:
        try:
            await self.servers.stop()
        except Exception:
            log.exception("Error stopping bot server pool")
        try:
            await self.prefs_sync.stop()
        except Exception:
            log.exception("Error stopping preference sync")
        try:
            await self.settings_sync.stop()
        except Exception:
            log.exception("Error stopping settings sync")
        try:
            await self.players.close_all()
        except Exception:
            log.exception("Error closing voice players")
        try:
            await self.catalog.close()
        except Exception:
            log.exception("Error closing catalog")
        if self.session is not None and not self.session.closed:
            try:
                await self.session.close()
            except Exception:
                log.exception("Error closing HTTP session")
        try:
            await self.db.close()
        except Exception:
            log.exception("Error closing database")
        await super().close()

    # ------------------------------------------------------------ error handler
    @staticmethod
    def _unwrap_error(error: BaseException) -> BaseException:
        seen: set[int] = set()
        while id(error) not in seen:
            seen.add(id(error))
            original = getattr(error, "original", None)
            if not isinstance(original, BaseException):
                break
            error = original
        return error

    async def on_command_error(
        self, ctx: commands.Context[Any], error: commands.CommandError
    ) -> None:
        original: BaseException = error
        error = self._unwrap_error(error)  # type: ignore[assignment]

        if isinstance(error, (commands.CommandNotFound, commands.DisabledCommand)):
            return
        if type(error) in (commands.CheckFailure, app_commands.CheckFailure):
            return

        qualified = ctx.command.qualified_name if ctx.command is not None else "unknown"

        try:
            if isinstance(
                error, (commands.NoPrivateMessage, app_commands.NoPrivateMessage)
            ):
                await ui.send_error(
                    ctx,
                    f"`/{qualified}` cannot be used in private messages, please run this "
                    "command in a server channel.",
                )
            elif isinstance(
                error, (commands.MissingPermissions, app_commands.MissingPermissions)
            ):
                missing = list(error.missing_permissions)
                if "administrator" in missing:
                    message = (
                        "You cannot run this command as you are not an owner/administrator "
                        "of the server."
                    )
                else:
                    message = (
                        "You cannot run this command as you are missing permissions, please "
                        "ask an owner/administrator of the server to give you: "
                        + _format_permissions(missing)
                    )
                await ui.send_error(ctx, message)
            elif isinstance(
                error,
                (commands.BotMissingPermissions, app_commands.BotMissingPermissions),
            ):
                message = (
                    "I am missing permissions, please ask an owner/administrator of the "
                    "server to give me: " + _format_permissions(list(error.missing_permissions))
                )
                await ui.send_error(ctx, message)
            elif isinstance(error, commands.NotOwner):
                await ui.send_error(
                    ctx, "This command is only available to the bot owner!"
                )
            elif isinstance(error, commands.MissingRequiredArgument):
                await ui.send_error(
                    ctx,
                    "You missed an argument to the command, please check out "
                    f"`/help {qualified}`",
                )
            elif isinstance(error, commands.BadBoolArgument):
                await ui.send_error(
                    ctx,
                    f"I cannot convert `{error.argument}` to True/False, please check out "
                    f"`/help {qualified}`",
                )
            elif isinstance(
                error,
                (
                    commands.BadArgument,
                    commands.UserInputError,
                    app_commands.TransformerError,
                ),
            ):
                await ui.send_error(
                    ctx,
                    "I cannot understand your message, please check out "
                    f"`/help {qualified}`",
                )
            elif isinstance(
                error, (commands.CommandOnCooldown, app_commands.CommandOnCooldown)
            ):
                await ui.send_error(
                    ctx,
                    f"`/{qualified}` is on cooldown, please try again in "
                    f"{error.retry_after:.1f} seconds!",
                )
            else:
                log.error(
                    "Unhandled error in command %s: %s",
                    qualified,
                    _error_detail(error),
                    exc_info=(type(original), original, original.__traceback__),
                )
                try:
                    path = _append_command_error_log(
                        self.config, qualified, original, error
                    )
                    log.info("Saved command error traceback to %s", path)
                except OSError as exc:
                    log.warning("Could not save command error traceback: %s", exc)
                await ui.send_error(ctx, UNKNOWN_ERROR_MESSAGE)
        except Exception:
            log.exception("Failed to send command error message")

    async def _on_tree_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        log.error(
            "Unhandled error in application command",
            exc_info=(type(error), error, error.__traceback__),
        )
        try:
            embed = ui.build_error_embed(self, interaction.user, UNKNOWN_ERROR_MESSAGE)
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except Exception:
            log.exception("Failed to send interaction error message")
