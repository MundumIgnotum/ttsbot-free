"""Modo servidor do bot: instancias extras que so geram o audio TTS via HTTP.

O bot principal (conectado ao Discord) escolhe um destes servidores para
sintetizar cada mensagem (veja ``ttsbot/server_pool.py``). Cada servidor expoe:

- ``GET /health`` -> ``{"ok": true, "service": "legere-tts-server", "name": ...}``
- ``POST /synth``  -> recebe ``{text, mode, voice, rate, pitch, volume}`` e devolve
  os bytes do audio (``audio/mpeg`` ou ``audio/wav``).
- ``GET/POST /settings/changes`` -> replica local das configuracoes (setup,
  vozes, prefixos...) trocada com o bot/outros servidores; veja
  ``ttsbot/settings_sync.py``.

Todos os endpoints exigem o cabecalho ``X-Bot-Server-Secret`` com o mesmo valor
de ``BOT_SERVER_SECRET`` configurado no bot principal. Para rodar neste modo:
``BOT_SERVER_MODE=worker`` (nao precisa de ``DISCORD_TOKEN``).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import socket
import time
from typing import Any

from aiohttp import web

from .catalog import Catalog
from .config import Config
from .constants import BOT_SERVER_PROTOCOL, BOT_SERVER_SECRET_HEADER, BOT_SERVER_SERVICE
from .settings_sync import (
    MAX_ENTRIES,
    SETTINGS_MAX_BODY_BYTES,
    SETTINGS_SYNC_PATH,
    SettingsReplica,
)
from .tts.engines import Synthesizer, SynthRequest, TTSEngineError

log = logging.getLogger(__name__)

VALID_MODES = frozenset({"edge", "gtts", "espeak"})
MAX_SYNTH_TEXT_CHARS = 50_000
MAX_BODY_BYTES = 512 * 1024
DEFAULT_WORKER_NAME = "Legere Server"

# aiohttp >= 3.9 prefere AppKey em vez de chaves de texto em web.Application.
if hasattr(web, "AppKey"):
    CONFIG_KEY: Any = web.AppKey("config", Config)
    SYNTH_KEY: Any = web.AppKey("synth", object)
    NAME_KEY: Any = web.AppKey("worker_name", str)
    STARTED_KEY: Any = web.AppKey("started_at", float)
    SEMAPHORE_KEY: Any = web.AppKey("synth_semaphore", asyncio.Semaphore)
    SECRET_KEY: Any = web.AppKey("secret", str)
    SETTINGS_KEY: Any = web.AppKey("settings_replica", SettingsReplica)
else:  # pragma: no cover - aiohttp antigo
    CONFIG_KEY = "config"
    SYNTH_KEY = "synth"
    NAME_KEY = "worker_name"
    STARTED_KEY = "started_at"
    SEMAPHORE_KEY = "synth_semaphore"
    SECRET_KEY = "secret"
    SETTINGS_KEY = "settings_replica"


def worker_name(config: Config) -> str:
    """Nome exibido do servidor (BOT_SERVER_NAME -> hostname -> padrao)."""
    configured = (config.bot_server_name or "").strip()
    if configured:
        return configured[:60]
    try:
        host = socket.gethostname().strip()
    except OSError:
        host = ""
    return (host or DEFAULT_WORKER_NAME)[:60]


def _authorized(request: web.Request) -> bool:
    secret = request.app[SECRET_KEY] or ""
    if not secret:
        return False
    provided = request.headers.get(BOT_SERVER_SECRET_HEADER, "")
    if not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), secret.encode("utf-8"))


def _unauthorized() -> web.Response:
    return web.json_response(
        {"ok": False, "error": "unauthorized"},
        status=401,
        headers={"Cache-Control": "no-store"},
    )


def _parse_rate(value: Any) -> float:
    if value is None:
        value = 1.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("rate must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("rate must be a finite number")
    return max(0.05, min(10.0, number))


def _parse_int(value: Any, name: str, low: int, high: int) -> int:
    if value is None:
        value = 0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be an integer")
    number = float(value)
    if not math.isfinite(number) or not number.is_integer():
        raise ValueError(f"{name} must be an integer")
    return max(low, min(high, int(number)))


def parse_synth_payload(payload: Any) -> SynthRequest:
    """Valida o JSON recebido em ``POST /synth`` e monta um ``SynthRequest``."""
    if not isinstance(payload, dict):
        raise ValueError("body must be a JSON object")
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text is required")
    if len(text) > MAX_SYNTH_TEXT_CHARS:
        raise ValueError(f"text is too long (max {MAX_SYNTH_TEXT_CHARS} characters)")
    mode = payload.get("mode")
    if not isinstance(mode, str) or mode not in VALID_MODES:
        raise ValueError("mode must be one of: edge, gtts, espeak")
    voice = payload.get("voice")
    if not isinstance(voice, str) or not voice.strip() or len(voice) > 200:
        raise ValueError("voice is required (max 200 characters)")
    rate = _parse_rate(payload.get("rate", 1.0))
    pitch = _parse_int(payload.get("pitch", 0), "pitch", -50, 50)
    volume = _parse_int(payload.get("volume", 0), "volume", -90, 100)
    return SynthRequest(
        text=text,
        mode=mode,
        voice=voice.strip(),
        rate=rate,
        pitch=pitch,
        volume=volume,
    )


async def handle_health(request: web.Request) -> web.Response:
    if not _authorized(request):
        return _unauthorized()
    app = request.app
    uptime = max(0.0, time.monotonic() - app[STARTED_KEY])
    return web.json_response(
        {
            "ok": True,
            "service": BOT_SERVER_SERVICE,
            "protocol": BOT_SERVER_PROTOCOL,
            "name": app[NAME_KEY],
            "uptime_seconds": round(uptime, 1),
        },
        headers={"Cache-Control": "no-store"},
    )


async def handle_synth(request: web.Request) -> web.Response:
    if not _authorized(request):
        return _unauthorized()
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
    except Exception:
        return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)

    try:
        synth_request = parse_synth_payload(payload)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)

    app = request.app
    synth: Any = app[SYNTH_KEY]
    semaphore: asyncio.Semaphore = app[SEMAPHORE_KEY]
    async with semaphore:
        try:
            was_cached = bool(synth.is_cached(synth_request))
        except Exception:
            was_cached = False
        try:
            path = await synth.synthesize(synth_request)
        except TTSEngineError as exc:
            log.warning("Worker TTS failed (mode=%s): %s", synth_request.mode, exc)
            return web.json_response(
                {"ok": False, "error": str(exc)[:300] or "TTS engine error"}, status=502
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Unexpected worker TTS error (mode=%s)", synth_request.mode)
            return web.json_response({"ok": False, "error": "internal error"}, status=500)
        try:
            data = await asyncio.to_thread(path.read_bytes)
        except OSError as exc:
            log.warning("Worker could not read synthesized audio: %s", exc)
            return web.json_response(
                {"ok": False, "error": "could not read synthesized audio"}, status=500
            )

    if not data:
        return web.json_response({"ok": False, "error": "empty audio"}, status=502)
    try:
        extension = synth.extension_for(synth_request.mode)
    except Exception:
        extension = "wav" if synth_request.mode == "espeak" else "mp3"
    content_type = "audio/wav" if extension == "wav" else "audio/mpeg"
    return web.Response(
        body=data,
        headers={
            "Content-Type": content_type,
            "X-Cache-Hit": "1" if was_cached else "0",
            "X-File-Ext": extension,
            "Cache-Control": "no-store",
        },
    )


async def handle_settings_get(request: web.Request) -> web.Response:
    """Devolve o diario de configuracoes local (para outro servidor sincronizar)."""
    if not _authorized(request):
        return _unauthorized()
    replica: SettingsReplica = request.app[SETTINGS_KEY]
    try:
        entries = await replica.export()
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Could not read the shared settings replica")
        return web.json_response(
            {"ok": False, "error": "settings store unavailable"},
            status=500,
            headers={"Cache-Control": "no-store"},
        )
    return web.json_response(
        {"ok": True, "origin": replica.origin, "entries": entries},
        headers={"Cache-Control": "no-store"},
    )


async def handle_settings_post(request: web.Request) -> web.Response:
    """Recebe o diario de outro servidor, aplica o que for mais novo e devolve o local."""
    if not _authorized(request):
        return _unauthorized()
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        return web.json_response(
            {"ok": False, "error": "entries must be a list"}, status=400
        )
    entries = payload["entries"]
    if len(entries) > MAX_ENTRIES:
        return web.json_response({"ok": False, "error": "too many entries"}, status=400)
    origin = payload.get("origin")
    if origin is not None and not isinstance(origin, str):
        return web.json_response({"ok": False, "error": "invalid origin"}, status=400)

    replica: SettingsReplica = request.app[SETTINGS_KEY]
    try:
        applied, skipped, current = await replica.merge(entries)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Could not merge the shared settings received from a peer")
        return web.json_response(
            {"ok": False, "error": "settings store unavailable"},
            status=500,
            headers={"Cache-Control": "no-store"},
        )
    if applied:
        sender = (origin or "?").strip()[:60] or "?"
        log.info(
            "Settings replica applied %d change(s) received from '%s' (%d already "
            "up to date or invalid)",
            applied,
            sender,
            skipped,
        )
    return web.json_response(
        {
            "ok": True,
            "origin": replica.origin,
            "applied": applied,
            "skipped": skipped,
            "entries": current,
        },
        headers={"Cache-Control": "no-store"},
    )


def create_worker_app(
    config: Config,
    *,
    synth: Any | None = None,
    catalog: Catalog | None = None,
    name: str | None = None,
    max_body_bytes: int = MAX_BODY_BYTES,
    settings_replica: SettingsReplica | None = None,
) -> web.Application:
    """Monta a aplicacao aiohttp do servidor de TTS (usada tambem nos testes)."""
    if synth is None:
        if catalog is None:
            catalog = Catalog(
                config.data_dir,
                refresh_hours=config.edge_refresh_hours,
                espeak_path=config.espeak_path,
            )
        synth = Synthesizer(config, catalog)
    app = web.Application(
        client_max_size=max(max_body_bytes, SETTINGS_MAX_BODY_BYTES)
    )
    app[CONFIG_KEY] = config
    app[SYNTH_KEY] = synth
    app[NAME_KEY] = (name or worker_name(config))[:60]
    app[STARTED_KEY] = time.monotonic()
    app[SEMAPHORE_KEY] = asyncio.Semaphore(max(1, config.bot_server_concurrency))
    app[SECRET_KEY] = config.bot_server_secret or ""
    app[SETTINGS_KEY] = settings_replica or SettingsReplica(config)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/synth", handle_synth)
    app.router.add_get(SETTINGS_SYNC_PATH, handle_settings_get)
    app.router.add_post(SETTINGS_SYNC_PATH, handle_settings_post)

    if catalog is not None:
        async def _load_catalog(_app: web.Application) -> None:
            await catalog.load()

        async def _close_catalog(_app: web.Application) -> None:
            await catalog.close()

        app.on_startup.append(_load_catalog)
        app.on_cleanup.append(_close_catalog)
    return app


def run_worker(config: Config) -> int:
    """Sobe o servidor HTTP do modo worker (bloqueia ate ser encerrado)."""
    logger = logging.getLogger("ttsbot.worker")
    if not config.bot_server_secret:
        logger.error(
            "BOT_SERVER_SECRET is missing or shorter than 16 characters; worker mode "
            "needs the same secret as the main bot."
        )
        return 1
    config.ensure_dirs()
    catalog = Catalog(
        config.data_dir,
        refresh_hours=config.edge_refresh_hours,
        espeak_path=config.espeak_path,
    )
    synth = Synthesizer(config, catalog)
    synth.cleanup_tmp()
    name = worker_name(config)
    app = create_worker_app(config, synth=synth, catalog=catalog, name=name)
    logger.info(
        "Legere Bot worker server '%s' listening on http://%s:%s (GET /health, POST /synth)",
        name,
        config.bot_server_host,
        config.bot_server_port,
    )
    web.run_app(
        app,
        host=config.bot_server_host,
        port=config.bot_server_port,
        print=None,
    )
    return 0
