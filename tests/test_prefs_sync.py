"""Tests for the site -> bot voice preference sync (ttsbot/prefs_sync.py)."""

from __future__ import annotations

import asyncio
import logging

import aiohttp
import pytest

import ttsbot.prefs_sync as prefs_sync_module
from ttsbot.config import Config
from ttsbot.prefs_sync import META_KEY, PreferencesSync

SECRET = "bot-secret-1234567890"
AUTH_URL = "https://auth.example.test"


class FakeResponse:
    def __init__(self, status: int = 200, payload=None, json_error: Exception | None = None):
        self.status = status
        self._payload = payload
        self._json_error = json_error

    async def json(self, content_type=None):
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[dict] = []
        self.closed = False

    def get(self, url, *, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "timeout": timeout})
        result = self.handler(url, headers)
        if isinstance(result, Exception):
            raise result
        return result

    async def close(self):
        self.closed = True


class FakeBot:
    def __init__(self, config, db, catalog, session=None):
        self.config = config
        self.db = db
        self.catalog = catalog
        self.session = session


def make_config(tmp_path, **overrides) -> Config:
    base = dict(
        token="test-token",
        data_dir=tmp_path / "data",
        edge_refresh_hours=0.0,
        auth_server_url=AUTH_URL,
        bot_sync_secret=SECRET,
        auth_sync_interval_seconds=20.0,
    )
    base.update(overrides)
    return Config(**base)


def prefs_response(preferences, revision):
    return {"ok": True, "revision": revision, "preferences": preferences}


def make_entry(user_id="1001", rev=1, mode=None, presets=None, **extra):
    data = {
        "userId": user_id,
        "rev": rev,
        "updatedAt": "2026-01-01T00:00:00.000Z",
        "mode": mode,
        "presets": presets if presets is not None else {},
    }
    data.update(extra)
    return data


def warning_records(caplog):
    return [
        record
        for record in caplog.records
        if record.name == "ttsbot.prefs_sync" and record.levelno >= logging.WARNING
    ]


async def test_disabled_without_url_or_secret(tmp_path, db, catalog):
    session = FakeSession(lambda url, headers: FakeResponse(200, prefs_response([], 0)))
    for overrides in (
        {"auth_server_url": None},
        {"auth_server_url": ""},
        {"auth_server_url": "ftp://auth.example.test"},
        {"bot_sync_secret": None},
        {"bot_sync_secret": ""},
    ):
        bot = FakeBot(make_config(tmp_path, **overrides), db, catalog, session)
        sync = PreferencesSync(bot)
        assert sync.enabled is False
        assert await sync.poll_once() is False
        assert session.calls == []


async def test_start_does_nothing_when_disabled(tmp_path, db, catalog):
    bot = FakeBot(make_config(tmp_path, bot_sync_secret=None), db, catalog, None)
    sync = PreferencesSync(bot)
    await sync.start()
    assert sync._task is None
    await sync.stop()


async def test_applies_mode_and_presets_and_advances_cursor(tmp_path, db, catalog):
    payload = prefs_response(
        [
            make_entry(
                "1001",
                mode="edge",
                presets={
                    "edge": {
                        "voice": "pt-BR-FranciscaNeural",
                        "speaking_rate": 1.25,
                        "pitch": 10,
                        "volume": -20,
                    },
                    "gtts": {"voice": None, "speaking_rate": None},
                    "espeak": {"voice": None, "speaking_rate": None},
                },
            ),
            make_entry(
                "2002",
                rev=2,
                mode="gtts",
                presets={"gtts": {"voice": "pt", "speaking_rate": 1.5}},
            ),
        ],
        revision=3,
    )
    session = FakeSession(lambda url, headers: FakeResponse(200, payload))
    bot = FakeBot(make_config(tmp_path, auth_server_url=AUTH_URL + "/"), db, catalog, session)
    sync = PreferencesSync(bot)

    assert await sync.poll_once() is True
    assert len(session.calls) == 1
    call = session.calls[0]
    assert call["url"] == f"{AUTH_URL}/api/bot/preferences?since=0"
    assert call["headers"]["X-Bot-Secret"] == SECRET
    assert call["timeout"].total == 15.0

    assert (await db.get_user(1001)).voice_mode == "edge"
    edge = await db.get_user_voice(1001, "edge")
    assert edge.voice == "pt-BR-FranciscaNeural"
    assert edge.speaking_rate == 1.25
    assert edge.pitch == 10
    assert edge.volume == -20
    # Presets with only nulls do not create rows / change anything.
    gtts_1001 = await db.get_user_voice(1001, "gtts")
    assert (gtts_1001.voice, gtts_1001.speaking_rate) == (None, None)

    assert (await db.get_user(2002)).voice_mode == "gtts"
    gtts = await db.get_user_voice(2002, "gtts")
    assert gtts.voice == "pt"
    assert gtts.speaking_rate == 1.5
    assert gtts.pitch is None
    assert (await db.get_user_voice(2002, "edge")).voice is None

    assert await db.get_meta(META_KEY) == "3"

    # Proximo poll usa since=3; resposta sem novidades nao mexe no cursor.
    session.handler = lambda url, headers: FakeResponse(200, prefs_response([], 3))
    assert await sync.poll_once() is True
    assert session.calls[1]["url"] == f"{AUTH_URL}/api/bot/preferences?since=3"
    assert await db.get_meta(META_KEY) == "3"


