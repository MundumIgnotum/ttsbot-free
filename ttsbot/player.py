"""Per guild voice queue, RAM prefetch and playback worker.

Cada guild tem dois estágios ligados por um pequeno buffer na RAM:

1. ``_prefetcher`` tira mensagens da fila e já faz tradução + síntese (Edge/gTTS/
   espeak), guardando o áudio em memória (até ``PREFETCH_MAX_AUDIO_BYTES``) ou,
   se for maior, o caminho do arquivo de cache.
2. ``_worker`` toca os áudios prontos em ordem. Enquanto a mensagem atual está no
   ar, as próximas (até ``PREFETCH_AHEAD``) já ficam prontas no buffer ``_ready``,
   então quando uma termina a seguinte começa sem esperar de novo pela síntese.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord

from .tts.engines import SynthRequest
from .tts.translate import translate_text

if TYPE_CHECKING:  # pragma: no cover
    from .bot_core import TTSBot

log = logging.getLogger(__name__)

ANNOUNCE_WINDOW_SECONDS = 60.0
# Quantas mensagens seguintes ficam já sintetizadas na RAM à espera de tocar
# (além da que está a tocar). 2 cobre rajadas curtas sem gastar muita memória.
PREFETCH_AHEAD = 2
# Áudio maior que isto não é copiado para a RAM: toca direto do cache em disco.
PREFETCH_MAX_AUDIO_BYTES = 4 * 1024 * 1024


def _playback_error_detail(exc: BaseException) -> str:
    """Detalhe legivel do erro de reproducao (OpusNotLoaded vem sem mensagem)."""
    detail = str(exc).strip() or type(exc).__name__
    if type(exc).__name__ == "OpusNotLoaded":
        detail += (
            " (libopus not loaded; install the opus package or set OPUS_PATH; "
            "see the earlier 'Could not load libopus' log line)"
        )
    return detail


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


@dataclass
class _PreparedAudio:
    """Áudio pronto para tocar (guardado na RAM ou no cache em disco)."""

    request: TTSRequest
    path: Path
    audio: bytes | None
    generation: int
    queue_ms: float
    translate_ms: float
    synth_ms: float
    cache_hit: bool


class GuildPlayer:
    """Owns the TTS queue of one guild and plays generated audio sequentially."""

    def __init__(self, bot: "TTSBot", guild: discord.Guild, vc: discord.VoiceClient):
        self.bot = bot
        self.guild = guild
        self.vc = vc
        self.queue: asyncio.Queue[TTSRequest | None] = asyncio.Queue()
        self._ready: asyncio.Queue[_PreparedAudio | None] = asyncio.Queue(
            maxsize=PREFETCH_AHEAD
        )
        # Sinaliza que há vaga em ``_ready`` para o prefetcher preparar mais uma.
        self._space = asyncio.Event()
        self._space.set()
        self.current: TTSRequest | None = None
        self.last_announced: int | None = None
        self.announce_time: float = 0.0
        self._generation = 0
        self._closed = False
        # Mensagens à espera de tocar (na fila + em preparação + prontas na RAM).
        self._waiting = 0
        self._inflight: asyncio.Task[_PreparedAudio | None] | None = None
        self._task: asyncio.Task[None] = asyncio.create_task(self._worker())
        self._prefetcher: asyncio.Task[None] = asyncio.create_task(self._prefetch_loop())

    # ------------------------------------------------------------- queue API
    @property
    def closed(self) -> bool:
        return self._closed

    def pending(self) -> int:
        return self._waiting

    def is_full(self, limit: int) -> bool:
        """``limit`` is the max amount of *waiting* messages, 0 = unlimited."""
        return limit > 0 and self._waiting >= limit

    def enqueue(self, request: TTSRequest) -> bool:
        if self._closed:
            return False
        if not request.enqueued_at:
            request.enqueued_at = time.monotonic()
        self._waiting += 1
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

    @staticmethod
    def _drain(queue: asyncio.Queue[Any]) -> None:
        while True:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    def clear(self) -> None:
        self._generation += 1
        self._waiting = 0
        self._drain(self.queue)
        self._drain(self._ready)
        inflight = self._inflight
        if inflight is not None and not inflight.done():
            inflight.cancel()
        self._space.set()
        with contextlib.suppress(Exception):
            if self.vc.is_playing() or self.vc.is_paused():
                self.vc.stop()

    # ------------------------------------------------------------- prefetcher
    async def _prefetch_loop(self) -> None:
        """Prepare messages ahead (translate + synth + RAM) while audio plays."""
        while True:
            # Só prepara a próxima quando o buffer de áudios prontos tem vaga; o
            # worker libera a vaga ao começar a tocar (e clear()/close() acordam).
            await self._space.wait()
            if self._closed:
                break
            request = await self.queue.get()
            if request is None or self._closed:
                break
            generation = self._generation
            task = asyncio.create_task(self._prepare(request, generation))
            self._inflight = task
            try:
                prepared = await task
            except asyncio.CancelledError:
                if self._closed:
                    raise
                # clear() cancelou a preparação desta mensagem; segue para a próxima.
                continue
            except Exception:
                log.exception(
                    "Unexpected error while preparing TTS in guild %s", self.guild.id
                )
                prepared = None
            finally:
                if self._inflight is task:
                    self._inflight = None

            if prepared is None:
                if generation == self._generation:
                    self._waiting = max(0, self._waiting - 1)
                continue
            if self._closed or generation != self._generation:
                continue
            self._ready.put_nowait(prepared)
            if self._ready.full():
                self._space.clear()

    async def _prepare(
        self, request: TTSRequest, generation: int
    ) -> _PreparedAudio | None:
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
            except asyncio.CancelledError:
                raise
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
        # Com servidores extras configurados (BOT_SERVERS), o pool escolhe o de
        # menor ping / faz failover e ainda cai para a sintese local se preciso.
        synthesize = getattr(self.bot.synth, "synthesize")
        servers = getattr(self.bot, "servers", None)
        if servers is not None:
            pool_synthesize = getattr(servers, "synthesize", None)
            if callable(pool_synthesize):
                synthesize = pool_synthesize
        synth_started = time.perf_counter()
        try:
            path = await synthesize(synth_request)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning(
                "TTS synthesis failed in guild %s (mode=%s voice=%s): %s",
                self.guild.id,
                request.mode,
                request.voice,
                exc,
            )
            return None
        synth_ms = (time.perf_counter() - synth_started) * 1000.0

        if generation != self._generation or self._closed:
            return None

        # Guarda o áudio na RAM (buffer de prefetch); arquivos muito grandes ficam
        # só no cache em disco para não estourar a memória do servidor.
        audio: bytes | None = None
        try:
            size = path.stat().st_size
            if 0 < size <= PREFETCH_MAX_AUDIO_BYTES:
                audio = await asyncio.to_thread(path.read_bytes)
        except asyncio.CancelledError:
            raise
        except Exception:
            audio = None

        return _PreparedAudio(
            request=request,
            path=path,
            audio=audio,
            generation=generation,
            queue_ms=queue_wait_ms,
            translate_ms=translate_ms,
            synth_ms=synth_ms,
            cache_hit=cache_hit,
        )

    # ---------------------------------------------------------------- worker
    async def _worker(self) -> None:
        while True:
            prepared = await self._ready.get()
            if prepared is None:
                break
            if self._closed:
                break
            if prepared.generation != self._generation:
                self._space.set()
                continue
            self._waiting = max(0, self._waiting - 1)
            self._space.set()
            try:
                await self._play(prepared)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Unexpected error while playing TTS in guild %s", self.guild.id)

    async def _play(self, prepared: _PreparedAudio) -> None:
        request = prepared.request
        generation = prepared.generation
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
                log.warning(
                    "Voice playback error in guild %s: %s",
                    self.guild.id,
                    _playback_error_detail(error),
                )
            loop.call_soon_threadsafe(done.set)

        play_started = time.perf_counter()
        try:
            if prepared.audio is not None:
                source = discord.FFmpegPCMAudio(
                    io.BytesIO(prepared.audio),
                    pipe=True,
                    executable=self.bot.config.ffmpeg_path,
                    options=" ".join(options) if options else None,
                )
            else:
                source = discord.FFmpegPCMAudio(
                    str(prepared.path),
                    executable=self.bot.config.ffmpeg_path,
                    options=" ".join(options) if options else None,
                )
        except Exception as exc:
            log.warning(
                "Could not create audio source in guild %s: %s",
                self.guild.id,
                _playback_error_detail(exc),
            )
            return

        self.current = request
        try:
            self.vc.play(source, after=after)
        except Exception as exc:
            log.warning(
                "Could not start playback in guild %s: %s",
                self.guild.id,
                _playback_error_detail(exc),
            )
            with contextlib.suppress(Exception):
                source.cleanup()
            self.current = None
            return
        play_ms = (time.perf_counter() - play_started) * 1000.0
        # Tempo de trabalho (tradução + síntese + abrir o FFmpeg) desta mensagem; a
        # síntese das próximas já acontece em paralelo enquanto esta toca.
        total_ms = prepared.translate_ms + prepared.synth_ms + play_ms
        # Diagnóstico de atraso: queue = espera até começar a preparar; translate/synth =
        # rede/CPU de síntese (cache = arquivo reaproveitado, sem rede); play = criar/abrir
        # o FFmpeg; total = translate + synth + play.
        log.info(
            "TTS timings in guild %s: queue=%.0fms translate=%.0fms synth=%.0fms (%s) "
            "play=%.0fms total=%.0fms",
            self.guild.id,
            prepared.queue_ms,
            prepared.translate_ms,
            prepared.synth_ms,
            "cache" if prepared.cache_hit else "generated",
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
        self._waiting = 0
        self._drain(self.queue)
        self._drain(self._ready)
        inflight = self._inflight
        if inflight is not None and not inflight.done():
            inflight.cancel()
        self._space.set()
        with contextlib.suppress(Exception):
            self.queue.put_nowait(None)
        with contextlib.suppress(Exception):
            self._ready.put_nowait(None)
        with contextlib.suppress(Exception):
            self.vc.stop()

        for task in (self._task, self._prefetcher):
            if task is None or task.done():
                continue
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
