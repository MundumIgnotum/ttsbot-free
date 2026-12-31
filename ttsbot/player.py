"""Per guild voice queue and playback worker."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import discord

from .tts.engines import SynthRequest
from .tts.translate import translate_text

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

log = logging.getLogger(__name__)

ANNOUNCE_WINDOW_SECONDS = 60.0


@dataclass
class TTSRequest:
    message_id: int
    text: str
    mode: str
    voice: str
    rate: float = 1.0
    pitch: int = 0
    volume: int = 0
    max_length: int = 30  # seconds, 0 = unlimited
    translation_lang: str | None = None
    author_id: int = 0
    # Momento (time.monotonic) em que a mensagem entrou na fila; 0 = desconhecido.
    enqueued_at: float = 0.0


class GuildPlayer:
    """Owns the TTS queue of one guild and plays generated audio sequentially."""

    def __init__(self, bot: "TTSBot", guild: discord.Guild, vc: discord.VoiceClient):
        self.bot = bot
        self.guild = guild
        self.vc = vc
        self.queue: asyncio.Queue[TTSRequest | None] = asyncio.Queue()
        self.current: TTSRequest | None = None
        self.last_announced: int | None = None
        self.announce_time: float = 0.0
        self._generation = 0
        self._closed = False
        self._task: asyncio.Task[None] = asyncio.create_task(self._worker())

    # ------------------------------------------------------------- queue API
    @property
    def closed(self) -> bool:
        return self._closed

    def pending(self) -> int:
        return self.queue.qsize()

    def is_full(self, limit: int) -> bool:
        """``limit`` is the max amount of *waiting* messages, 0 = unlimited."""
        return limit > 0 and self.queue.qsize() >= limit

    def enqueue(self, request: TTSRequest) -> bool:
        if self._closed:
            return False
        if not request.enqueued_at:
            request.enqueued_at = time.monotonic()
        self.queue.put_nowait(request)
        return True

    def should_announce(self, author_id: int) -> bool:
        now = time.monotonic()
        if (
            self.last_announced == author_id
            and (now - self.announce_time) < ANNOUNCE_WINDOW_SECONDS
        ):
            return False
        self.announce_time = now
        self.last_announced = author_id
        return True

    def clear(self) -> None:
        self._generation += 1
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        with contextlib.suppress(Exception):
            if self.vc.is_playing() or self.vc.is_paused():
                self.vc.stop()

    # ---------------------------------------------------------------- worker
    async def _worker(self) -> None:
        while True:
            request = await self.queue.get()
            if request is None:
                break
            if self._closed:
                break
            try:
                await self._play(request)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Unexpected error while playing TTS in guild %s", self.guild.id)

    async def _play(self, request: TTSRequest) -> None:
        generation = self._generation
        started = time.perf_counter()
        queue_wait_ms = (
            max(0.0, started - request.enqueued_at) * 1000.0 if request.enqueued_at else 0.0
        )
        text = request.text
        translate_ms = 0.0

        if request.translation_lang:
            translate_started = time.perf_counter()
            try:
                translated = await translate_text(
                    self.bot.session, text, request.translation_lang
                )
                if translated:
                    text = translated
            except Exception as exc:
                log.warning("Translation failed in guild %s: %s", self.guild.id, exc)
            translate_ms = (time.perf_counter() - translate_started) * 1000.0

        synth_request = SynthRequest(
            text=text,
            mode=request.mode,
            voice=request.voice,
            rate=request.rate,
            pitch=request.pitch,
            volume=request.volume,
        )
        is_cached = getattr(self.bot.synth, "is_cached", None)
        try:
            cache_hit = bool(is_cached(synth_request)) if callable(is_cached) else False
        except Exception:
            cache_hit = False
        synth_started = time.perf_counter()
        try:
            path = await self.bot.synth.synthesize(synth_request)
        except Exception as exc:
            log.warning(
                "TTS synthesis failed in guild %s (mode=%s voice=%s): %s",
                self.guild.id,
                request.mode,
                request.voice,
                exc,
            )
            return
        synth_ms = (time.perf_counter() - synth_started) * 1000.0

        if generation != self._generation or self._closed:
            return
        if not self.vc.is_connected():
            return

        options: list[str] = []
        if request.max_length > 0:
            options += ["-t", str(int(request.max_length))]

        loop = asyncio.get_running_loop()
        done = asyncio.Event()

        def after(error: Exception | None) -> None:
            if error is not None:
                log.warning("Voice playback error in guild %s: %s", self.guild.id, error)
            loop.call_soon_threadsafe(done.set)

        play_started = time.perf_counter()
        try:
            source = discord.FFmpegPCMAudio(
                str(path),
                executable=self.bot.config.ffmpeg_path,
                options=" ".join(options) if options else None,
            )
        except Exception as exc:
            log.warning("Could not create audio source in guild %s: %s", self.guild.id, exc)
            return

        self.current = request
        try:
            self.vc.play(source, after=after)
        except Exception as exc:
            log.warning("Could not start playback in guild %s: %s", self.guild.id, exc)
            with contextlib.suppress(Exception):
                source.cleanup()
            self.current = None
            return
        play_ms = (time.perf_counter() - play_started) * 1000.0
        total_ms = (time.perf_counter() - started) * 1000.0
        # Diagnóstico de atraso: queue = espera na fila; translate/synth = rede/CPU de
        # síntese (cache = arquivo reaproveitado, sem rede); play = criar/abrir o FFmpeg.
        log.info(
            "TTS timings in guild %s: queue=%.0fms translate=%.0fms synth=%.0fms (%s) "
            "play=%.0fms total=%.0fms",
            self.guild.id,
            queue_wait_ms,
            translate_ms,
            synth_ms,
            "cache" if cache_hit else "generated",
            play_ms,
            total_ms,
        )

        try:
            await done.wait()
        finally:
            self.current = None

    # --------------------------------------------------------------- shutdown
    async def close(self, *, disconnect: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        self._generation += 1
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        with contextlib.suppress(Exception):
            self.queue.put_nowait(None)
        with contextlib.suppress(Exception):
            self.vc.stop()

        task = self._task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except asyncio.TimeoutError:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        if disconnect:
            with contextlib.suppress(Exception):
                if self.vc.is_connected():
                    await self.vc.disconnect(force=True)


class PlayerManager:
    """Keeps one :class:`GuildPlayer` per guild."""

    def __init__(self, bot: "TTSBot"):
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}

    def get(self, guild_id: int) -> GuildPlayer | None:
        return self.players.get(guild_id)

    def active_channel_id(self, guild_id: int) -> int | None:
        player = self.players.get(guild_id)
        if player is None or not player.vc.is_connected() or player.vc.channel is None:
            return None
        return player.vc.channel.id

    async def connect(
        self, guild: discord.Guild, channel: discord.VocalGuildChannel
    ) -> tuple[GuildPlayer, bool]:
        """Connect (or move) to ``channel``. Returns ``(player, created)``."""
        existing = self.players.get(guild.id)
        if existing is not None and existing.vc.is_connected():
            if existing.vc.channel is not None and existing.vc.channel.id != channel.id:
                await existing.vc.move_to(channel)
            return existing, False

        if existing is not None:
            await existing.close(disconnect=False)
            self.players.pop(guild.id, None)

        vc = guild.voice_client
        if vc is not None and vc.is_connected():
            if vc.channel is None or vc.channel.id != channel.id:
                await vc.move_to(channel)
        else:
            vc = await channel.connect(self_deaf=True, timeout=15.0, reconnect=True)

        player = GuildPlayer(self.bot, guild, vc)
        self.players[guild.id] = player
        return player, True

    async def ensure_player(self, guild: discord.Guild, vc: discord.VoiceClient) -> GuildPlayer:
        """Return the player owning ``vc``, creating one for externally joined clients."""
        existing = self.players.get(guild.id)
        if existing is not None:
            if existing.vc is vc and not existing.closed and existing.vc.is_connected():
                return existing
            self.players.pop(guild.id, None)
            with contextlib.suppress(Exception):
                await existing.close(disconnect=False)

        player = GuildPlayer(self.bot, guild, vc)
        self.players[guild.id] = player
        return player

    async def leave(self, guild_id: int, requested_channel_id: int | None = None) -> str:
        """Returns ``"left"``, ``"mismatch"`` or ``"missing"``."""
        player = self.players.get(guild_id)
        if player is None or not player.vc.is_connected() or player.closed:
            if player is not None:
                self.players.pop(guild_id, None)
                await player.close(disconnect=False)

            # The bot may have been connected to voice outside of PlayerManager.
            guild = self.bot.get_guild(guild_id)
            vc = guild.voice_client if guild is not None else None
            if vc is None or not vc.is_connected():
                return "missing"
            bot_channel_id = vc.channel.id if vc.channel is not None else None
            if requested_channel_id is None or requested_channel_id != bot_channel_id:
                return "mismatch"
            with contextlib.suppress(Exception):
                await vc.disconnect(force=True)
            return "left"

        bot_channel_id = player.vc.channel.id if player.vc.channel is not None else None
        if requested_channel_id is None or requested_channel_id != bot_channel_id:
            return "mismatch"

        self.players.pop(guild_id, None)
        await player.close(disconnect=True)
        return "left"

    async def handle_external_disconnect(self, guild_id: int) -> None:
        player = self.players.pop(guild_id, None)
        if player is not None:
            await player.close(disconnect=False)

    async def close_all(self) -> None:
        players = list(self.players.values())
        self.players.clear()
        for player in players:
            with contextlib.suppress(Exception):
                await player.close(disconnect=True)