async def test_reset_fields_and_mode_and_alias_resolution(tmp_path, db, catalog):
    await db.update_user(1001, voice_mode="edge")
    await db.update_user_voice(
        1001, "edge", voice="en-US-AriaNeural", speaking_rate=2.0, pitch=5, volume=30
    )
    await db.update_user_voice(1001, "gtts", voice="en", speaking_rate=1.0)
    await db.update_user_voice(1001, "espeak", voice="en", speaking_rate=120.0)

    payload = prefs_response(
        [
            make_entry(
                "1001",
                mode=None,
                presets={
                    "edge": {"voice": None, "pitch": None, "volume": ""},
                    "gtts": {"voice": "pt-br"},
                    "espeak": {"speaking_rate": 150},
                },
            )
        ],
        revision=1,
    )
    session = FakeSession(lambda url, headers: FakeResponse(200, payload))
    bot = FakeBot(make_config(tmp_path), db, catalog, session)
    sync = PreferencesSync(bot)

    assert await sync.poll_once() is True

    assert (await db.get_user(1001)).voice_mode is None
    edge = await db.get_user_voice(1001, "edge")
    assert edge.voice is None
    assert edge.speaking_rate == 2.0  # absent field = keep
    assert edge.pitch is None
    assert edge.volume is None
    gtts = await db.get_user_voice(1001, "gtts")
    assert gtts.voice == "pt"  # alias resolved to canonical gTTS code
    assert gtts.speaking_rate == 1.0
    espeak = await db.get_user_voice(1001, "espeak")
    assert espeak.voice == "en"
    assert espeak.speaking_rate == 150.0


async def test_skips_invalid_fields_and_entries_but_advances_cursor(tmp_path, db, catalog):
    await db.update_user(1001, voice_mode="gtts")
    payload = prefs_response(
        [
            make_entry(
                "1001",
                mode="bogus",
                presets={
                    "edge": {
                        "voice": "voz que nao existe xyz",
                        "speaking_rate": 9.0,
                        "pitch": 100,
                        "volume": -500,
                    },
                    "gtts": {"speaking_rate": "fast", "voice": 123},
                    "espeak": {"speaking_rate": 150},
                },
            ),
            make_entry("abc"),
            make_entry("3003", presets="nao-e-dict"),
            "nao-e-dict",
            make_entry(
                "4004",
                mode="espeak",
                presets={
                    "edge": {"pitch": True, "volume": 10.5},
                    "gtts": {"speaking_rate": 1.0},
                },
            ),
            make_entry(
                "5005",
                presets={"edge": {"speaking_rate": 0.25, "pitch": -50, "volume": 100}},
            ),
            make_entry(
                "6006",
                presets={"edge": {"voice": "pt-BR-FranciscaNeural", "pitch": 999}},
            ),
        ],
        revision=9,
    )
    session = FakeSession(lambda url, headers: FakeResponse(200, payload))
    bot = FakeBot(make_config(tmp_path), db, catalog, session)
    sync = PreferencesSync(bot)

    assert await sync.poll_once() is True
    assert await db.get_meta(META_KEY) == "9"

    # Invalid mode and fields are skipped (no reset, no out-of-range value).
    assert (await db.get_user(1001)).voice_mode == "gtts"
    edge = await db.get_user_voice(1001, "edge")
    assert (edge.voice, edge.speaking_rate, edge.pitch, edge.volume) == (None, None, None, None)
    gtts = await db.get_user_voice(1001, "gtts")
    assert (gtts.voice, gtts.speaking_rate) == (None, None)
    espeak = await db.get_user_voice(1001, "espeak")
    assert espeak.speaking_rate == 150.0

    # Booleans/floats where ints are required are rejected; gtts preset still applies.
    assert (await db.get_user(4004)).voice_mode == "espeak"
    edge_4004 = await db.get_user_voice(4004, "edge")
    assert (edge_4004.pitch, edge_4004.volume) == (None, None)
    assert (await db.get_user_voice(4004, "gtts")).speaking_rate == 1.0

    # Boundary values are accepted.
    edge_5005 = await db.get_user_voice(5005, "edge")
    assert (edge_5005.speaking_rate, edge_5005.pitch, edge_5005.volume) == (0.25, -50, 100)

    # Valid field applied even when a sibling field is invalid.
    edge_6006 = await db.get_user_voice(6006, "edge")
    assert edge_6006.voice == "pt-BR-FranciscaNeural"
    assert edge_6006.pitch is None

    # Invalid entries never create users.
    assert await db.get_meta("prefs_sync_revision") == "9"


