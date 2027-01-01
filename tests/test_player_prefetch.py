"""Testes do prefetch do player: próximas mensagens já sintetizadas na RAM.

Enquanto a mensagem atual toca, o prefetcher adianta tradução + síntese das
seguintes (até ``PREFETCH_AHEAD``) e guarda o áudio em memória; quando a atual
termina, a próxima começa sem esperar de novo pela síntese.
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

from ttsbot import player as player_module
from ttsbot.player import GuildPlayer, TTSRequest


class FakeConfig:
    ffmpeg_path = "ffmpeg"


class FakeGuild:
    id = 4321


class FakeSource:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.cleaned = False

    def cleanup(self) -> None:
        self.cleaned = True


class FakeSynth:
    """Sintetiza na hora; atrasos, erros, gates e áudios configuráveis por texto."""

    def __init__(self, tmp_path: Path):
        self.tmp_path = tmp_path
        self.requests: list[str] = []
        self.delays: dict[str, float] = {}
        self.fail: set[str] = set()
        self.gates: dict[str, asyncio.Event] = {}
        self.audio: dict[str, bytes] = {}

    def is_cached(self, request) -> bool:
        return False

    async def synthesize(self, request):
        text = request.text
        self.requests.append(text)
        delay = self.delays.get(text)
        if delay:
            await asyncio.sleep(delay)
        gate = self.gates.get(text)
        if gate is not None:
            await gate.wait()
        if text in self.fail:
            raise RuntimeError(f"falha ao sintetizar {text}")
        path = self.tmp_path / f"{text}.mp3"
        path.write_bytes(self.audio.get(text, f"AUDIO:{text}".encode("utf-8")))
        return path


class ControlledVoiceClient:
    """VC falso em que a reprodução só termina quando o teste chama ``finish()``."""

    def __init__(self) -> None:
        self.played: list[FakeSource] = []
        self.playing = False
        self._after = None

    def is_connected(self) -> bool:
        return True

    def is_playing(self) -> bool:
        return self.playing

    def is_paused(self) -> bool:
        return False

    def play(self, source, after=None) -> None:
        self.played.append(source)
        self.playing = True
        self._after = after

    def finish(self) -> None:
        """Simula o fim natural do áudio atual chamando o callback ``after``."""
        self.playing = False
        after, self._after = self._after, None
        if after is not None:
            after(None)

    def stop(self) -> None:
        self.playing = False
        after, self._after = self._after, None
        if after is not None:
            after(None)


class FakeBot:
    def __init__(self, synth: FakeSynth):
        self.synth = synth
        self.config = FakeConfig()
        self.session = None


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(
        player_module, "discord", SimpleNamespace(FFmpegPCMAudio=FakeSource)
    )
    synth = FakeSynth(tmp_path)
    vc = ControlledVoiceClient()
    player = GuildPlayer(FakeBot(synth), FakeGuild(), vc)
    return player, synth, vc


def _req(message_id: int, text: str) -> TTSRequest:
    return TTSRequest(
        message_id=message_id, text=text, mode="edge", voice="en-US-AriaNeural"
    )


def _source_bytes(source: FakeSource) -> bytes:
    payload = source.args[0]
    assert isinstance(payload, io.BytesIO), f"esperava BytesIO na RAM, veio {type(payload)}"
    return payload.getvalue()


async def _wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("timeout aguardando o player")
        await asyncio.sleep(0.01)


async def test_prefetches_next_messages_into_ram_while_current_plays(
    tmp_path, monkeypatch
):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    synth.delays = {"two": 0.02, "three": 0.02}
    try:
        for i, text in enumerate(("one", "two", "three"), start=1):
            assert player.enqueue(_req(i, text))

        await _wait_until(
            lambda: len(vc.played) == 1
            and len(synth.requests) == 3
            and player.pending() == 2
        )

        # A primeira ainda está tocando e as duas seguintes já foram sintetizadas.
        assert vc.playing is True
        assert player.current is not None and player.current.message_id == 1
        assert synth.requests == ["one", "two", "three"]
        assert player.pending() == 2

        first = vc.played[0]
        assert first.kwargs.get("pipe") is True
        assert _source_bytes(first) == b"AUDIO:one"

        vc.finish()
        await _wait_until(lambda: len(vc.played) == 2)
        assert player.current is not None and player.current.message_id == 2
        # Já estava pronta na RAM: nenhuma síntese nova ao começar a segunda.
        assert synth.requests == ["one", "two", "three"]
        assert vc.played[1].kwargs.get("pipe") is True
        assert _source_bytes(vc.played[1]) == b"AUDIO:two"

        vc.finish()
        await _wait_until(lambda: len(vc.played) == 3)
        assert player.current is not None and player.current.message_id == 3
        assert _source_bytes(vc.played[2]) == b"AUDIO:three"
        assert synth.requests == ["one", "two", "three"]

        vc.finish()
        await _wait_until(lambda: player.current is None and not vc.playing)
        assert player.pending() == 0
    finally:
        await player.close(disconnect=False)


async def test_prefetch_buffer_is_bounded_and_plays_in_order(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    try:
        texts = [f"m{i}" for i in range(1, 6)]
        for i, text in enumerate(texts, start=1):
            assert player.enqueue(_req(i, text))

        await _wait_until(
            lambda: len(vc.played) == 1
            and len(synth.requests) == 3
            and player._ready.full()
        )
        await asyncio.sleep(0.05)
        # Buffer cheio (1 tocando + 2 prontas): a 4ª só é sintetizada quando houver vaga.
        assert synth.requests == ["m1", "m2", "m3"]
        assert player._ready.qsize() == 2
        assert player.pending() == 4

        for index in range(1, 5):
            vc.finish()
            await _wait_until(lambda index=index: len(vc.played) == index + 1)
            assert _source_bytes(vc.played[index]) == f"AUDIO:m{index + 1}".encode()

        vc.finish()
        await _wait_until(lambda: player.current is None and not vc.playing)
        assert synth.requests == texts
        assert [_source_bytes(source) for source in vc.played] == [
            f"AUDIO:{text}".encode() for text in texts
        ]
        assert player.pending() == 0
    finally:
        await player.close(disconnect=False)


async def test_clear_drops_prefetched_and_inflight_messages(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    gate = asyncio.Event()
    synth.gates["slow"] = gate
    try:
        player.enqueue(_req(1, "first"))
        await _wait_until(lambda: len(vc.played) == 1)
        player.enqueue(_req(2, "slow"))
        player.enqueue(_req(3, "queued"))
        await _wait_until(lambda: "slow" in synth.requests)
        await asyncio.sleep(0.02)
        assert player.current is not None and player.current.message_id == 1

        player.clear()
        assert player.pending() == 0
        await asyncio.sleep(0.02)
        # stop() disparou o after da primeira; a "slow" (em preparação) foi cancelada.
        assert player.current is None
        assert len(vc.played) == 1

        assert player.enqueue(_req(4, "fresh"))
        await _wait_until(lambda: len(vc.played) == 2)
        assert player.current is not None and player.current.message_id == 4
        assert _source_bytes(vc.played[1]) == b"AUDIO:fresh"
        assert synth.requests == ["first", "slow", "fresh"]
        vc.finish()
        await _wait_until(lambda: player.current is None)
        assert player.pending() == 0
    finally:
        gate.set()
        await player.close(disconnect=False)


async def test_clear_wakes_prefetcher_waiting_for_buffer_space(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    try:
        for i, text in enumerate(("a", "b", "c"), start=1):
            player.enqueue(_req(i, text))
        await _wait_until(
            lambda: len(vc.played) == 1
            and len(synth.requests) == 3
            and player._ready.full()
        )
        await asyncio.sleep(0.02)
        # O prefetcher está parado à espera de vaga (buffer cheio).
        assert player._prefetcher is not None and not player._prefetcher.done()

        player.clear()
        assert player.pending() == 0
        await asyncio.sleep(0.02)
        assert player.current is None

        player.enqueue(_req(4, "fresh"))
        await _wait_until(lambda: len(vc.played) == 2)
        assert _source_bytes(vc.played[1]) == b"AUDIO:fresh"
        vc.finish()
        await _wait_until(lambda: player.current is None)
    finally:
        await player.close(disconnect=False)


async def test_oversized_audio_falls_back_to_cache_path(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    synth.audio = {"big": b"x" * 64, "small": b"ok"}
    monkeypatch.setattr(player_module, "PREFETCH_MAX_AUDIO_BYTES", 8)
    try:
        player.enqueue(_req(1, "big"))
        player.enqueue(_req(2, "small"))
        await _wait_until(
            lambda: len(vc.played) == 1
            and len(synth.requests) == 2
            and player._ready.qsize() == 1
        )
        big_source = vc.played[0]
        assert not isinstance(big_source.args[0], io.BytesIO)
        assert big_source.args[0] == str(tmp_path / "big.mp3")
        assert "pipe" not in big_source.kwargs

        vc.finish()
        await _wait_until(lambda: len(vc.played) == 2)
        small_source = vc.played[1]
        assert isinstance(small_source.args[0], io.BytesIO)
        assert small_source.kwargs.get("pipe") is True
        assert _source_bytes(small_source) == b"ok"
        vc.finish()
        await _wait_until(lambda: player.current is None)
    finally:
        await player.close(disconnect=False)


async def test_synth_failure_does_not_block_next_message(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    synth.fail.add("bad")
    try:
        player.enqueue(_req(1, "bad"))
        player.enqueue(_req(2, "good"))
        await _wait_until(lambda: len(vc.played) == 1)
        assert player.current is not None and player.current.message_id == 2
        assert _source_bytes(vc.played[0]) == b"AUDIO:good"
        assert synth.requests == ["bad", "good"]
        assert player.pending() == 0
        vc.finish()
        await _wait_until(lambda: player.current is None)
    finally:
        await player.close(disconnect=False)


async def test_queue_limit_counts_prefetched_messages(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    try:
        player.enqueue(_req(1, "one"))
        await _wait_until(lambda: len(vc.played) == 1)
        player.enqueue(_req(2, "two"))
        player.enqueue(_req(3, "three"))
        await _wait_until(lambda: player._ready.qsize() == 2)
        # 1 tocando + 2 prontas na RAM: a fila de espera conta as 2 prontas.
        assert player.pending() == 2
        assert player.queue.qsize() == 0
        assert player.is_full(2) is True
        assert player.is_full(3) is False
        assert player.is_full(0) is False

        vc.finish()
        await _wait_until(lambda: len(vc.played) == 2)
        assert player.pending() == 1
        assert player.is_full(2) is False
        vc.finish()
        await _wait_until(lambda: len(vc.played) == 3)
        assert player.pending() == 0
        vc.finish()
        await _wait_until(lambda: player.current is None)
    finally:
        await player.close(disconnect=False)


async def test_close_cancels_inflight_prepare_and_returns(tmp_path, monkeypatch):
    player, synth, vc = _setup(monkeypatch, tmp_path)
    gate = asyncio.Event()
    synth.gates["stuck"] = gate
    try:
        player.enqueue(_req(1, "stuck"))
        await _wait_until(lambda: "stuck" in synth.requests)
        await asyncio.wait_for(player.close(disconnect=False), timeout=1.0)
        assert player.closed is True
        assert player.pending() == 0
        assert vc.played == []
        assert player._prefetcher is not None and player._prefetcher.done()
        assert player._task.done()
    finally:
        gate.set()
