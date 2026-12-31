"""Testes do log de tempos do player (diagnóstico de atraso/delay)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

from ttsbot import player as player_module
from ttsbot.player import GuildPlayer, TTSRequest
from ttsbot.tts.engines import SynthRequest


class FakeSynth:
    def __init__(self, path: Path, *, cached: bool = False):
        self.path = path
        self.cached = cached
        self.requests: list[SynthRequest] = []

    def is_cached(self, request: SynthRequest) -> bool:
        return self.cached

    async def synthesize(self, request: SynthRequest) -> Path:
        self.requests.append(request)
        return self.path


class FakeVoiceClient:
    def __init__(self) -> None:
        self.played: list[object] = []

    def is_connected(self) -> bool:
        return True

    def play(self, source, after=None) -> None:
        self.played.append(source)
        if after is not None:
            after(None)

    def stop(self) -> None:
        pass


class FakeConfig:
    ffmpeg_path = "ffmpeg"


class FakeBot:
    def __init__(self, synth: FakeSynth):
        self.synth = synth
        self.config = FakeConfig()
        self.session = None


class FakeGuild:
    id = 4321


class FakeSource:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    def cleanup(self) -> None:
        pass


def _patch_audio(monkeypatch):
    monkeypatch.setattr(player_module, "discord", SimpleNamespace(FFmpegPCMAudio=FakeSource))


async def _wait_until(predicate, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("timeout aguardando o player")
        await asyncio.sleep(0.01)


def _timing_lines(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "ttsbot.player" and "TTS timings in guild 4321" in record.getMessage()
    ]


async def test_player_logs_timing_for_generated_audio(tmp_path, caplog, monkeypatch):
    _patch_audio(monkeypatch)
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"x")
    synth = FakeSynth(audio, cached=False)
    vc = FakeVoiceClient()
    player = GuildPlayer(FakeBot(synth), FakeGuild(), vc)
    request = TTSRequest(message_id=1, text="hello", mode="edge", voice="en-US-AriaNeural")

    try:
        with caplog.at_level(logging.INFO, logger="ttsbot.player"):
            assert player.enqueue(request)
            assert request.enqueued_at > 0
            await _wait_until(lambda: bool(_timing_lines(caplog)))
    finally:
        await player.close(disconnect=False)

    lines = _timing_lines(caplog)
    assert len(lines) == 1
    line = lines[0]
    assert "queue=" in line
    assert "translate=0ms" in line
    assert "synth=" in line
    assert "(generated)" in line
    assert "play=" in line
    assert "total=" in line
    assert synth.requests[0].text == "hello"


async def test_player_logs_cache_hit_and_translation_time(tmp_path, caplog, monkeypatch):
    _patch_audio(monkeypatch)

    async def fake_translate(_session, text, lang):
        assert lang == "pt"
        return "olá"

    monkeypatch.setattr(player_module, "translate_text", fake_translate)
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"x")
    synth = FakeSynth(audio, cached=True)
    vc = FakeVoiceClient()
    player = GuildPlayer(FakeBot(synth), FakeGuild(), vc)
    request = TTSRequest(
        message_id=2,
        text="hello",
        mode="edge",
        voice="en-US-AriaNeural",
        translation_lang="pt",
    )

    try:
        with caplog.at_level(logging.INFO, logger="ttsbot.player"):
            assert player.enqueue(request)
            await _wait_until(lambda: bool(_timing_lines(caplog)))
    finally:
        await player.close(disconnect=False)

    line = _timing_lines(caplog)[0]
    assert "(cache)" in line
    assert "translate=0ms" in line  # rápido, mas o estágio é medido
    assert synth.requests[0].text == "olá"


async def test_player_logs_translation_elapsed(tmp_path, caplog, monkeypatch):
    _patch_audio(monkeypatch)

    async def slow_translate(_session, text, lang):
        await asyncio.sleep(0.03)
        return "olá"

    monkeypatch.setattr(player_module, "translate_text", slow_translate)
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"x")
    synth = FakeSynth(audio, cached=True)
    vc = FakeVoiceClient()
    player = GuildPlayer(FakeBot(synth), FakeGuild(), vc)
    request = TTSRequest(
        message_id=3,
        text="hello",
        mode="edge",
        voice="en-US-AriaNeural",
        translation_lang="pt",
    )

    try:
        with caplog.at_level(logging.INFO, logger="ttsbot.player"):
            assert player.enqueue(request)
            await _wait_until(lambda: bool(_timing_lines(caplog)))
    finally:
        await player.close(disconnect=False)

    line = _timing_lines(caplog)[0]
    marker = line.split("translate=", 1)[1].split("ms", 1)[0]
    assert float(marker) >= 20.0