async def test_errors_do_not_advance_cursor_and_warnings_are_throttled(
    tmp_path, db, catalog, caplog
):
    caplog.set_level(logging.WARNING, logger="ttsbot.prefs_sync")
    await db.set_meta(META_KEY, "4")

    responses = [
        aiohttp.ClientError("boom"),
        FakeResponse(500, {"ok": False}),
        FakeResponse(401, {"ok": False}),
        FakeResponse(200, json_error=ValueError("bad json")),
        FakeResponse(200, {"ok": False, "revision": 5, "preferences": []}),
        FakeResponse(200, {"ok": True, "revision": "5", "preferences": []}),
        FakeResponse(200, {"ok": True, "revision": -1, "preferences": []}),
        FakeResponse(200, {"ok": True, "revision": 5, "preferences": {}}),
        FakeResponse(200, ["nao", "e", "dict"]),
    ]
    index = {"i": 0}

    def handler(url, headers):
        item = responses[index["i"]]
        index["i"] += 1
        return item

    session = FakeSession(handler)
    bot = FakeBot(make_config(tmp_path), db, catalog, session)
    sync = PreferencesSync(bot)

    for _ in responses:
        assert await sync.poll_once() is False
        assert await db.get_meta(META_KEY) == "4"

    assert index["i"] == len(responses)
    assert len(session.calls) == len(responses)
    assert len(warning_records(caplog)) == 1  # all failures inside the throttle window

    # After the throttle window a new warning is logged.
    assert sync._last_warning_at is not None
    sync._last_warning_at -= sync.warn_interval + 1
    session.handler = lambda url, headers: FakeResponse(503, {"ok": False})
    assert await sync.poll_once() is False
    assert len(warning_records(caplog)) == 2

    # A successful poll advances the cursor and resets nothing else.
    session.handler = lambda url, headers: FakeResponse(200, prefs_response([], 5))
    assert await sync.poll_once() is True
    assert await db.get_meta(META_KEY) == "5"
    assert len(warning_records(caplog)) == 2


async def test_cursor_edge_cases_and_server_reset(tmp_path, db, catalog):
    session = FakeSession(lambda url, headers: FakeResponse(200, prefs_response([], 2)))
    bot = FakeBot(make_config(tmp_path), db, catalog, session)
    sync = PreferencesSync(bot)

    # Cursor inexistente/ invalido/ negativo conta como 0.
    for raw, expected in (("garbage", 0), ("-5", 0), ("0", 0)):
        await db.set_meta(META_KEY, raw)
        session.calls.clear()
        assert await sync.poll_once() is True
        assert session.calls[0]["url"].endswith(f"?since={expected}")

    # Servidor "resetado": revisao menor que o cursor volta o cursor para tras.
    await db.set_meta(META_KEY, "10")
    session.calls.clear()
    assert await sync.poll_once() is True
    assert session.calls[0]["url"].endswith("?since=10")
    assert await db.get_meta(META_KEY) == "2"


