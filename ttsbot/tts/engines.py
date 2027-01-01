"""Free TTS synthesis with caching (Edge Neural, Google Translate TTS, eSpeak NG)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from ..catalog import Catalog
from ..chunking import split_text
from ..config import Config

log = logging.getLogger(__name__)

EDGE_CHUNK_CHARS = 1200
_CACHE_SUFFIXES = {".mp3", ".wav"}


class TTSEngineError(RuntimeError):
    """Raised when an engine could not produce audio."""


@dataclass(frozen=True)
class SynthRequest:
    text: str
    mode: str
    voice: str
    rate: float = 1.0
    pitch: int = 0
    volume: int = 0


def atempo_filter(rate: float) -> str:
    """Build an ffmpeg ``atempo`` filter chain for any positive multiplier."""
    rate = max(0.05, float(rate))
    factors: list[float] = []
    while rate > 2.0:
        factors.append(2.0)
        rate /= 2.0
    while rate < 0.5:
        factors.append(0.5)
        rate /= 0.5
    factors.append(rate)
    return ",".join(f"atempo={factor:.4f}" for factor in factors)


def _run_ffmpeg_sync(ffmpeg_path: str, arguments: list[str], *, timeout: float = 60.0) -> None:
    """Run ffmpeg synchronously (used from worker threads)."""
    command = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        *arguments,
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except OSError as exc:
        raise TTSEngineError(f"could not start ffmpeg: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise TTSEngineError("ffmpeg timed out") from exc
    if result.returncode != 0:
        detail = (result.stderr or b"").decode("utf-8", "ignore").strip()[:300]
        raise TTSEngineError(f"ffmpeg failed: {detail}")


class Synthesizer:
    def __init__(self, config: Config, catalog: Catalog):
        self.config = config
        self.catalog = catalog
        self.cache_dir = config.cache_dir
        self.tmp_dir = config.tmp_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self._max_bytes = max(1, config.cache_max_mb) * 1024 * 1024
        self._prune_lock = asyncio.Lock()

    # ------------------------------------------------------------------ cache
    def cache_key(self, request: SynthRequest) -> str:
        payload = (
            f"v2|{request.mode}|{request.voice}|{request.rate:.4f}|"
            f"{request.pitch}|{request.volume}|{request.text}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def extension_for(self, mode: str) -> str:
        return "wav" if mode == "espeak" else "mp3"

    def cache_path_for(self, request: SynthRequest) -> Path:
        """Final cache file path for ``request`` (exists or not)."""
        return self.cache_dir / f"{self.cache_key(request)}.{self.extension_for(request.mode)}"

    def is_cached(self, request: SynthRequest) -> bool:
        """True when ``synthesize(request)`` can return a cached file without network/TTS."""
        try:
            path = self.cache_path_for(request)
            return path.exists() and path.stat().st_size > 0
        except OSError:
            return False

    def cleanup_tmp(self) -> None:
        """Remove leftovers from previous runs."""
        try:
            for entry in self.tmp_dir.iterdir():
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    try:
                        entry.unlink()
                    except OSError:
                        pass
        except FileNotFoundError:
            pass

    def _prune_cache_sync(self) -> None:
        files: list[tuple[float, int, Path]] = []
        total = 0
        try:
            entries = list(self.cache_dir.iterdir())
        except FileNotFoundError:
            return
        for path in entries:
            try:
                if not path.is_file() or path.suffix not in _CACHE_SUFFIXES:
                    continue
                stat = path.stat()
                total += stat.st_size
                files.append((stat.st_mtime, stat.st_size, path))
            except OSError:
                continue
        if total <= self._max_bytes:
            return
        files.sort(key=lambda item: item[0])
        target = int(self._max_bytes * 0.8)
        for _, size, path in files:
            if total <= target:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass

    async def _prune_cache(self) -> None:
        async with self._prune_lock:
            await asyncio.to_thread(self._prune_cache_sync)

    # ------------------------------------------------------------- public API
    async def synthesize(self, request: SynthRequest) -> Path:
        """Synthesize (or return the cached) audio file for ``request``."""
        if not request.text or not request.text.strip():
            raise TTSEngineError("empty text")

        extension = self.extension_for(request.mode)
        final_path = self.cache_path_for(request)
        if final_path.exists() and final_path.stat().st_size > 0:
            try:
                os.utime(final_path, None)
            except OSError:
                pass
            return final_path

        token = f"{os.getpid()}-{time.monotonic_ns()}"
        tmp_path = self.tmp_dir / f"synth-{token}.{extension}"
        try:
            if request.mode == "edge":
                await self._synth_edge(request, tmp_path)
            elif request.mode == "gtts":
                await asyncio.to_thread(self._synth_gtts_sync, request, tmp_path)
            elif request.mode == "espeak":
                await self._synth_espeak(request, tmp_path)
            else:
                raise TTSEngineError(f"unknown TTS mode: {request.mode}")

            if not tmp_path.exists() or tmp_path.stat().st_size == 0:
                raise TTSEngineError(f"{request.mode} produced no audio")
            os.replace(tmp_path, final_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        await self._prune_cache()
        return final_path

    async def store_cached(self, request: SynthRequest, data: bytes) -> Path:
        """Store audio produced by another bot server in the local cache."""
        if not data:
            raise TTSEngineError("empty audio")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        extension = self.extension_for(request.mode)
        final_path = self.cache_path_for(request)
        token = f"{os.getpid()}-{time.monotonic_ns()}"
        tmp_path = self.tmp_dir / f"remote-{token}.{extension}"
        try:
            await asyncio.to_thread(tmp_path.write_bytes, data)
            os.replace(tmp_path, final_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        await self._prune_cache()
        return final_path

    # ------------------------------------------------------------------- edge
    async def _edge_stream(
        self, text: str, voice: str, rate: str, volume: str, pitch: str, out_path: Path
    ) -> None:
        import edge_tts

        communicate = edge_tts.Communicate(
            text, voice, rate=rate, volume=volume, pitch=pitch
        )
        written = 0
        with open(out_path, "wb") as handle:
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    handle.write(chunk["data"])
                    written += len(chunk["data"])
        if written == 0:
            raise TTSEngineError("Edge TTS returned no audio")

    async def _synth_edge(self, request: SynthRequest, out_path: Path) -> None:
        rate = f"{round((request.rate - 1.0) * 100):+d}%"
        volume = f"{request.volume:+d}%"
        pitch = f"{request.pitch:+d}Hz"

        chunks = split_text(request.text, EDGE_CHUNK_CHARS)
        if not chunks:
            raise TTSEngineError("empty text")
        if len(chunks) == 1:
            await self._edge_stream(chunks[0], request.voice, rate, volume, pitch, out_path)
            return

        work_dir = Path(tempfile.mkdtemp(prefix="edge-", dir=self.tmp_dir))
        try:
            parts: list[Path] = []
            for index, chunk in enumerate(chunks):
                part = work_dir / f"part-{index:03d}.mp3"
                await self._edge_stream(chunk, request.voice, rate, volume, pitch, part)
                parts.append(part)

            list_file = work_dir / "list.txt"
            lines = []
            for part in parts:
                safe = part.as_posix().replace("'", "'\\''")
                lines.append(f"file '{safe}'")
            list_file.write_text("\n".join(lines), encoding="utf-8")

            await self._run_ffmpeg(
                [
                    "-f", "concat", "-safe", "0", "-i", str(list_file),
                    "-c", "copy", str(out_path),
                ]
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    # ------------------------------------------------------------------- gtts
    def _synth_gtts_sync(self, request: SynthRequest, out_path: Path) -> None:
        from gtts import gTTS

        raw_path = out_path.with_name(f"{out_path.stem}-raw{out_path.suffix}")
        try:
            try:
                speech = gTTS(text=request.text, lang=request.voice)
                with open(raw_path, "wb") as handle:
                    speech.write_to_fp(handle)
            except Exception as exc:
                raise TTSEngineError(f"gTTS failed: {exc}") from exc
            if not raw_path.exists() or raw_path.stat().st_size == 0:
                raise TTSEngineError("gTTS returned no audio")

            if abs(request.rate - 1.0) > 0.005:
                # gTTS has no native speaking rate, so apply ffmpeg's atempo filter
                # here (instead of at playback time) so both the player and the
                # /tts command get rate-adjusted audio from the same cache entry.
                _run_ffmpeg_sync(
                    self.config.ffmpeg_path,
                    [
                        "-i", str(raw_path),
                        "-filter:a", atempo_filter(request.rate),
                        "-b:a", "96k",
                        str(out_path),
                    ],
                )
            else:
                os.replace(raw_path, out_path)
        finally:
            if raw_path.exists():
                try:
                    raw_path.unlink()
                except OSError:
                    pass

    # ----------------------------------------------------------------- espeak
    async def _synth_espeak(self, request: SynthRequest, out_path: Path) -> None:
        binary = self.catalog.espeak_binary
        if not binary:
            raise TTSEngineError(
                "eSpeak NG is not installed on this machine "
                "(install `espeak-ng` or set ESPEAK_PATH)."
            )
        speed = int(round(request.rate))
        try:
            process = await asyncio.create_subprocess_exec(
                binary,
                "-v", request.voice,
                "-s", str(speed),
                "-w", str(out_path),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise TTSEngineError(f"could not start eSpeak NG: {exc}") from exc
        _, stderr = await process.communicate(request.text.encode("utf-8"))
        if process.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
            detail = (stderr or b"").decode("utf-8", "ignore").strip()[:200]
            raise TTSEngineError(f"eSpeak NG failed: {detail or 'unknown error'}")

    # ---------------------------------------------------------------- helpers
    async def _run_ffmpeg(self, arguments: list[str], *, timeout: float = 60.0) -> None:
        command = [
            self.config.ffmpeg_path,
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            *arguments,
        ]
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise TTSEngineError(f"could not start ffmpeg: {exc}") from exc
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.wait()
            raise TTSEngineError("ffmpeg timed out") from exc
        if process.returncode != 0:
            detail = (stderr or b"").decode("utf-8", "ignore").strip()[:300]
            raise TTSEngineError(f"ffmpeg failed: {detail}")
