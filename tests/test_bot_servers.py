"""Tests for the bot server pool (worker HTTP server, ping/failover/selection)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import discord
import pytest
from aiohttp.test_utils import TestServer

from ttsbot.bot_core import TTSBot
from ttsbot.cogs.servers import (
    AUTO_OPTION_VALUE,
    NODE_OPTION_PREFIX,
    ServerSelectView,
    build_select_options,
    build_server_embed,
    status_text,
)
from ttsbot.config import (
    MAX_BOT_SERVERS,
    Config,
    normalize_bot_server_url,
    parse_bot_servers,
)
from ttsbot.constants import BOT_SERVER_SECRET_HEADER
from ttsbot.database import Database
from ttsbot.server_pool import (
    META_MODE_KEY,
    META_PINNED_KEY,
    SELECTION_AUTO,
    SELECTION_MANUAL,
    SYNTH_FAILURE_COOLDOWN_SECONDS,
    ServerPool,
)
from ttsbot.tts.engines import Synthesizer, SynthRequest, TTSEngineError
from ttsbot.worker_server import (
    MAX_SYNTH_TEXT_CHARS,
    create_worker_app,
    parse_synth_payload,
)

SECRET = "server-pool-secret-123456"
WRONG_SECRET = "another-secret-0000000000"

ALPHA = "http://alpha.test"
BETA = "http://beta.test"
GAMMA = "http://gamma.test"


# --------------------------------------------------------------------- helpers
class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeHTTPResponse:
    def __init__(
        self,
        status: int = 200,
        *,
        payload: Any = None,
        body: bytes = b"",
        text_body: str = "",
        json_error: Exception | None = None,
    ):
        self.status = status
        self._payload = payload
        self._body = body
        self._text_body = text_body
        self._json_error = json_error

    async def json(self, content_type: str | None = None) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    async def read(self) -> bytes:
        return self._body

    async def text(self) -> str:
        if self._text_body:
            return self._text_body
        if self._payload is not None:
            return json.dumps(self._payload)
        return ""

    async def __aenter__(self) -> "FakeHTTPResponse":
        return self

    async def __aexit__(self, *exc_info: Any) -> bool:
        return False


class FakeSession:
    """Minimal aiohttp.ClientSession stand-in for pool tests."""

    def __init__(self, *, get_handler=None, post_handler=None):
        self.get_handler = get_handler
        self.post_handler = post_handler
        self.get_calls: list[dict[str, Any]] = []
        self.post_calls: list[dict[str, Any]] = []
        self.closed = False

    @staticmethod
    def _resolve(result: Any) -> Any:
        if isinstance(result, BaseException):
            raise result
        return result

    def get(self, url: str, *, headers=None, timeout=None, **kwargs: Any):
        self.get_calls.append({"url": url, "headers": headers, "timeout": timeout})
        if self.get_handler is None:
            return FakeHTTPResponse(404)
        return self._resolve(self.get_handler(url, headers, timeout))

    def post(self, url: str, *, json=None, headers=None, timeout=None, **kwargs: Any):
        self.post_calls.append(
            {"url": url, "payload": json, "headers": headers, "timeout": timeout}
        )
        if self.post_handler is None:
            return FakeHTTPResponse(404)
        return self._resolve(self.post_handler(url, json, headers, timeout))

    async def close(self) -> None:
        self.closed = True


class StubSynth(Synthesizer):
    """Synthesizer with local engines replaced by deterministic bytes."""

    def __init__(self, config: Config, *, fail: bool = False):
        super().__init__(config, SimpleNamespace())
        self.synth_calls = 0
        self.fail = fail

    async def _synth_edge(self, request: SynthRequest, out_path) -> None:
        if self.fail:
            raise TTSEngineError("local engine failed")
        self.synth_calls += 1
        out_path.write_bytes(b"LOCAL:" + request.text.encode("utf-8"))

    def _synth_gtts_sync(self, request: SynthRequest, out_path) -> None:
        if self.fail:
            raise TTSEngineError("local engine failed")
        self.synth_calls += 1
        out_path.write_bytes(b"LOCAL:" + request.text.encode("utf-8"))

    async def _synth_espeak(self, request: SynthRequest, out_path) -> None:
        if self.fail:
            raise TTSEngineError("local engine failed")
        self.synth_calls += 1
        out_path.write_bytes(b"WAV:" + request.text.encode("utf-8"))


def make_config(tmp_path, **overrides: Any) -> Config:
    base: dict[str, Any] = dict(
        token="test-token",
        data_dir=tmp_path / "data",
        edge_refresh_hours=0.0,
        bot_servers=(("alpha", ALPHA), ("beta", BETA)),
        bot_server_secret=SECRET,
    )
    base.update(overrides)
    cfg = Config(**base)
    cfg.ensure_dirs()
    return cfg


def make_bot(config: Config, session: Any = None, db: Any = None):
    return SimpleNamespace(config=config, synth=StubSynth(config), session=session, db=db)


def make_health_handler(
    clock: FakeClock,
    latencies: dict[str, float],
    *,
    down: tuple[str, ...] = (),
    unauthorized: tuple[str, ...] = (),
    error: dict[str, int] | None = None,
):
    error = error or {}

    def handler(url: str, headers: dict[str, str], timeout: Any):
        assert headers[BOT_SERVER_SECRET_HEADER] == SECRET
        for base, ms in latencies.items():
            name = (urlsplit(base).hostname or base).split(".")[0]
            if url != f"{base}/health":
                continue
            if name in down:
                raise aiohttp.ClientConnectionError("connection refused")
            if name in unauthorized:
                return FakeHTTPResponse(401, payload={"ok": False, "error": "unauthorized"})
            if name in error:
                return FakeHTTPResponse(error[name], payload={"ok": False})
            clock.advance(ms / 1000.0)
            return FakeHTTPResponse(
                200, payload={"ok": True, "service": "legere-tts-server", "name": name}
            )
        return FakeHTTPResponse(404)

    return handler


def make_synth_handler(
    *,
    fail: tuple[str, ...] = (),
    error: tuple[str, ...] = (),
    down: tuple[str, ...] = (),
):
    fail_set = set(fail)
    error_set = set(error)
    down_set = set(down)

    def handler(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: Any):
        if headers[BOT_SERVER_SECRET_HEADER] != SECRET:
            return FakeHTTPResponse(401, text_body='{"ok": false, "error": "unauthorized"}')
        base = url[: -len("/synth")]
        if base in down_set:
            raise aiohttp.ClientConnectionError("connection reset")
        if base in fail_set:
            return FakeHTTPResponse(500, text_body='{"ok": false, "error": "tts failed"}')
        if base in error_set:
            return FakeHTTPResponse(200, body=b"")
        return FakeHTTPResponse(200, body=b"FROM:" + base.encode() + b":" + payload["text"].encode())

    return handler


def synth_request(text: str = "hello", mode: str = "edge", voice: str = "en-US-AriaNeural"):
    return SynthRequest(text=text, mode=mode, voice=voice)


# --------------------------------------------------------------- config parsing
def test_normalize_bot_server_url_variants():
    assert normalize_bot_server_url("HTTPS://Example.COM:443/") == "https://example.com"
    assert normalize_bot_server_url("http://example.com:80/path/") == "http://example.com/path"
    assert normalize_bot_server_url("example.com:8443/api/") == "https://example.com:8443/api"
    assert normalize_bot_server_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert normalize_bot_server_url("") is None
    assert normalize_bot_server_url("ftp://example.com") is None
    assert normalize_bot_server_url("https://") is None
    assert normalize_bot_server_url("http://user:pass@example.com") is None
    assert normalize_bot_server_url("http://example.com:99999") is None
    assert normalize_bot_server_url("https://exa mple.com") is None


def test_parse_bot_servers_formats_names_dedupes_and_caps():
    raw = (
        "alpha=https://alpha.example.com/, https://beta.example.com/path/; "
        "beta2=beta.example.com\nhttp://127.0.0.1:8080, "
        "dupe=https://alpha.example.com, bad=ftp://nope, empty=, "
        "=https://noname.example.com, https://beta.example.com/path"
    )
    parsed = parse_bot_servers(raw)
    assert parsed == (
        ("alpha", "https://alpha.example.com"),
        ("beta", "https://beta.example.com/path"),
        ("beta2", "https://beta.example.com"),
        ("127.0.0.1", "http://127.0.0.1:8080"),
        ("noname", "https://noname.example.com"),
    )

    # duplicate names get a numeric suffix so the menu stays readable
    dup_names = parse_bot_servers("same=https://one.example.com,same=https://two.example.com")
    assert [name for name, _url in dup_names] == ["same", "same (2)"]

    many = ",".join(f"https://s{i}.example.com" for i in range(40))
    capped = parse_bot_servers(many)
    assert len(capped) == MAX_BOT_SERVERS == 24
    assert capped[0] == ("s0", "https://s0.example.com")


@pytest.fixture
def bot_server_env(monkeypatch):
    for key in (
        "BOT_SERVERS",
        "BOT_SERVER_SECRET",
        "BOT_SERVER_MODE",
        "BOT_SERVER_NAME",
        "BOT_SERVER_HOST",
        "BOT_SERVER_PORT",
        "SERVER_PORT",
        "PORT",
        "BOT_SERVER_CONCURRENCY",
        "BOT_SERVER_PING_INTERVAL_SECONDS",
        "BOT_SERVER_PING_TIMEOUT_SECONDS",
        "BOT_SERVER_SYNTH_TIMEOUT_SECONDS",
        "BOT_SETTINGS_SYNC_INTERVAL_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def test_config_from_env_bot_servers_worker_mode_and_limits(tmp_path, bot_server_env):
    bot_server_env.setenv(
        "BOT_SERVERS", "one=https://one.wispbyte.app,two=https://two.wispbyte.app/"
    )
    bot_server_env.setenv("BOT_SERVER_SECRET", SECRET)
    bot_server_env.setenv("BOT_SERVER_MODE", "worker")
    bot_server_env.setenv("BOT_SERVER_NAME", "worker-one")
    bot_server_env.setenv("BOT_SERVER_HOST", "127.0.0.1")
    bot_server_env.setenv("SERVER_PORT", "17530")
    bot_server_env.setenv("BOT_SERVER_CONCURRENCY", "99")
    bot_server_env.setenv("BOT_SERVER_PING_INTERVAL_SECONDS", "1")
    bot_server_env.setenv("BOT_SERVER_PING_TIMEOUT_SECONDS", "999")
    bot_server_env.setenv("BOT_SERVER_SYNTH_TIMEOUT_SECONDS", "1")

    cfg = Config.from_env(base_dir=tmp_path, load_dotenv_file=False)

    assert cfg.is_worker and cfg.bot_server_mode == "worker"
    assert cfg.bot_server_name == "worker-one"
    assert cfg.bot_server_host == "127.0.0.1"
    assert cfg.bot_server_port == 17530  # SERVER_PORT (Pterodactyl/Wispbyte)
    assert cfg.bot_server_secret == SECRET
    assert cfg.bot_servers == (
        ("one", "https://one.wispbyte.app"),
        ("two", "https://two.wispbyte.app"),
    )
    assert cfg.bot_server_pool_enabled
    assert cfg.bot_server_concurrency == 16
    assert cfg.bot_server_ping_interval_seconds == 5.0
    assert cfg.bot_server_ping_timeout_seconds == 60.0
    assert cfg.bot_server_synth_timeout_seconds == 5.0


def test_config_from_env_defaults_and_port_precedence(tmp_path, bot_server_env):
    default = Config.from_env(base_dir=tmp_path, load_dotenv_file=False)
    assert default.bot_server_mode == "bot" and not default.is_worker
    assert default.bot_server_port == 8080
    assert default.bot_servers == ()
    assert default.bot_server_secret is None
    assert not default.bot_server_pool_enabled
    assert default.bot_server_ping_interval_seconds == 15.0
    assert default.bot_server_ping_timeout_seconds == 3.0
    assert default.bot_server_synth_timeout_seconds == 45.0
    assert default.bot_server_concurrency == 2

    bot_server_env.setenv("PORT", "9000")
    assert Config.from_env(base_dir=tmp_path, load_dotenv_file=False).bot_server_port == 9000

    bot_server_env.setenv("BOT_SERVER_PORT", "not-a-port")
    bot_server_env.setenv("SERVER_PORT", "17529")
    assert Config.from_env(base_dir=tmp_path, load_dotenv_file=False).bot_server_port == 17529

    bot_server_env.setenv("BOT_SERVER_PORT", "12345")
    assert Config.from_env(base_dir=tmp_path, load_dotenv_file=False).bot_server_port == 12345

    # short secrets are ignored (sync/pool disabled) and node mode alias works
    bot_server_env.setenv("BOT_SERVER_SECRET", "too-short")
    bot_server_env.setenv("BOT_SERVER_MODE", "node")
    bot_server_env.setenv("BOT_SERVERS", "https://one.wispbyte.app")
    cfg = Config.from_env(base_dir=tmp_path, load_dotenv_file=False)
    assert cfg.bot_server_secret is None
    assert not cfg.bot_server_pool_enabled
    assert cfg.is_worker


# ------------------------------------------------------------------ worker HTTP
async def _start_worker(tmp_path, **overrides):
    cfg = make_config(
        tmp_path,
        bot_servers=(),
        bot_server_name="worker-one",
        bot_server_secret=SECRET,
        **overrides,
    )
    synth = StubSynth(cfg)
    app = create_worker_app(cfg, synth=synth, name="worker-one")
    server = TestServer(app)
    await server.start_server()
    return cfg, synth, server


def test_parse_synth_payload_validates_and_clamps():
    req = parse_synth_payload(
        {
            "text": "hello",
            "mode": "edge",
            "voice": " en-US-AriaNeural ",
            "rate": 999,
            "pitch": 999,
            "volume": -999,
        }
    )
    assert req == SynthRequest(
        text="hello",
        mode="edge",
        voice="en-US-AriaNeural",
        rate=10.0,
        pitch=50,
        volume=-90,
    )
    defaults = parse_synth_payload({"text": "hi", "mode": "gtts", "voice": "en"})
    assert defaults.rate == 1.0 and defaults.pitch == 0 and defaults.volume == 0

    for bad in (
        None,
        [],
        {},
        {"text": "   ", "mode": "edge", "voice": "en"},
        {"text": "x" * (MAX_SYNTH_TEXT_CHARS + 1), "mode": "edge", "voice": "en"},
        {"text": "hi", "mode": "polly", "voice": "en"},
        {"text": "hi", "mode": "edge", "voice": ""},
        {"text": "hi", "mode": "edge", "voice": "en", "rate": "fast"},
        {"text": "hi", "mode": "edge", "voice": "en", "rate": float("nan")},
        {"text": "hi", "mode": "edge", "voice": "en", "rate": True},
        {"text": "hi", "mode": "edge", "voice": "en", "pitch": 1.5},
        {"text": "hi", "mode": "edge", "voice": "en", "volume": "loud"},
    ):
        with pytest.raises(ValueError):
            parse_synth_payload(bad)


async def test_worker_health_and_synth_endpoints_require_secret_and_cache(tmp_path):
    cfg, synth, server = await _start_worker(tmp_path)
    base = str(server.make_url("/")).rstrip("/")
    headers = {BOT_SERVER_SECRET_HEADER: SECRET}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{base}/health") as resp:
                assert resp.status == 401
                assert (await resp.json())["error"] == "unauthorized"
            async with session.get(
                f"{base}/health", headers={BOT_SERVER_SECRET_HEADER: WRONG_SECRET}
            ) as resp:
                assert resp.status == 401
            async with session.get(f"{base}/health", headers=headers) as resp:
                assert resp.status == 200
                payload = await resp.json()
                assert payload["ok"] is True
                assert payload["service"] == "legere-tts-server"
                assert payload["protocol"] == 1
                assert payload["name"] == "worker-one"
                assert payload["uptime_seconds"] >= 0

            body = {
                "text": "hello worker",
                "mode": "edge",
                "voice": "en-US-AriaNeural",
                "rate": 1.0,
                "pitch": 0,
                "volume": 0,
            }
            async with session.post(f"{base}/synth", json=body) as resp:
                assert resp.status == 401
            async with session.post(
                f"{base}/synth",
                data="{not json",
                headers={**headers, "Content-Type": "application/json"},
            ) as resp:
                assert resp.status == 400
                assert (await resp.json())["ok"] is False
            async with session.post(
                f"{base}/synth", json={**body, "mode": "bogus"}, headers=headers
            ) as resp:
                assert resp.status == 400

            async with session.post(f"{base}/synth", json=body, headers=headers) as resp:
                assert resp.status == 200
                assert resp.headers["Content-Type"].startswith("audio/mpeg")
                assert resp.headers["X-Cache-Hit"] == "0"
                assert resp.headers["X-File-Ext"] == "mp3"
                assert await resp.read() == b"LOCAL:hello worker"
            assert synth.synth_calls == 1

            async with session.post(f"{base}/synth", json=body, headers=headers) as resp:
                assert resp.status == 200
                assert resp.headers["X-Cache-Hit"] == "1"
                assert await resp.read() == b"LOCAL:hello worker"
            assert synth.synth_calls == 1  # veio do cache do worker

            wav_body = {**body, "text": "espeak test", "mode": "espeak", "voice": "en"}
            async with session.post(f"{base}/synth", json=wav_body, headers=headers) as resp:
                assert resp.status == 200
                assert resp.headers["Content-Type"].startswith("audio/wav")
                assert resp.headers["X-File-Ext"] == "wav"
                assert await resp.read() == b"WAV:espeak test"

            synth.fail = True
            fail_body = {**body, "text": "will fail"}
            async with session.post(f"{base}/synth", json=fail_body, headers=headers) as resp:
                assert resp.status == 502
                error = await resp.json()
                assert error["ok"] is False
                assert "local engine failed" in error["error"]
    finally:
        await server.close()


# -------------------------------------------------------------- pool: pinging
async def test_ping_all_measures_ping_and_marks_offline(tmp_path):
    clock = FakeClock()
    config = make_config(
        tmp_path,
        bot_servers=(("alpha", ALPHA), ("beta", BETA), ("gamma", GAMMA)),
    )
    session = FakeSession(
        get_handler=make_health_handler(
            clock,
            {ALPHA: 40.0, BETA: 10.0, GAMMA: 25.0},
            down=("gamma",),
        )
    )
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)

    await pool.ping_all()

    assert [node.status for node in pool.nodes] == ["online", "online", "offline"]
    alpha, beta, gamma = pool.nodes
    assert alpha.ping_ms == 40.0 and beta.ping_ms == 10.0
    assert gamma.ping_ms is None and "connection refused" in gamma.last_error
    assert (alpha.reported_name, beta.reported_name) == ("alpha", "beta")
    assert pool.best_online() is beta
    assert pool.active_node() is beta and pool.mode == SELECTION_AUTO
    assert len(session.get_calls) == 3
    call = session.get_calls[0]
    assert call["headers"][BOT_SERVER_SECRET_HEADER] == SECRET
    assert call["timeout"].total == pytest.approx(3.0)


async def test_ping_all_marks_unauthorized_error_timeout_and_recovers(tmp_path, caplog):
    clock = FakeClock()
    config = make_config(
        tmp_path,
        bot_servers=(("alpha", ALPHA), ("beta", BETA), ("gamma", GAMMA)),
    )
    state = {"mode": "initial"}

    def handler(url: str, headers: dict[str, str], timeout: Any):
        if state["mode"] == "initial":
            if url.startswith(ALPHA):
                return FakeHTTPResponse(401, payload={"ok": False})
            if url.startswith(BETA):
                return FakeHTTPResponse(503, payload={"ok": False})
            raise asyncio.TimeoutError()
        clock.advance(0.015)
        return FakeHTTPResponse(200, payload={"ok": True, "name": "all-good"})

    bot = make_bot(config, session=FakeSession(get_handler=handler))
    pool = ServerPool(bot, clock=clock)

    with caplog.at_level("WARNING", logger="ttsbot.server_pool"):
        await pool.ping_all()

    alpha, beta, gamma = pool.nodes
    assert alpha.status == "unauthorized"
    assert alpha.last_error == "unauthorized (check BOT_SERVER_SECRET)"
    assert beta.status == "error" and beta.last_error == "HTTP 503 from /health"
    assert gamma.status == "offline" and gamma.last_error == "timeout"
    assert pool.best_online() is None
    assert any("unavailable" in record.getMessage() for record in caplog.records)

    state["mode"] = "recovered"
    await pool.ping_all()
    assert all(node.status == "online" for node in pool.nodes)
    assert all(node.ping_ms == pytest.approx(15.0) for node in pool.nodes)
    assert all(node.reported_name == "all-good" for node in pool.nodes)


# -------------------------------------------------------------- pool: synthesis
async def test_auto_synthesis_uses_lowest_ping_and_local_cache_fast_path(tmp_path):
    clock = FakeClock()
    config = make_config(
        tmp_path,
        bot_servers=(("alpha", ALPHA), ("beta", BETA), ("gamma", GAMMA)),
    )
    session = FakeSession(
        get_handler=make_health_handler(clock, {ALPHA: 40.0, BETA: 10.0, GAMMA: 25.0}),
        post_handler=make_synth_handler(),
    )
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    await pool.ping_all()

    request = synth_request("primeira")
    path = await pool.synthesize(request)

    assert path == bot.synth.cache_path_for(request)
    assert path.read_bytes() == b"FROM:http://beta.test:primeira"
    assert [call["url"] for call in session.post_calls] == [f"{BETA}/synth"]
    call = session.post_calls[0]
    assert call["headers"][BOT_SERVER_SECRET_HEADER] == SECRET
    assert call["payload"] == {
        "text": "primeira",
        "mode": "edge",
        "voice": "en-US-AriaNeural",
        "rate": 1.0,
        "pitch": 0,
        "volume": 0,
    }
    assert call["timeout"].total == pytest.approx(45.0)
    assert bot.synth.synth_calls == 0
    beta = pool.node_for_url(BETA)
    assert beta.synth_ok == 1 and beta.synth_failed == 0

    # The next call for the same text uses the local cache written from the server.
    again = await pool.synthesize(request)
    assert again == path
    assert len(session.post_calls) == 1
    assert bot.synth.synth_calls == 0


async def test_failover_when_lowest_ping_server_fails_then_retries_after_cooldown(
    tmp_path, caplog
):
    clock = FakeClock()
    config = make_config(tmp_path)  # alpha + beta
    session = FakeSession(
        get_handler=make_health_handler(clock, {ALPHA: 10.0, BETA: 20.0}),
        post_handler=make_synth_handler(fail=(ALPHA,)),
    )
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    await pool.ping_all()

    alpha, beta = pool.nodes
    assert pool.ordered_candidates()[0] is alpha

    with caplog.at_level("WARNING", logger="ttsbot.server_pool"):
        path = await pool.synthesize(synth_request("one"))

    assert path.read_bytes() == b"FROM:http://beta.test:one"
    assert [call["url"] for call in session.post_calls] == [
        f"{ALPHA}/synth",
        f"{BETA}/synth",
    ]
    assert alpha.synth_failed == 1
    assert "HTTP 500" in alpha.last_synth_error
    assert alpha.cooldown_until == pytest.approx(clock.now + SYNTH_FAILURE_COOLDOWN_SECONDS)
    assert beta.synth_ok == 1 and beta.synth_failed == 0
    assert bot.synth.synth_calls == 0
    assert any("failed TTS synthesis" in record.getMessage() for record in caplog.records)
    # The failed server stays "online" in the health check but is temporarily skipped.
    assert alpha.status == "online" and pool.is_cooling_down(alpha)
    assert pool.active_node() is beta
    assert pool.ordered_candidates()[0] is beta

    # Another message during the cooldown goes straight to the healthy server.
    await pool.synthesize(synth_request("two"))
    assert [call["url"] for call in session.post_calls].count(f"{BETA}/synth") == 2
    assert [call["url"] for call in session.post_calls].count(f"{ALPHA}/synth") == 1

    # After the cooldown the lowest ping server is tried first again.
    clock.advance(SYNTH_FAILURE_COOLDOWN_SECONDS + 1)
    assert pool.ordered_candidates()[0] is alpha

    # Connection errors also trigger failover.
    session.post_handler = make_synth_handler(down=(ALPHA,))
    path = await pool.synthesize(synth_request("three"))
    assert path.read_bytes() == b"FROM:http://beta.test:three"
    assert alpha.synth_failed == 2
    assert "connection reset" in alpha.last_synth_error

    # An empty 200 body is a failure too.
    clock.advance(SYNTH_FAILURE_COOLDOWN_SECONDS + 1)
    session.post_handler = make_synth_handler(error=(ALPHA,))
    path = await pool.synthesize(synth_request("four"))
    assert path.read_bytes() == b"FROM:http://beta.test:four"
    assert "empty audio" in alpha.last_synth_error


async def test_offline_and_unauthorized_servers_are_skipped(tmp_path):
    clock = FakeClock()
    config = make_config(
        tmp_path,
        bot_servers=(("alpha", ALPHA), ("beta", BETA), ("gamma", GAMMA)),
    )
    session = FakeSession(
        get_handler=make_health_handler(
            clock,
            {ALPHA: 5.0, BETA: 6.0, GAMMA: 50.0},
            down=("alpha",),
            unauthorized=("beta",),
        ),
        post_handler=make_synth_handler(),
    )
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    await pool.ping_all()

    assert pool.ordered_candidates() == [pool.node_for_url(GAMMA)]
    path = await pool.synthesize(synth_request("only-gamma"))

    assert path.read_bytes() == b"FROM:http://gamma.test:only-gamma"
    assert [call["url"] for call in session.post_calls] == [f"{GAMMA}/synth"]
    assert bot.synth.synth_calls == 0


async def test_all_servers_failing_falls_back_to_local_and_local_error_propagates(
    tmp_path, caplog
):
    clock = FakeClock()
    config = make_config(tmp_path)
    session = FakeSession(
        get_handler=make_health_handler(clock, {ALPHA: 10.0, BETA: 20.0}),
        post_handler=make_synth_handler(fail=(ALPHA,), down=(BETA,)),
    )
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    await pool.ping_all()

    with caplog.at_level("WARNING", logger="ttsbot.server_pool"):
        path = await pool.synthesize(synth_request("fallback"))

    assert path.read_bytes() == b"LOCAL:fallback"
    assert bot.synth.synth_calls == 1
    assert all(node.synth_failed == 1 for node in pool.nodes)
    assert any("using local TTS fallback" in record.getMessage() for record in caplog.records)

    # When no server is online at all, local synthesis answers immediately.
    session.get_handler = make_health_handler(clock, {ALPHA: 10.0, BETA: 20.0}, down=("alpha", "beta"))
    await pool.ping_all()
    posts_before = len(session.post_calls)
    path = await pool.synthesize(synth_request("offline-local"))
    assert path.read_bytes() == b"LOCAL:offline-local"
    assert len(session.post_calls) == posts_before

    # If the local engine also fails, the error is raised to the caller.
    bot.synth.fail = True
    with pytest.raises(TTSEngineError):
        await pool.synthesize(synth_request("everything-down"))


async def test_manual_pin_persists_fails_over_and_returns_to_auto(tmp_path):
    clock = FakeClock()
    config = make_config(tmp_path)
    db = Database(tmp_path / "pool.db")
    await db.connect()
    try:
        session = FakeSession(
            get_handler=make_health_handler(clock, {ALPHA: 10.0, BETA: 50.0}),
            post_handler=make_synth_handler(),
        )
        bot = make_bot(config, session=session, db=db)
        pool = ServerPool(bot, clock=clock)
        await pool.ping_all()
        assert pool.mode == SELECTION_AUTO
        assert pool.active_node().url == ALPHA

        await pool.set_pinned(BETA)
        assert pool.mode == SELECTION_MANUAL
        assert pool.pinned_url == BETA
        assert pool.active_node().url == BETA
        assert await db.get_meta(META_MODE_KEY) == SELECTION_MANUAL
        assert await db.get_meta(META_PINNED_KEY) == BETA

        # Manual mode sends the audio to the pinned server even if its ping is higher.
        path = await pool.synthesize(synth_request("pinned"))
        assert path.read_bytes() == b"FROM:http://beta.test:pinned"
        assert session.post_calls[-1]["url"] == f"{BETA}/synth"

        # If the pinned server fails, the pool fails over to another server.
        session.post_handler = make_synth_handler(fail=(BETA,))
        path = await pool.synthesize(synth_request("pinned-failover"))
        assert path.read_bytes() == b"FROM:http://alpha.test:pinned-failover"
        tail = [call["url"] for call in session.post_calls[-2:]]
        assert tail == [f"{BETA}/synth", f"{ALPHA}/synth"]
        beta = pool.node_for_url(BETA)
        assert pool.mode == SELECTION_MANUAL and pool.pinned_url == BETA
        assert pool.is_cooling_down(beta)
        assert pool.active_node().url == ALPHA
        embed = build_server_embed(pool)
        assert "Manual" in embed.description and "pinned to **beta**" in embed.description
        assert "failover is active" in embed.description
        assert "Currently using: **alpha**" in embed.description
        beta_field = next(field for field in embed.fields if "beta" in field.name)
        assert "temporarily skipped" in beta_field.value
        assert "HTTP 500" in beta_field.value

        # After the cooldown, health says the pinned server is offline -> failover.
        clock.advance(SYNTH_FAILURE_COOLDOWN_SECONDS + 1)
        session.get_handler = make_health_handler(clock, {ALPHA: 10.0, BETA: 50.0}, down=("beta",))
        await pool.ping_all()
        assert pool.node_for_url(BETA).status == "offline"
        assert pool.active_node().url == ALPHA
        assert pool.ordered_candidates() == [pool.node_for_url(ALPHA)]
        path = await pool.synthesize(synth_request("pinned-offline"))
        assert path.read_bytes() == b"FROM:http://alpha.test:pinned-offline"

        # A new pool instance restores the persisted manual choice.
        session.get_handler = make_health_handler(clock, {ALPHA: 10.0, BETA: 50.0})
        restored = ServerPool(bot, clock=clock)
        await restored.load_selection()
        assert restored.mode == SELECTION_MANUAL and restored.pinned_url == BETA

        # Back to automatic.
        await restored.set_auto()
        assert restored.mode == SELECTION_AUTO and restored.pinned_url is None
        assert await db.get_meta(META_MODE_KEY) == SELECTION_AUTO
        assert await db.get_meta(META_PINNED_KEY) is None
        fresh = ServerPool(bot, clock=clock)
        await fresh.load_selection()
        assert fresh.mode == SELECTION_AUTO and fresh.pinned_url is None

        # Invalid manual choices are rejected; stale pinned URLs fall back to auto.
        with pytest.raises(ValueError):
            await fresh.set_pinned("http://unknown.test")
        await db.set_meta(META_MODE_KEY, SELECTION_MANUAL)
        await db.set_meta(META_PINNED_KEY, "http://removed.test")
        stale = ServerPool(bot, clock=clock)
        await stale.load_selection()
        assert stale.mode == SELECTION_AUTO and stale.pinned_url is None
    finally:
        await db.close()


async def test_disabled_pool_delegates_to_local_and_start_requires_secret(tmp_path, caplog):
    clock = FakeClock()
    session = FakeSession(post_handler=make_synth_handler())

    # No BOT_SERVERS configured.
    config = make_config(tmp_path, bot_servers=())
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    assert not pool.configured and not pool.enabled
    await pool.start()
    assert pool._task is None
    path = await pool.synthesize(synth_request("local-only"))
    assert path.read_bytes() == b"LOCAL:local-only"
    assert bot.synth.synth_calls == 1
    assert session.post_calls == []
    embed = build_server_embed(pool)
    assert "No bot servers are configured" in embed.description

    # BOT_SERVERS set without a valid secret -> disabled with a warning.
    config = make_config(tmp_path, bot_server_secret=None)
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    assert pool.configured and not pool.enabled
    with caplog.at_level("WARNING", logger="ttsbot.server_pool"):
        await pool.start()
    assert any("BOT_SERVER_SECRET" in record.getMessage() for record in caplog.records)
    assert pool._task is None
    path = await pool.synthesize(synth_request("no-secret"))
    assert path.read_bytes() == b"LOCAL:no-secret"
    embed = build_server_embed(pool)
    assert "BOT_SERVER_SECRET" in embed.description and "disabled" in embed.description

    # Valid config: start pings, restores selection, runs the health loop; stop cancels it.
    db = Database(tmp_path / "start.db")
    await db.connect()
    try:
        await db.set_meta(META_MODE_KEY, SELECTION_MANUAL)
        await db.set_meta(META_PINNED_KEY, BETA)
        config = make_config(tmp_path)
        session = FakeSession(
            get_handler=make_health_handler(clock, {ALPHA: 10.0, BETA: 50.0}),
            post_handler=make_synth_handler(),
        )
        bot = make_bot(config, session=session, db=db)
        pool = ServerPool(bot, clock=clock)
        await pool.start()
        assert pool.mode == SELECTION_MANUAL and pool.pinned_url == BETA
        assert len(session.get_calls) == 2
        assert pool._task is not None and not pool._task.done()
        await pool.stop()
        assert pool._task is None
    finally:
        await db.close()


async def test_store_cached_writes_audio_and_cleans_temp_files(tmp_path):
    config = make_config(tmp_path, bot_servers=())
    synth = StubSynth(config)
    request = synth_request("stored")

    assert not synth.is_cached(request)
    path = await synth.store_cached(request, b"CACHED-AUDIO")
    assert path == synth.cache_path_for(request)
    assert synth.is_cached(request)
    assert path.read_bytes() == b"CACHED-AUDIO"
    assert list(synth.tmp_dir.glob("remote-*")) == []

    with pytest.raises(TTSEngineError):
        await synth.store_cached(request, b"")


# ----------------------------------------------------- coordinator <-> worker e2e
async def test_pool_and_real_worker_http_end_to_end(tmp_path):
    cfg = make_config(
        tmp_path,
        bot_servers=(),
        bot_server_name="worker-one",
        bot_server_secret=SECRET,
    )
    synth = StubSynth(cfg)
    worker_app = create_worker_app(cfg, synth=synth, name="worker-one")
    server = TestServer(worker_app)
    await server.start_server()
    try:
        worker_url = str(server.make_url("/")).rstrip("/")
        pool_config = make_config(
            tmp_path / "main",
            bot_servers=(("worker-one", worker_url),),
            bot_server_secret=SECRET,
        )
        async with aiohttp.ClientSession() as client:
            bot = make_bot(pool_config, session=client)
            pool = ServerPool(bot)
            await pool.start()
            try:
                node = pool.nodes[0]
                assert node.status == "online" and node.ping_ms is not None
                assert node.ping_ms >= 0.0 and node.reported_name == "worker-one"
                assert pool.active_node() is node

                request = synth_request("via-http")
                path = await pool.synthesize(request)

                assert path == bot.synth.cache_path_for(request)
                assert path.read_bytes() == b"LOCAL:via-http"
                assert synth.synth_calls == 1
                assert node.synth_ok == 1
                assert bot.synth.synth_calls == 0
                embed = build_server_embed(pool)
                assert "Currently using: **worker-one**" in embed.description
                assert f"`{worker_url}`" in embed.fields[0].value
            finally:
                await pool.stop()

            # Wrong secret -> health marked unauthorized and synthesis uses local TTS.
            bad_config = make_config(
                tmp_path / "bad",
                bot_servers=(("worker-one", worker_url),),
                bot_server_secret=WRONG_SECRET,
            )
            bad_bot = make_bot(bad_config, session=client)
            bad_pool = ServerPool(bad_bot)
            await bad_pool.ping_all()
            assert bad_pool.nodes[0].status == "unauthorized"
            assert bad_pool.active_node() is None
            fallback = await bad_pool.synthesize(synth_request("bad-secret"))
            assert fallback.read_bytes() == b"LOCAL:bad-secret"
            assert bad_bot.synth.synth_calls == 1
            assert "Unauthorized" in status_text(bad_pool.nodes[0])
    finally:
        await server.close()


# -------------------------------------------------------------------- UI/menu
async def _pool_with_status(tmp_path, *, mode=SELECTION_AUTO, pinned=None):
    clock = FakeClock()
    config = make_config(
        tmp_path,
        bot_servers=(("alpha", ALPHA), ("beta", BETA), ("gamma", GAMMA)),
    )
    session = FakeSession(
        get_handler=make_health_handler(
            clock,
            {ALPHA: 42.4, BETA: 7.0, GAMMA: 12.0},
            down=("beta",),
            unauthorized=("gamma",),
        )
    )
    bot = make_bot(config, session=session)
    pool = ServerPool(bot, clock=clock)
    await pool.ping_all()
    if mode == SELECTION_MANUAL and pinned:
        pool.mode = SELECTION_MANUAL
        pool.pinned_url = pinned
    return pool


async def test_build_select_options_lists_auto_and_servers_with_ping(tmp_path):
    pool = await _pool_with_status(tmp_path)
    options = build_select_options(pool)

    assert len(options) == 4  # Automatic + 3 servers
    auto = options[0]
    assert auto.label == "Automatic (lowest ping)"
    assert auto.value == AUTO_OPTION_VALUE and auto.default is True
    assert "lowest ping" in auto.description

    alpha, beta, gamma = options[1:]
    assert alpha.label == "alpha — 42 ms" and alpha.value == f"{NODE_OPTION_PREFIX}0"
    assert alpha.default is False and str(alpha.emoji) == "✅"
    assert "Online — 42 ms" in alpha.description and ALPHA in alpha.description
    assert beta.label == "beta — offline" and str(beta.emoji) == "❌"
    assert gamma.label == "gamma — unauthorized" and str(gamma.emoji) == "🔒"
    assert all(len(option.label) <= 100 for option in options)
    assert all(len(option.description or "") <= 100 for option in options)

    # Manual mode highlights the pinned server and unhighlights Automatic.
    pool.mode = SELECTION_MANUAL
    pool.pinned_url = ALPHA
    manual_options = build_select_options(pool)
    assert manual_options[0].default is False
    assert manual_options[1].default is True
    assert manual_options[2].default is False


async def test_build_select_options_caps_at_25_options(tmp_path):
    clock = FakeClock()
    servers = tuple((f"s{i}", f"http://s{i}.test") for i in range(MAX_BOT_SERVERS))
    config = make_config(tmp_path, bot_servers=servers)
    session = FakeSession(get_handler=lambda url, headers, timeout: FakeHTTPResponse(200, payload={"ok": True}))
    pool = ServerPool(make_bot(config, session=session), clock=clock)
    await pool.ping_all()
    options = build_select_options(pool)
    assert len(options) == 25
    assert options[-1].label == "s23 — 0 ms"


async def test_build_server_embed_shows_modes_pings_and_disabled_states(tmp_path):
    pool = await _pool_with_status(tmp_path)

    embed = build_server_embed(pool)
    assert embed.title == "Bot Servers"
    assert "Selection: **Automatic**" in embed.description
    assert "Currently using: **alpha** (42 ms)" in embed.description
    assert [field.name.split(" ", 1)[1] for field in embed.fields] == [
        "alpha",
        "beta",
        "gamma",
    ]
    alpha_field, beta_field, gamma_field = embed.fields
    assert "Online — 42 ms" in alpha_field.value and ALPHA in alpha_field.value
    assert "Offline — connection refused" in beta_field.value
    assert "Unauthorized — check BOT_SERVER_SECRET" in gamma_field.value
    assert "fails over" in embed.footer.text

    # Manual pinned online server.
    pool.mode = SELECTION_MANUAL
    pool.pinned_url = ALPHA
    manual = build_server_embed(pool)
    assert "Selection: **Manual** — pinned to **alpha**" in manual.description
    assert "Currently using: **alpha** (42 ms)" in manual.description
    assert manual.fields[0].name.endswith("alpha · pinned")
    assert "pinned" not in manual.fields[1].name

    # Pinned server offline -> failover to the best online server.
    pool.pinned_url = BETA
    failover = build_server_embed(pool)
    assert "pinned to **beta**" in failover.description
    assert "currently offline; failover is active" in failover.description
    assert "Currently using: **alpha** (42 ms)" in failover.description
    assert failover.fields[1].name.endswith("beta · pinned")

    # No online server -> local TTS fallback.
    for node in pool.nodes:
        node.status = "offline"
        node.ping_ms = None
    offline = build_server_embed(pool)
    assert "Currently using: **Local TTS** (no bot server is online)" in offline.description


class FakeViewResponse:
    def __init__(self):
        self.edited: dict[str, Any] | None = None
        self.sent: list[tuple[Any, dict[str, Any]]] = []

    async def edit_message(self, **kwargs: Any) -> None:
        self.edited = kwargs

    async def send_message(self, content: Any = None, **kwargs: Any) -> None:
        self.sent.append((content, kwargs))


class FakeInteraction:
    def __init__(self, user_id: int):
        self.user = SimpleNamespace(id=user_id)
        self.response = FakeViewResponse()


class FakeEditableMessage:
    def __init__(self):
        self.edits: list[dict[str, Any]] = []

    async def edit(self, **kwargs: Any) -> None:
        self.edits.append(kwargs)


async def test_server_select_view_checks_author_and_changes_selection(tmp_path):
    db = Database(tmp_path / "view.db")
    await db.connect()
    try:
        pool = await _pool_with_status(tmp_path)
        # Attach a database so the selection is persisted.
        pool.bot.db = db
        await pool.set_pinned(ALPHA)
        pool.mode = SELECTION_AUTO
        pool.pinned_url = None
        await db.set_meta(META_MODE_KEY, SELECTION_AUTO)
        await db.set_meta(META_PINNED_KEY, None)

        view = ServerSelectView(author_id=10, pool=pool)
        assert len(view.children) == 1 and view.select in view.children
        assert view.select.placeholder == "Select a server..."
        assert [opt.value for opt in view.select.options] == [
            "auto",
            f"{NODE_OPTION_PREFIX}0",
            f"{NODE_OPTION_PREFIX}1",
            f"{NODE_OPTION_PREFIX}2",
        ]

        other = FakeInteraction(user_id=99)
        assert await view.interaction_check(other) is False
        assert other.response.sent and "not for you" in other.response.sent[0][0]

        author = FakeInteraction(user_id=10)
        assert await view.interaction_check(author) is True

        # Choose a server manually (beta = node:1).
        view.select._values = [f"{NODE_OPTION_PREFIX}1"]
        await view._on_select(author)
        assert pool.mode == SELECTION_MANUAL and pool.pinned_url == BETA
        assert await db.get_meta(META_MODE_KEY) == SELECTION_MANUAL
        assert await db.get_meta(META_PINNED_KEY) == BETA
        assert author.response.edited is not None
        edited_embed = author.response.edited["embed"]
        assert "pinned to **beta**" in edited_embed.description
        assert author.response.edited["view"] is view
        defaults = {opt.value: opt.default for opt in view.select.options}
        assert defaults[f"{NODE_OPTION_PREFIX}1"] is True
        assert defaults["auto"] is False

        # Choose Automatic again.
        author.response.edited = None
        view.select._values = [AUTO_OPTION_VALUE]
        await view._on_select(author)
        assert pool.mode == SELECTION_AUTO and pool.pinned_url is None
        assert await db.get_meta(META_MODE_KEY) == SELECTION_AUTO
        assert await db.get_meta(META_PINNED_KEY) is None
        assert "Selection: **Automatic**" in author.response.edited["embed"].description
        assert {opt.value: opt.default for opt in view.select.options}["auto"] is True

        # Unknown node value -> ephemeral error, selection unchanged.
        stale = FakeInteraction(user_id=10)
        view.select._values = [f"{NODE_OPTION_PREFIX}99"]
        await view._on_select(stale)
        assert stale.response.edited is None
        assert stale.response.sent and "no longer configured" in stale.response.sent[0][0]
        assert pool.mode == SELECTION_AUTO

        # Timeout disables the select and edits the stored message.
        message = FakeEditableMessage()
        view.message = message
        await view.on_timeout()
        assert view.select.disabled is True
        assert message.edits and message.edits[-1]["view"] is view
    finally:
        await db.close()


class FakeCommandContext:
    def __init__(self, bot, *, author_id: int = 10, interaction: Any = None):
        self.bot = bot
        self.author = SimpleNamespace(id=author_id, name="admin", display_name="admin")
        self.interaction = interaction
        self.guild = None
        self.deferred: dict[str, Any] | None = None
        self.sent: list[dict[str, Any]] = []

    async def defer(self, **kwargs: Any) -> None:
        self.deferred = kwargs

    async def send(self, **kwargs: Any):
        message = FakeEditableMessage()
        self.sent.append(kwargs)
        return message


async def test_setserverviaping_command_callback_sends_menu_with_fresh_pings(tmp_path):
    from ttsbot.cogs.servers import Servers

    clock = FakeClock()
    config = make_config(tmp_path)
    session = FakeSession(
        get_handler=make_health_handler(clock, {ALPHA: 10.0, BETA: 30.0}),
        post_handler=make_synth_handler(),
    )
    bot = make_bot(config, session=session)
    bot.servers = ServerPool(bot, clock=clock)
    cog = Servers(bot)  # type: ignore[arg-type]

    ctx = FakeCommandContext(bot, interaction=None)
    await Servers.setserverviaping.callback(cog, ctx)

    assert len(session.get_calls) == 2  # fresh ping before showing the menu
    assert ctx.deferred == {"ephemeral": False}
    sent = ctx.sent[-1]
    assert isinstance(sent["embed"], discord.Embed)
    assert isinstance(sent["view"], ServerSelectView)
    assert sent["ephemeral"] is False
    assert sent["view"].author_id == 10

    # Slash invocation answers ephemerally.
    slash_ctx = FakeCommandContext(bot, interaction=SimpleNamespace())
    await Servers.setserverviaping.callback(cog, slash_ctx)
    assert slash_ctx.deferred == {"ephemeral": True}
    assert slash_ctx.sent[-1]["ephemeral"] is True

    # Disabled pool: only the explanatory embed, no select menu.
    plain_bot = make_bot(make_config(tmp_path, bot_servers=()), session=FakeSession())
    plain_bot.servers = ServerPool(plain_bot, clock=clock)
    plain_cog = Servers(plain_bot)  # type: ignore[arg-type]
    plain_ctx = FakeCommandContext(plain_bot)
    await Servers.setserverviaping.callback(plain_cog, plain_ctx)
    assert "view" not in plain_ctx.sent[-1]
    assert "No bot servers are configured" in plain_ctx.sent[-1]["embed"].description


async def test_setserverviaping_registered_as_admin_hybrid_slash_command(tmp_path):
    cfg = Config(token="test-token", data_dir=tmp_path / "data", edge_refresh_hours=0.0)
    cfg.ensure_dirs()
    bot = TTSBot(cfg)
    await bot.db.connect()
    try:
        await bot.load_extension("ttsbot.cogs.servers")
        app_cmd = bot.tree.get_command("setserverviaping")
        assert app_cmd is not None
        payload = app_cmd.to_dict(bot.tree)
        assert payload["name"] == "setserverviaping"
        assert payload["type"] == 1  # CHAT_INPUT
        assert len(payload["description"]) <= 100
        assert payload["default_member_permissions"] == 1 << 3  # Administrator
        assert payload.get("options", []) == []

        prefix_cmd = bot.get_command("setserverviaping")
        assert prefix_cmd is not None and prefix_cmd is app_cmd.wrapped
        assert getattr(prefix_cmd, "app_command", None) is app_cmd
        assert prefix_cmd.extras.get("category") == "Settings"
        qualnames = [getattr(check, "__qualname__", "") for check in prefix_cmd.checks]
        assert any("has_permissions" in name for name in qualnames)
        assert any("guild_only" in name for name in qualnames)
        assert payload["dm_permission"] is False
    finally:
        await bot.close()


def test_site_command_list_and_docs_mention_setserverviaping():
    root = Path(__file__).resolve().parent.parent
    app_source = (root / "docs" / "app.js").read_text(encoding="utf-8")
    assert '["/setserverviaping",' in app_source
    assert "menor ping" in app_source

    readme = (root / "README.md").read_text(encoding="utf-8")
    for needle in (
        "/setserverviaping",
        "## Vários servidores do bot (pool de TTS)",
        "BOT_SERVERS",
        "BOT_SERVER_SECRET",
        "BOT_SERVER_MODE=worker",
        "POST /synth",
        "GET /health",
    ):
        assert needle in readme, needle

    root_env = (root / ".env.example").read_text(encoding="utf-8")
    for needle in ("BOT_SERVERS=", "BOT_SERVER_SECRET=", "BOT_SERVER_MODE=worker"):
        assert needle in root_env, needle

    wisp_readme = (root / "Wispbyte" / "README.md").read_text(encoding="utf-8")
    assert "## Rodar como servidor de TTS (worker)" in wisp_readme
    assert "/setserverviaping" in wisp_readme
    wisp_env = (root / "Wispbyte" / ".env.example").read_text(encoding="utf-8")
    for needle in ("BOT_SERVERS=", "BOT_SERVER_SECRET=", "BOT_SERVER_MODE=worker"):
        assert needle in wisp_env, needle