async def test_start_polls_immediately_and_stops_cleanly(tmp_path, db, catalog):
    payload = prefs_response(
        [make_entry("1001", mode="edge", presets={"edge": {"voice": "pt-BR-AntonioNeural"}})],
        revision=1,
    )
    session = FakeSession(lambda url, headers: FakeResponse(200, payload))
    bot = FakeBot(make_config(tmp_path, auth_sync_interval_seconds=5.0), db, catalog, session)
    sync = PreferencesSync(bot)

    await sync.start()
    assert sync._task is not None
    assert sync._task.get_name() == "legere-prefs-sync"
    await asyncio.sleep(0.05)
    assert len(session.calls) == 1
    assert await db.get_meta(META_KEY) == "1"
    assert (await db.get_user_voice(1001, "edge")).voice == "pt-BR-AntonioNeural"
    assert sync._task is not None and not sync._task.done()

    # Chamar start de novo nao cria outra task.
    await sync.start()
    await asyncio.sleep(0.05)
    assert len(session.calls) == 1

    await sync.stop()
    assert sync._task is None
    await sync.stop()  # idempotente


async def test_uses_temporary_session_when_bot_session_is_missing_or_closed(
    tmp_path, db, catalog, monkeypatch
):
    created: list[FakeSession] = []
    payload = prefs_response([], 0)

    def factory(*args, **kwargs):
        session = FakeSession(lambda url, headers: FakeResponse(200, payload))
        session.factory_kwargs = kwargs
        created.append(session)
        return session

    monkeypatch.setattr(prefs_sync_module.aiohttp, "ClientSession", factory)

    # Sem sessao no bot: cria e fecha uma temporaria.
    bot = FakeBot(make_config(tmp_path), db, catalog, None)
    sync = PreferencesSync(bot)
    assert await sync.poll_once() is True
    assert len(created) == 1
    assert created[0].closed is True
    assert "timeout" in created[0].factory_kwargs

    # Sessao do bot fechada: tambem cria e fecha uma temporaria.
    closed_session = FakeSession(lambda url, headers: FakeResponse(200, payload))
    closed_session.closed = True
    bot.session = closed_session
    assert await sync.poll_once() is True
    assert len(created) == 2
    assert created[1].closed is True
    assert closed_session.calls == []

    # Sessao do bot aberta: e reutilizada e nao e fechada.
    open_session = FakeSession(lambda url, headers: FakeResponse(200, payload))
    bot.session = open_session
    assert await sync.poll_once() is True
    assert len(created) == 2
    assert open_session.closed is False
    assert len(open_session.calls) == 1


def test_config_from_env_preferences(tmp_path, monkeypatch):
    for name in ("AUTH_SERVER_URL", "BOT_SYNC_SECRET", "AUTH_SYNC_INTERVAL_SECONDS"):
        monkeypatch.delenv(name, raising=False)

    cfg = Config.from_env(base_dir=tmp_path, load_dotenv_file=False)
    assert cfg.auth_server_url is None
    assert cfg.bot_sync_secret is None
    assert cfg.auth_sync_interval_seconds == 20.0

    monkeypatch.setenv("AUTH_SERVER_URL", "  https://legere-auth.wispbyte.app/  ")
    monkeypatch.setenv("BOT_SYNC_SECRET", "s" * 16)
    monkeypatch.setenv("AUTH_SYNC_INTERVAL_SECONDS", "30")
    cfg = Config.from_env(base_dir=tmp_path, load_dotenv_file=False)
    assert cfg.auth_server_url == "https://legere-auth.wispbyte.app"
    assert cfg.bot_sync_secret == "s" * 16
    assert cfg.auth_sync_interval_seconds == 30.0

    # Segredo curto demais e tratado como desativado.
    monkeypatch.setenv("BOT_SYNC_SECRET", "curto")
    assert Config.from_env(base_dir=tmp_path, load_dotenv_file=False).bot_sync_secret is None

    # Intervalo e limitado a 5..3600 e valores invalidos usam o padrao.
    for raw, expected in (("1", 5.0), ("99999", 3600.0), ("abc", 20.0), ("nan", 20.0), ("inf", 20.0)):
        monkeypatch.setenv("AUTH_SYNC_INTERVAL_SECONDS", raw)
        cfg = Config.from_env(base_dir=tmp_path, load_dotenv_file=False)
        assert cfg.auth_sync_interval_seconds == expected, raw
