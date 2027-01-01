"""Testes do carregamento de libopus e dos erros de reproducao do player."""

from __future__ import annotations

import asyncio
import ctypes.util
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

from ttsbot import opus_support
from ttsbot import player as player_module
from ttsbot.player import GuildPlayer, TTSRequest, _playback_error_detail


class FakeOpus:
    def __init__(self, *, default_ok: bool = False, loadable: set[str] | None = None):
        self.default_ok = default_ok
        self.loadable = set(loadable or ())
        self.loaded = False
        self.default_calls = 0
        self.load_calls: list[str] = []

    def is_loaded(self) -> bool:
        return self.loaded

    def _load_default(self) -> bool:
        self.default_calls += 1
        if self.default_ok:
            self.loaded = True
        return self.default_ok

    def load_opus(self, name: str) -> None:
        self.load_calls.append(name)
        if name not in self.loadable:
            raise OSError(f"cannot load {name}")
        self.loaded = True


def test_ensure_opus_loaded_returns_true_when_already_loaded():
    fake = FakeOpus()
    fake.loaded = True
    assert opus_support.ensure_opus_loaded(_opus=fake) is True
    assert fake.default_calls == 0
    assert fake.load_calls == []


def test_ensure_opus_loaded_uses_default_first(caplog):
    fake = FakeOpus(default_ok=True)
    with caplog.at_level(logging.INFO, logger="ttsbot.opus_support"):
        assert opus_support.ensure_opus_loaded(candidates=["/opt/libopus.so.0"], _opus=fake) is True
    assert fake.default_calls == 1
    assert fake.load_calls == []
    assert any("Loaded libopus from system default" in r.getMessage() for r in caplog.records)


def test_ensure_opus_loaded_falls_back_to_candidates(caplog):
    fake = FakeOpus(loadable={"/opt/libopus.so.0"})
    candidates = ["/missing/libopus.so.0", "/opt/libopus.so.0", "/other.so"]
    with caplog.at_level(logging.INFO, logger="ttsbot.opus_support"):
        assert opus_support.ensure_opus_loaded(candidates=candidates, _opus=fake) is True
    assert fake.default_calls == 1
    assert fake.load_calls == ["/missing/libopus.so.0", "/opt/libopus.so.0"]
    assert any(
        "Loaded libopus from /opt/libopus.so.0" in r.getMessage() for r in caplog.records
    )


def test_ensure_opus_loaded_warns_with_hint_when_everything_fails(caplog):
    fake = FakeOpus()
    with caplog.at_level(logging.WARNING, logger="ttsbot.opus_support"):
        assert opus_support.ensure_opus_loaded(candidates=["/a/libopus.so.0"], _opus=fake) is False
    messages = [r.getMessage() for r in caplog.records]
    warning = next(m for m in messages if "Could not load libopus" in m)
    assert "OpusNotLoaded" in warning
    assert "OPUS_PATH" in warning
    assert "/a/libopus.so.0" in warning


def test_ensure_opus_loaded_handles_import_failure(caplog, monkeypatch):
    real_import = __import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "discord" and fromlist == ("opus",):
            raise ImportError("no discord.opus")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr("builtins.__import__", fake_import)
    with caplog.at_level(logging.WARNING, logger="ttsbot.opus_support"):
        assert opus_support.ensure_opus_loaded() is False
    assert any("Could not import discord.opus" in r.getMessage() for r in caplog.records)


def test_candidate_paths_env_find_library_system_and_bundled(tmp_path, monkeypatch):
    bundled = tmp_path / "libopus.so.0"
    monkeypatch.setattr(opus_support, "_BUNDLED", bundled)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(opus_support.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: "libopus-found.so.0")
    monkeypatch.setenv("OPUS_PATH", "/custom/libopus.so.0")

    paths = opus_support.candidate_paths()

    assert paths[0] == "/custom/libopus.so.0"
    assert paths[1] == "libopus-found.so.0"
    for system_path in opus_support._SYSTEM_PATHS:
        assert system_path in paths
    assert paths[-1] == str(bundled)
    assert len(paths) == len(set(paths))


def test_candidate_paths_skips_bundled_on_non_x86_64_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(opus_support, "_BUNDLED", tmp_path / "libopus.so.0")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(opus_support.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: None)
    monkeypatch.delenv("OPUS_PATH", raising=False)

    paths = opus_support.candidate_paths()

    assert str(tmp_path / "libopus.so.0") not in paths
    assert paths == list(opus_support._SYSTEM_PATHS)


def test_candidate_paths_non_linux_only_uses_opus_path(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("OPUS_PATH", raising=False)
    assert opus_support.candidate_paths() == []

    monkeypatch.setenv("OPUS_PATH", "C:/opus/opus.dll")
    assert opus_support.candidate_paths() == ["C:/opus/opus.dll"]


def test_candidate_paths_deduplicates_bundled_and_env(tmp_path, monkeypatch):
    bundled = tmp_path / "libopus.so.0"
    monkeypatch.setattr(opus_support, "_BUNDLED", bundled)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(opus_support.platform, "machine", lambda: "amd64")
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: None)
    monkeypatch.setenv("OPUS_PATH", str(bundled))

    paths = opus_support.candidate_paths()

    assert paths.count(str(bundled)) == 1


class OpusNotLoaded(Exception):
    pass


def test_playback_error_detail_keeps_message_and_names_empty_errors():
    assert _playback_error_detail(ValueError("boom")) == "boom"
    assert _playback_error_detail(RuntimeError()) == "RuntimeError"

    detail = _playback_error_detail(OpusNotLoaded())
    assert detail.startswith("OpusNotLoaded")
    assert "libopus not loaded" in detail
    assert "OPUS_PATH" in detail


class _FakeSynth:
    def __init__(self, path: Path):
        self.path = path

    def is_cached(self, request) -> bool:
        return False

    async def synthesize(self, request):
        return self.path


class _FakeSource:
    def __init__(self, *args, **kwargs):
        self.cleaned = False

    def cleanup(self) -> None:
        self.cleaned = True


class _FailingVoiceClient:
    def __init__(self) -> None:
        self.played: list[object] = []

    def is_connected(self) -> bool:
        return True

    def play(self, source, after=None) -> None:
        self.played.append(source)
        raise OpusNotLoaded()

    def stop(self) -> None:
        pass


async def test_player_warns_with_opus_hint_when_play_raises(tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(player_module, "discord", SimpleNamespace(FFmpegPCMAudio=_FakeSource))
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"x")
    config = SimpleNamespace(ffmpeg_path="ffmpeg")
    bot = SimpleNamespace(config=config, synth=_FakeSynth(audio), session=None)
    vc = _FailingVoiceClient()
    player = GuildPlayer(bot, SimpleNamespace(id=4321), vc)
    request = TTSRequest(message_id=1, text="hello", mode="edge", voice="en-US-AriaNeural")

    try:
        with caplog.at_level(logging.WARNING, logger="ttsbot.player"):
            assert player.enqueue(request)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 2.0
            while not any(
                "Could not start playback in guild 4321" in r.getMessage()
                for r in caplog.records
            ):
                if loop.time() > deadline:
                    raise AssertionError("timeout aguardando o aviso do player")
                await asyncio.sleep(0.01)
    finally:
        await player.close(disconnect=False)

    warning = next(
        r.getMessage()
        for r in caplog.records
        if "Could not start playback in guild 4321" in r.getMessage()
    )
    assert "OpusNotLoaded" in warning
    assert "OPUS_PATH" in warning
    assert isinstance(vc.played[0], _FakeSource)
    assert vc.played[0].cleaned is True
