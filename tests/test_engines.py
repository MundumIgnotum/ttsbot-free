"""Tests for TTS synthesis, caching, chunk concat and translation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ttsbot import chunking
from ttsbot.tts import engines
from ttsbot.tts.engines import (
    EDGE_CHUNK_CHARS,
    Synthesizer,
    SynthRequest,
    TTSEngineError,
    _run_ffmpeg_sync,
    atempo_filter,
)

# ------------------------------------------------------------------ helpers
@pytest.mark.parametrize(
    "rate, expected",
    [
        (1.0, "atempo=1.0000"),
        (2.0, "atempo=2.0000"),
        (4.0, "atempo=2.0000,atempo=2.0000"),
        (0.25, "atempo=0.5000,atempo=0.5000"),
        (0.5, "atempo=0.5000"),
        (3.0, "atempo=2.0000,atempo=1.5000"),
        (1.5, "atempo=1.5000"),
    ],
)
def test_atempo_filter(rate, expected):
    assert atempo_filter(rate) == expected


def test_atempo_filter_handles_extreme_low_rate():
    result = atempo_filter(0.01)
    parts = result.split(",")
    assert all(p.startswith("atempo=") for p in parts)
    assert len(parts) >= 5


# -------------------------------------------------------------------- cache
def make_request(**overrides) -> SynthRequest:
    values = dict(
        text="hello world",
        mode="edge",
        voice="en-US-AriaNeural",
        rate=1.0,
        pitch=0,
        volume=0,
    )
    values.update(overrides)
    return SynthRequest(**values)


def test_cache_key_is_deterministic_and_sensitive(config, catalog):
    synth = Synthesizer(config, catalog)
    base = synth.cache_key(make_request())
    assert base == synth.cache_key(make_request())
    assert len(base) == 64
    assert base != synth.cache_key(make_request(text="hello world!"))
    assert base != synth.cache_key(make_request(voice="en-US-GuyNeural"))
    assert base != synth.cache_key(make_request(rate=1.1))
    assert base != synth.cache_key(make_request(pitch=5))
    assert base != synth.cache_key(make_request(volume=5))
    assert base != synth.cache_key(make_request(mode="gtts"))


def test_extension_for(config, catalog):
    synth = Synthesizer(config, catalog)
    assert synth.extension_for("edge") == "mp3"
    assert synth.extension_for("gtts") == "mp3"
    assert synth.extension_for("espeak") == "wav"


def test_is_cached_tracks_cache_file(config, catalog):
    synth = Synthesizer(config, catalog)
    request = make_request()
    path = synth.cache_path_for(request)

    assert synth.is_cached(request) is False
    path.write_bytes(b"")
    assert synth.is_cached(request) is False  # arquivo vazio não conta como cache
    path.write_bytes(b"audio")
    assert synth.is_cached(request) is True
    assert synth.cache_path_for(make_request(text="outra frase")) != path


def test_cleanup_tmp(config, catalog):
    synth = Synthesizer(config, catalog)
    leftover = config.tmp_dir / "leftover.mp3"
    leftover.write_bytes(b"x")
    subdir = config.tmp_dir / "edge-old"
    subdir.mkdir()
    (subdir / "part.mp3").write_bytes(b"y")
    synth.cleanup_tmp()
    assert not leftover.exists()
    assert not subdir.exists()
    synth.cleanup_tmp()  # idempotent


def test_prune_cache_removes_oldest_files(config, catalog):
    synth = Synthesizer(config, catalog)
    synth._max_bytes = 1_000_000  # 1 MB for the test

    old = config.cache_dir / "old.mp3"
    new = config.cache_dir / "new.mp3"
    ignored = config.cache_dir / "ignored.txt"
    for path in (old, new, ignored):
        path.write_bytes(b"a" * 600_000)
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))

    synth._prune_cache_sync()

    assert not old.exists()
    assert new.exists()
    assert ignored.exists()


async def test_prune_cache_keeps_small_cache(config, catalog):
    synth = Synthesizer(config, catalog)
    small = config.cache_dir / "small.mp3"
    small.write_bytes(b"a" * 10)
    await synth._prune_cache()
    assert small.exists()


# --------------------------------------------------------------- synthesize
async def test_synthesize_rejects_empty_text(config, catalog):
    synth = Synthesizer(config, catalog)
    with pytest.raises(TTSEngineError):
        await synth.synthesize(make_request(text=""))
    with pytest.raises(TTSEngineError):
        await synth.synthesize(make_request(text="   "))


async def test_synthesize_unknown_mode(config, catalog):
    synth = Synthesizer(config, catalog)
    with pytest.raises(TTSEngineError, match="unknown TTS mode"):
        await synth.synthesize(make_request(mode="bogus"))


async def test_synthesize_espeak_without_binary(config, catalog):
    catalog.espeak_binary = None
    synth = Synthesizer(config, catalog)
    with pytest.raises(TTSEngineError, match="eSpeak"):
        await synth.synthesize(make_request(mode="espeak", voice="en", rate=150.0))


async def test_edge_single_chunk_and_cache_hit(config, catalog, monkeypatch):
    synth = Synthesizer(config, catalog)
    calls = []

    async def fake_stream(text, voice, rate, volume, pitch, out_path):
        calls.append((text, voice, rate, volume, pitch))
        Path(out_path).write_bytes(b"ID3-fake-audio")

    monkeypatch.setattr(synth, "_edge_stream", fake_stream)

    request = make_request(text="hello", rate=1.25, pitch=5, volume=-10)
    path = await synth.synthesize(request)
    assert path.exists()
    assert path.parent == config.cache_dir
    assert path.suffix == ".mp3"
    assert path.read_bytes() == b"ID3-fake-audio"
    assert calls == [("hello", "en-US-AriaNeural", "+25%", "-10%", "+5Hz")]

    # Second call must hit the cache without calling the engine again.
    cache_key = synth.cache_key(request)
    path2 = await synth.synthesize(request)
    assert path2 == path
    assert path2.name == f"{cache_key}.mp3"
    assert len(calls) == 1

    # Different text misses the cache.
    await synth.synthesize(make_request(text="hello again"))
    assert len(calls) == 2


async def test_edge_multi_chunk_concatenation(config, catalog, monkeypatch):
    synth = Synthesizer(config, catalog)
    stream_calls = []
    ffmpeg_calls = []

    async def fake_stream(text, voice, rate, volume, pitch, out_path):
        stream_calls.append(text)
        Path(out_path).write_bytes(b"chunk:" + text[:20].encode("utf-8"))

    async def fake_ffmpeg(arguments, *, timeout=60.0):
        ffmpeg_calls.append(arguments)
        assert arguments[:5] == ["-f", "concat", "-safe", "0", "-i"]
        list_file = Path(arguments[5])
        entries = list_file.read_text(encoding="utf-8").splitlines()
        assert len(entries) == len(stream_calls)
        assert all(entry.startswith("file '") for entry in entries)
        Path(arguments[-1]).write_bytes(b"CONCATENATED-AUDIO")

    monkeypatch.setattr(synth, "_edge_stream", fake_stream)
    monkeypatch.setattr(synth, "_run_ffmpeg", fake_ffmpeg)

    text = ("This is a fairly long sentence for testing chunking. " * 35).strip()
    expected_chunks = chunking.split_text(text, EDGE_CHUNK_CHARS)
    assert len(expected_chunks) >= 2

    path = await synth.synthesize(make_request(text=text))
    assert path.exists()
    assert path.read_bytes() == b"CONCATENATED-AUDIO"
    assert stream_calls == expected_chunks
    assert len(ffmpeg_calls) == 1
    assert ffmpeg_calls[0][-3:-1] == ["-c", "copy"]
    assert Path(ffmpeg_calls[0][-1]).parent == config.tmp_dir
    # temporary working directory was cleaned up
    assert list(config.tmp_dir.iterdir()) == []


# -------------------------------------------------------------------- gTTS
class FakeGTTS:
    instances: list["FakeGTTS"] = []
    fail = False

    def __init__(self, text=None, lang=None, **kwargs):
        if FakeGTTS.fail:
            raise RuntimeError("network down")
        self.text = text
        self.lang = lang
        FakeGTTS.instances.append(self)

    def write_to_fp(self, fp):
        fp.write(b"FAKE-GTTS-MP3")


def test_gtts_rate_one_moves_raw_file(config, catalog, tmp_path, monkeypatch):
    FakeGTTS.instances = []
    FakeGTTS.fail = False
    monkeypatch.setattr("gtts.gTTS", FakeGTTS)

    def unexpected_ffmpeg(*args, **kwargs):
        raise AssertionError("ffmpeg should not be called for rate 1.0")

    monkeypatch.setattr(engines, "_run_ffmpeg_sync", unexpected_ffmpeg)

    synth = Synthesizer(config, catalog)
    out = tmp_path / "out.mp3"
    request = make_request(mode="gtts", voice="pt", rate=1.0, text="olá mundo")
    synth._synth_gtts_sync(request, out)

    assert out.exists()
    assert out.read_bytes() == b"FAKE-GTTS-MP3"
    assert not out.with_name("out-raw.mp3").exists()
    assert len(FakeGTTS.instances) == 1
    assert FakeGTTS.instances[0].text == "olá mundo"
    assert FakeGTTS.instances[0].lang == "pt"


def test_gtts_rate_uses_atempo_filter(config, catalog, tmp_path, monkeypatch):
    FakeGTTS.instances = []
    FakeGTTS.fail = False
    monkeypatch.setattr("gtts.gTTS", FakeGTTS)

    ffmpeg_calls = []

    def fake_ffmpeg_sync(ffmpeg_path, arguments, *, timeout=60.0):
        ffmpeg_calls.append((ffmpeg_path, list(arguments)))
        Path(arguments[-1]).write_bytes(b"FAST-GTTS-MP3")

    monkeypatch.setattr(engines, "_run_ffmpeg_sync", fake_ffmpeg_sync)

    synth = Synthesizer(config, catalog)
    out = tmp_path / "out.mp3"
    request = make_request(mode="gtts", voice="en", rate=2.0, text="fast")
    synth._synth_gtts_sync(request, out)

    assert out.read_bytes() == b"FAST-GTTS-MP3"
    assert len(ffmpeg_calls) == 1
    ffmpeg_path, args = ffmpeg_calls[0]
    assert ffmpeg_path == config.ffmpeg_path
    assert "-filter:a" in args
    filter_index = args.index("-filter:a")
    assert args[filter_index + 1] == "atempo=2.0000"
    assert not out.with_name("out-raw.mp3").exists()


async def test_gtts_failure_wrapped(config, catalog, monkeypatch):
    FakeGTTS.fail = True
    monkeypatch.setattr("gtts.gTTS", FakeGTTS)
    synth = Synthesizer(config, catalog)
    with pytest.raises(TTSEngineError, match="gTTS failed"):
        await synth.synthesize(make_request(mode="gtts", voice="en", text="hello"))


# -------------------------------------------------------------- online tests
@pytest.mark.online
async def test_online_edge_synthesis(config, catalog):
    synth = Synthesizer(config, catalog)
    path = await synth.synthesize(make_request(text="Hello, this is a test of the free voices."))
    assert path.exists()
    assert path.stat().st_size > 1000
    _run_ffmpeg_sync(config.ffmpeg_path, ["-i", str(path), "-f", "null", "-"])


@pytest.mark.online
async def test_online_edge_long_text_concat(config, catalog):
    synth = Synthesizer(config, catalog)
    text = ("This is a long test sentence used to exercise concatenation. " * 30).strip()
    assert len(text) > EDGE_CHUNK_CHARS
    path = await synth.synthesize(
        make_request(text=text, rate=1.2, pitch=-5, volume=10)
    )
    assert path.exists()
    assert path.stat().st_size > 2000
    _run_ffmpeg_sync(config.ffmpeg_path, ["-i", str(path), "-f", "null", "-"])


@pytest.mark.online
async def test_online_gtts_synthesis_and_rate(config, catalog):
    synth = Synthesizer(config, catalog)
    normal = await synth.synthesize(make_request(mode="gtts", voice="pt", text="Olá mundo, tudo bem?"))
    assert normal.exists()
    assert normal.stat().st_size > 500
    _run_ffmpeg_sync(config.ffmpeg_path, ["-i", str(normal), "-f", "null", "-"])

    fast_request = make_request(mode="gtts", voice="pt", text="Olá mundo, tudo bem?", rate=1.8)
    fast = await synth.synthesize(fast_request)
    assert fast.exists()
    assert fast != normal
    assert fast.stat().st_size > 500
    _run_ffmpeg_sync(config.ffmpeg_path, ["-i", str(fast), "-f", "null", "-"])

    # cache hit
    assert await synth.synthesize(fast_request) == fast


@pytest.mark.online
async def test_online_translation():
    import aiohttp

    from ttsbot.tts.translate import TranslationError, translate_text

    async with aiohttp.ClientSession() as session:
        result = await translate_text(session, "Hello world, how are you?", "pt")
        assert "mundo" in result.lower()
        assert await translate_text(session, "", "pt") == ""
        with pytest.raises(TranslationError):
            await translate_text(session, "hello", "")
