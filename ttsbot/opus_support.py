"""Carregamento da libopus para reproducao de voz no Discord.

O discord.py precisa de uma biblioteca compartilhada ``libopus`` para codificar
o audio PCM do FFmpeg antes de enviar ao Discord. Em Windows/macOS e em imagens
Linux comuns ela e encontrada sozinha; em containers Linux minimos (Alpine/musl,
por exemplo) pode faltar, e o erro do discord.py (``OpusNotLoaded``) aparece
sem mensagem. Este modulo tenta a busca padrao do discord.py, caminhos comuns
do sistema, ``OPUS_PATH`` e, em Linux x86_64, a copia embutida em
``ttsbot/libs/linux-x86_64-musl/libopus.so.0``.
"""

from __future__ import annotations

import ctypes.util
import logging
import os
import platform
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_BUNDLED = (
    Path(__file__).resolve().parent / "libs" / "linux-x86_64-musl" / "libopus.so.0"
)

_SYSTEM_PATHS: tuple[str, ...] = (
    "/usr/lib/libopus.so.0",
    "/usr/lib/libopus.so",
    "/usr/local/lib/libopus.so.0",
    "/usr/lib/x86_64-linux-gnu/libopus.so.0",
    "/lib/x86_64-linux-gnu/libopus.so.0",
    "/usr/lib64/libopus.so.0",
    "/lib64/libopus.so.0",
)


def candidate_paths() -> list[str]:
    """Caminhos de libopus a tentar, em ordem de preferencia (sem duplicados)."""
    raw: list[str | None] = []
    env_path = os.getenv("OPUS_PATH", "").strip()
    if env_path:
        raw.append(env_path)
    if sys.platform.startswith("linux"):
        try:
            raw.append(ctypes.util.find_library("opus"))
        except Exception:
            raw.append(None)
        raw.extend(_SYSTEM_PATHS)
        if platform.machine().lower() in {"x86_64", "amd64"}:
            raw.append(str(_BUNDLED))

    paths: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not item or item in seen:
            continue
        seen.add(item)
        paths.append(item)
    return paths


def ensure_opus_loaded(
    *, candidates: list[str] | None = None, _opus: Any = None
) -> bool:
    """Garante que o discord.py tenha uma libopus carregada.

    Retorna ``True`` se a biblioteca estiver (ou ficar) carregada. Nunca levanta
    excecao: se nada funcionar, registra um aviso claro no inicio do log.
    ``candidates`` e ``_opus`` sao pontos de injecao para os testes.
    """
    if _opus is None:
        try:
            from discord import opus as _opus
        except Exception as exc:
            log.warning(
                "Could not import discord.opus (%s); voice playback unavailable",
                exc,
            )
            return False

    try:
        if _opus.is_loaded():
            return True
    except Exception:
        pass

    try:
        if _opus._load_default():
            log.info("Loaded libopus from system default")
            return True
    except Exception:
        pass

    if candidates is None:
        try:
            candidates = candidate_paths()
        except Exception:
            candidates = []

    tried: list[str] = []
    for path in candidates:
        if not path:
            continue
        tried.append(path)
        try:
            _opus.load_opus(path)
        except Exception:
            continue
        if _opus.is_loaded():
            log.info("Loaded libopus from %s", path)
            return True

    log.warning(
        "Could not load libopus (OpusNotLoaded): voice playback will fail until "
        "libopus is available. Install the opus package (e.g. apt install "
        "libopus0 / apk add opus) or set OPUS_PATH to a libopus shared library. "
        "Tried: %s",
        ", ".join(tried) or "nothing",
    )
    return False
