"""Lightweight stand-ins for discord.py objects used by the unit tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable

import discord


class FakePerms:
    def __init__(self, **overrides: Any):
        defaults = dict(
            send_messages=True,
            embed_links=True,
            attach_files=True,
            add_reactions=True,
            administrator=True,
            manage_nicknames=True,
            manage_guild=True,
            view_channel=True,
            read_messages=True,
            connect=True,
            speak=True,
            use_application_commands=True,
            read_message_history=True,
        )
        defaults.update(overrides)
        self.__dict__.update(defaults)


class FakeMember(discord.Member):
    """A real ``discord.Member`` subclass with user-friendly constructor arguments."""

    def __init__(
        self,
        *,
        id: int,
        name: str,
        bot: bool = False,
        roles: Iterable[Any] = (),
        voice: Any = None,
        nick: str | None = None,
        global_name: str | None = None,
        guild_permissions: FakePerms | None = None,
        timed_out: bool = False,
        guild: Any = None,
    ):
        self._fake_id = id
        self._fake_name = name
        self._fake_bot = bot
        self._fake_roles = list(roles)
        self._fake_voice = voice
        self._fake_nick = nick
        self._fake_global_name = global_name
        self._fake_guild_permissions = guild_permissions or FakePerms()
        self._fake_timed_out = timed_out
        self._fake_guild = guild

    # discord.Member/discord.User properties we need to override
    @property
    def id(self) -> int:  # type: ignore[override]
        return self._fake_id

    @property
    def name(self) -> str:  # type: ignore[override]
        return self._fake_name

    @property
    def bot(self) -> bool:  # type: ignore[override]
        return self._fake_bot

    @property
    def roles(self) -> list[Any]:  # type: ignore[override]
        return self._fake_roles

    @property
    def voice(self) -> Any:
        return self._fake_voice

    @property
    def nick(self) -> str | None:  # type: ignore[override]
        return self._fake_nick

    @property
    def global_name(self) -> str | None:  # type: ignore[override]
        return self._fake_global_name

    @property
    def guild_permissions(self) -> FakePerms:  # type: ignore[override]
        return self._fake_guild_permissions

    @property
    def guild(self) -> Any:
        return self._fake_guild

    @property
    def display_name(self) -> str:
        return self._fake_nick or self._fake_global_name or self._fake_name

    @property
    def display_avatar(self) -> Any:
        return SimpleNamespace(url=f"https://cdn.example.invalid/avatars/{self._fake_id}.png")

    @property
    def mention(self) -> str:
        return f"<@{self._fake_id}>"

    @property
    def color(self) -> discord.Colour:
        return discord.Colour(0x3498DB)

    @property
    def top_role(self) -> None:
        return None

    @property
    def timed_out_until(self) -> None:
        return None

    def is_timed_out(self) -> bool:
        return self._fake_timed_out


class FakeTextChannel:
    def __init__(self, channel_id: int, guild: FakeGuild | None = None, *, name: str = "general", position: int = 0, perms: FakePerms | None = None):
        self.id = channel_id
        self.guild = guild
        self.name = name
        self.position = position
        self.type = discord.ChannelType.text
        self.parent = None
        self._perms = perms or FakePerms()
        self.sent: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def permissions_for(self, member: Any) -> FakePerms:
        return self._perms

    async def send(self, *args: Any, **kwargs: Any) -> Any:
        self.sent.append((args, kwargs))
        return SimpleNamespace(id=1, edit=None)

    def __repr__(self) -> str:
        return f"FakeTextChannel(id={self.id}, name={self.name!r})"


class FakeVoiceChannel:
    def __init__(self, channel_id: int, guild: FakeGuild | None = None, *, name: str = "voice", perms: FakePerms | None = None):
        self.id = channel_id
        self.guild = guild
        self.name = name
        self.position = 0
        self.type = discord.ChannelType.voice
        self._perms = perms or FakePerms()

    def permissions_for(self, member: Any) -> FakePerms:
        return self._perms

    def __repr__(self) -> str:
        return f"FakeVoiceChannel(id={self.id}, name={self.name!r})"


class FakeStageChannel(discord.StageChannel):
    """Real ``discord.StageChannel`` subclass so ``isinstance`` checks pass."""

    def __init__(self, channel_id: int, guild: FakeGuild | None = None, *, name: str = "stage", perms: FakePerms | None = None):
        self._fake_id = channel_id
        self._fake_guild = guild
        self._fake_name = name
        self._fake_perms = perms or FakePerms()

    @property
    def id(self) -> int:  # type: ignore[override]
        return self._fake_id

    @property
    def guild(self) -> Any:  # type: ignore[override]
        return self._fake_guild

    @property
    def name(self) -> str:  # type: ignore[override]
        return self._fake_name

    @property
    def type(self) -> discord.ChannelType:  # type: ignore[override]
        return discord.ChannelType.stage_voice

    def permissions_for(self, member: Any) -> FakePerms:
        return self._fake_perms


class FakeGuild:
    def __init__(self, guild_id: int = 100, *, me_perms: FakePerms | None = None, me_timed_out: bool = False):
        self.id = guild_id
        self.owner_id = 1
        self.roles: list[Any] = []
        self._roles: dict[int, Any] = {}
        self.text_channels: list[Any] = []
        self.voice_channels: list[Any] = []
        self.members: list[Any] = []
        self.emojis: list[Any] = []
        self.voice_client: Any = None
        self.me = FakeMember(
            id=999,
            name="TTS Bot",
            bot=True,
            guild_permissions=me_perms or FakePerms(),
            timed_out=me_timed_out,
            guild=self,
        )

    def get_member(self, user_id: int) -> Any:
        for member in self.members:
            if member.id == user_id:
                return member
        return None

    def get_role(self, role_id: int) -> Any:
        return self._roles.get(role_id)

    def get_channel(self, channel_id: int) -> Any:
        for channel in [*self.text_channels, *self.voice_channels]:
            if channel.id == channel_id:
                return channel
        return None

    def get_channel_or_thread(self, channel_id: int) -> Any:
        return self.get_channel(channel_id)


class FakeMessage:
    """Message stand-in that has every attribute ``commands.Context`` touches."""

    def __init__(
        self,
        content: str,
        author: Any,
        guild: Any,
        channel: Any,
        *,
        message_id: int = 333,
        attachments: Iterable[Any] = (),
        mentions: Iterable[Any] = (),
        reference: Any = None,
        snapshots: Iterable[Any] = (),
        suppress_notifications: bool = False,
    ):
        self.content = content
        self.author = author
        self.guild = guild
        self.channel = channel
        self.id = message_id
        self.attachments = list(attachments)
        self.mentions = list(mentions)
        self.role_mentions: list[Any] = []
        self.channel_mentions: list[Any] = []
        self.reference = reference
        self.message_snapshots = list(snapshots)
        self._state = None
        self.created_at = None
        self.edited_at = None
        self.type = discord.MessageType.default
        self.embeds: list[Any] = []
        self.interaction = None
        self.flags = SimpleNamespace(suppress_notifications=suppress_notifications, value=0)
        self.stickers: list[Any] = []
        self.components: list[Any] = []
        self.reactions: list[Any] = []
        self.webhook_id = None
        self.application = None
        self.activity = None
        self.tts = False
        self.mention_everyone = False
        self.pinned = False
        self.nonce = None
        self.role_subscription_data = None
        self.poll = None
        self.thread = None
