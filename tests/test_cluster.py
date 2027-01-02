"""Tests for cluster mode (BOT_SERVER_MODE=cluster): no fixed main server.

Covers:
- config parsing (BOT_SERVER_MODE=cluster + BOT_CLUSTER_* env vars);
- ServerPool excluding the node that is running the bot;
- ClusterNode validation and peer HTTP endpoints (/peer/*) protection;
- election rules (quorum, lease, vote, snapshot ordering);
- snapshot publish / receive / restore;
- 3-node end-to-end: election, snapshot replication, failover when the node
  hosting the bot stops, old host rejoining as follower, BOT_CLUSTER_CAN_LEAD=0,
  minority isolation and the solo fallback (BOT_CLUSTER_SOLO_FALLBACK).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import socket
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from ttsbot.cluster import (
    PEER_HEADER_SEQ,
    PEER_HEADER_SHA256,
    PEER_HEADER_SOURCE,
    PEER_HEADER_TERM,
    ROLE_CANDIDATE,
    ROLE_FOLLOWER,
    ROLE_LEADER,
    SQLITE_MAGIC,
    ClusterError,
    ClusterNode,
    SnapshotError,
    SnapshotInfo,
)
from ttsbot.config import Config
from ttsbot.constants import BOT_SERVER_SECRET_HEADER
from ttsbot.database import Database
from ttsbot.server_pool import ServerPool
from ttsbot.settings_sync import sync_state_path
from ttsbot.worker_server import SECRET_KEY

SECRET = "cluster-secret-0123456789abcdef"
THREE_SERVERS = {
    "alpha": "http://alpha.test",
    "beta": "http://beta.test",
    "gamma": "http://gamma.test",
}
ENV_KEYS = (
    "DISCORD_TOKEN",
    "BOT_NAME",
    "PREFIX",
    "OWNER_IDS",
    "DEV_GUILD_ID",
    "FFMPEG_PATH",
    "ESPEAK_PATH",
    "DATA_DIR",
    "CACHE_MAX_MB",
    "SUPPORT_SERVER_INVITE",
    "LOG_LEVEL",
    "EDGE_VOICES_REFRESH_HOURS",
    "AUTH_SERVER_URL",
    "BOT_SYNC_SECRET",
    "AUTH_SYNC_INTERVAL_SECONDS",
    "BOT_SERVER_MODE",
    "BOT_SERVER_NAME",
    "BOT_SERVER_HOST",
    "BOT_SERVER_PORT",
    "SERVER_PORT",
    "PORT",
    "BOT_SERVER_SECRET",
    "BOT_SERVER_CONCURRENCY",
    "BOT_SERVER_PING_INTERVAL_SECONDS",
    "BOT_SERVER_PING_TIMEOUT_SECONDS",
    "BOT_SERVER_SYNTH_TIMEOUT_SECONDS",
    "BOT_SETTINGS_SYNC_INTERVAL_SECONDS",
    "BOT_SERVERS",
    "BOT_CLUSTER_CAN_LEAD",
    "BOT_CLUSTER_HEARTBEAT_SECONDS",
    "BOT_CLUSTER_LEASE_SECONDS",
    "BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS",
    "BOT_CLUSTER_SOLO_FALLBACK",
)


# --------------------------------------------------------------------- helpers
class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _unset_env(monkeypatch: pytest.MonkeyPatch, *keys: str) -> None:
    # Garante que o monkeypatch limpe variaveis gravadas direto em os.environ
    # por load_env_file (delenv em chave ausente nao registra undo).
    for key in keys:
        monkeypatch.setenv(key, "temp")
        monkeypatch.delenv(key, raising=False)


def _servers_tuple(servers: Any) -> tuple[tuple[str, str], ...]:
    if isinstance(servers, dict):
        return tuple(servers.items())
    return tuple(servers)


def make_config(tmp_path: Path, name: str, servers: Any, **overrides: Any) -> Config:
    base: dict[str, Any] = dict(
        token="test-token",
        data_dir=tmp_path / name / "data",
        edge_refresh_hours=0.0,
        cache_max_mb=16,
        bot_server_mode="cluster",
        bot_server_name=name,
        bot_server_secret=SECRET,
        bot_servers=_servers_tuple(servers),
        bot_cluster_can_lead=True,
        bot_cluster_heartbeat_seconds=0.1,
        bot_cluster_lease_seconds=0.35,
        bot_cluster_snapshot_interval_seconds=0.15,
    )
    base.update(overrides)
    cfg = Config(**base)
    cfg.ensure_dirs()
    return cfg


def read_meta(db_path: Path, key: str) -> str | None:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


# ---------------------------------------------------------------------- config
def test_config_cluster_mode_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _clear_env(monkeypatch)
    monkeypatch.setenv("DISCORD_TOKEN", "tok")
    monkeypatch.setenv("BOT_SERVER_MODE", "cluster")
    monkeypatch.setenv("BOT_SERVER_SECRET", SECRET)
    monkeypatch.setenv("BOT_SERVER_NAME", "wisp")
    monkeypatch.setenv(
        "BOT_SERVERS",
        "wisp=https://wisp.test,acl=https://acl.test,nex=http://nex.test:2009",
    )
    cfg = Config.from_env(tmp_path, load_dotenv_file=False)
    assert cfg.is_cluster is True
    assert cfg.is_worker is False
    assert cfg.bot_server_mode == "cluster"
    assert cfg.bot_server_name == "wisp"
    assert [name for name, _ in cfg.bot_servers] == ["wisp", "acl", "nex"]
    assert cfg.bot_servers[2][1] == "http://nex.test:2009"
    assert cfg.bot_cluster_can_lead is True
    assert cfg.bot_cluster_heartbeat_seconds == 2.0
    assert cfg.bot_cluster_lease_seconds == 6.0
    assert cfg.bot_cluster_snapshot_interval_seconds == 5.0
    assert cfg.bot_cluster_solo_fallback is True
    assert cfg.bot_server_pool_enabled is True


def test_config_cluster_mode_aliases_and_clamps(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _clear_env(monkeypatch)
    for alias in ("cluster", "peer", "hybrid", " CLUSTER "):
        monkeypatch.setenv("BOT_SERVER_MODE", alias)
        cfg = Config.from_env(tmp_path, load_dotenv_file=False)
        assert cfg.is_cluster is True
        assert cfg.bot_server_mode == "cluster"
        assert cfg.is_worker is False

    monkeypatch.setenv("BOT_SERVER_MODE", "worker")
    worker_cfg = Config.from_env(tmp_path, load_dotenv_file=False)
    assert worker_cfg.is_worker is True and worker_cfg.is_cluster is False

    for raw in ("bot", "", "normal"):
        monkeypatch.setenv("BOT_SERVER_MODE", raw)
        cfg = Config.from_env(tmp_path, load_dotenv_file=False)
        assert cfg.bot_server_mode == "bot"
        assert cfg.is_cluster is False and cfg.is_worker is False

    monkeypatch.setenv("BOT_SERVER_MODE", "cluster")
    monkeypatch.setenv("BOT_CLUSTER_HEARTBEAT_SECONDS", "0.1")
    monkeypatch.setenv("BOT_CLUSTER_LEASE_SECONDS", "1")
    monkeypatch.setenv("BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS", "0.1")
    monkeypatch.setenv("BOT_CLUSTER_CAN_LEAD", "false")
    cfg = Config.from_env(tmp_path, load_dotenv_file=False)
    assert cfg.bot_cluster_heartbeat_seconds == 0.5
    assert cfg.bot_cluster_lease_seconds == 3.0
    assert cfg.bot_cluster_snapshot_interval_seconds == 2.0
    assert cfg.bot_cluster_can_lead is False

    # lease must stay well above the heartbeat interval
    monkeypatch.setenv("BOT_CLUSTER_HEARTBEAT_SECONDS", "10")
    monkeypatch.setenv("BOT_CLUSTER_LEASE_SECONDS", "3")
    monkeypatch.setenv("BOT_CLUSTER_CAN_LEAD", "0")
    cfg = Config.from_env(tmp_path, load_dotenv_file=False)
    assert cfg.bot_cluster_heartbeat_seconds == 10.0
    assert cfg.bot_cluster_lease_seconds == 30.0
    assert cfg.bot_cluster_can_lead is False

    monkeypatch.setenv("BOT_CLUSTER_HEARTBEAT_SECONDS", "not-a-number")
    monkeypatch.setenv("BOT_CLUSTER_LEASE_SECONDS", "9999")
    monkeypatch.setenv("BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS", "nan")
    cfg = Config.from_env(tmp_path, load_dotenv_file=False)
    assert cfg.bot_cluster_heartbeat_seconds == 2.0
    assert cfg.bot_cluster_lease_seconds == 120.0
    assert cfg.bot_cluster_snapshot_interval_seconds == 5.0

    for text, expected in (("sim", True), ("1", True), ("yes", True), ("off", False), ("não", False)):
        monkeypatch.setenv("BOT_CLUSTER_CAN_LEAD", text)
        assert Config.from_env(tmp_path, load_dotenv_file=False).bot_cluster_can_lead is expected

    for text, expected in (("0", False), ("off", False), ("1", True), ("sim", True)):
        monkeypatch.setenv("BOT_CLUSTER_SOLO_FALLBACK", text)
        assert (
            Config.from_env(tmp_path, load_dotenv_file=False).bot_cluster_solo_fallback
            is expected
        )


def test_config_loads_dotenv_and_fills_blank_panel_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _clear_env(monkeypatch)
    _unset_env(
        monkeypatch,
        "DISCORD_TOKEN",
        "BOT_SERVER_NAME",
        "BOT_SERVER_SECRET",
        "BOT_SYNC_SECRET",
    )
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "DISCORD_TOKEN=file-token",
                "BOT_NAME=ArquivoBot",
                "BOT_SERVER_MODE=cluster",
                "BOT_SERVER_NAME=acl",
                "BOT_SERVER_SECRET=" + SECRET,
                "BOT_SERVERS=wisp=https://wisp.test,acl=https://acl.test,nex=http://nex.test:2009",
                "AUTH_SERVER_URL=https://auth.test",
                "BOT_SYNC_SECRET=" + SECRET,
            ]
        )
        + "\n",
        encoding="utf-8-sig",
    )
    # Variaveis vazias (ou so espacos) no painel nao bloqueiam o .env.
    monkeypatch.setenv("BOT_SERVER_MODE", "")
    monkeypatch.setenv("BOT_SERVERS", "")
    monkeypatch.setenv("AUTH_SERVER_URL", "   ")
    # Variavel nao vazia no painel tem prioridade sobre o .env.
    monkeypatch.setenv("BOT_NAME", "PainelBot")

    cfg = Config.from_env(tmp_path)

    assert cfg.is_cluster is True
    assert cfg.bot_server_name == "acl"
    assert [name for name, _ in cfg.bot_servers] == ["wisp", "acl", "nex"]
    assert cfg.bot_server_secret == SECRET
    assert cfg.auth_server_url == "https://auth.test"
    assert cfg.bot_sync_secret == SECRET
    assert cfg.token == "file-token"
    assert cfg.bot_name == "PainelBot"
    assert cfg.bot_server_pool_enabled is True

    report = "\n".join(cfg.env_report)
    assert (
        f"Env file: {tmp_path / '.env'} (exists=True, keys=8, loaded=7, "
        "filled_empty_env=3, kept_env=1)"
    ) in report
    for expected in (
        "BOT_SERVER_MODE=env-empty->file",
        "BOT_SERVERS=env-empty->file",
        "AUTH_SERVER_URL=env-empty->file",
        "BOT_SERVER_NAME=file",
        "BOT_SERVER_SECRET=file",
        "DISCORD_TOKEN=file",
        "BOT_SYNC_SECRET=file",
        "DATA_DIR=missing",
    ):
        assert expected in report
    # O diagnostico nunca imprime valores (segredos, tokens, URLs).
    assert SECRET not in report
    assert "file-token" not in report
    assert "auth.test" not in report


def test_config_env_report_flags_missing_file_and_ignored_wispbyte_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _clear_env(monkeypatch)
    cfg = Config.from_env(tmp_path)
    assert cfg.env_report == (
        f"Env file: {tmp_path / '.env'} (exists=False, keys=0, loaded=0, "
        "filled_empty_env=0, kept_env=0)",
    )
    assert cfg.bot_server_mode == "bot"

    wisp_env = tmp_path / "Wispbyte" / ".env"
    wisp_env.parent.mkdir()
    wisp_env.write_text("BOT_SERVER_MODE=cluster\n", encoding="utf-8")
    cfg = Config.from_env(tmp_path)
    # O bot.py da raiz nao le Wispbyte/.env; o aviso aponta o arquivo ignorado.
    assert cfg.bot_server_mode == "bot"
    assert cfg.env_report[0].startswith(f"Env file: {tmp_path / '.env'} (exists=False")
    assert any(
        line.startswith("Env note:")
        and str(wisp_env) in line
        and "only read by Wispbyte/bot.py" in line
        for line in cfg.env_report
    )


def test_bot_main_dispatches_cluster_mode(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    import bot as bot_module
    import ttsbot.cluster as cluster_module

    _clear_env(monkeypatch)
    monkeypatch.setenv("BOT_SERVER_MODE", "cluster")
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("BOT_SERVER_SECRET", SECRET)
    monkeypatch.setenv("BOT_SERVER_NAME", "alpha")
    monkeypatch.setenv("BOT_SERVERS", "alpha=http://alpha.test,beta=http://beta.test")
    called: dict[str, Any] = {}

    def fake_run_cluster(cfg: Config) -> int:
        called["config"] = cfg
        return 0

    monkeypatch.setattr(cluster_module, "run_cluster", fake_run_cluster)
    with caplog.at_level("INFO", logger="ttsbot"):
        assert bot_module.main() == 0
    assert called["config"].is_cluster is True
    assert called["config"].bot_server_name == "alpha"
    assert "Env file:" in caplog.text
    assert (
        "Config: mode=cluster name=alpha servers=2 settings_sync=on secret=set "
        "token=set auth_server=missing prefs_sync=off solo_fallback=on"
    ) in caplog.text
    assert SECRET not in caplog.text


# ------------------------------------------------------------------ server pool
def test_server_pool_excludes_self_only_in_cluster_mode(tmp_path: Path):
    def fake_bot(cfg: Config) -> Any:
        return SimpleNamespace(config=cfg, synth=object(), db=None, session=None)

    cluster_cfg = make_config(tmp_path / "cluster", "beta", THREE_SERVERS)
    pool = ServerPool(fake_bot(cluster_cfg))
    assert [node.name for node in pool.nodes] == ["alpha", "gamma"]

    case_cfg = make_config(
        tmp_path / "cluster_case", "beta", THREE_SERVERS, bot_server_name="BETA"
    )
    pool_case = ServerPool(fake_bot(case_cfg))
    assert [node.name for node in pool_case.nodes] == ["alpha", "gamma"]

    bot_cfg = make_config(
        tmp_path / "bot", "beta", THREE_SERVERS, bot_server_mode="bot"
    )
    pool_bot = ServerPool(fake_bot(bot_cfg))
    assert [node.name for node in pool_bot.nodes] == ["alpha", "beta", "gamma"]


# ------------------------------------------------------------- node validation
def test_cluster_node_validation(tmp_path: Path):
    with pytest.raises(ClusterError):
        ClusterNode(make_config(tmp_path, "beta", THREE_SERVERS, bot_server_secret=None))
    with pytest.raises(ClusterError):
        ClusterNode(
            make_config(tmp_path, "beta", THREE_SERVERS, bot_server_secret="too-short")
        )
    with pytest.raises(ClusterError):
        ClusterNode(make_config(tmp_path, "beta", THREE_SERVERS, bot_servers=()))
    with pytest.raises(ClusterError):
        ClusterNode(make_config(tmp_path, "beta", THREE_SERVERS, bot_server_name=""))
    with pytest.raises(ClusterError):
        ClusterNode(make_config(tmp_path, "beta", THREE_SERVERS, bot_server_name="delta"))
    with pytest.raises(ClusterError):
        ClusterNode(make_config(tmp_path, "beta", THREE_SERVERS, token=""))

    # node that cannot host the bot does not need DISCORD_TOKEN
    voter = ClusterNode(
        make_config(tmp_path, "beta", THREE_SERVERS, token="", bot_cluster_can_lead=False)
    )
    assert voter.can_lead is False
    assert voter.quorum == 2
    assert [peer.name for peer in voter.others] == ["alpha", "gamma"]

    # name match is case-insensitive and normalized to the BOT_SERVERS entry
    node = ClusterNode(make_config(tmp_path, "BETA", THREE_SERVERS))
    assert node.self_name == "beta"
    assert [peer.name for peer in node.others] == ["alpha", "gamma"]
    assert [peer.name for peer in node.peers if peer.is_self] == ["beta"]


# ---------------------------------------------------------------- handler rules
def test_handle_vote_and_lease_flow(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "beta", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)

    res = node.handle_vote(1, "alpha", (0, 0))
    assert res == {"ok": True, "granted": True, "term": 1}
    assert node.term == 1
    assert node.voted_for == "alpha"

    # same term, different candidate → already voted
    res = node.handle_vote(1, "gamma", (0, 0))
    assert res["ok"] is True and res["granted"] is False
    assert res["reason"] == "already voted"

    # state is persisted
    reloaded = ClusterNode(cfg, clock=FakeClock(clock.now))
    assert reloaded.term == 1
    assert reloaded.voted_for == "alpha"

    res = node.handle_lease(1, "alpha", 5.0)
    assert res["ok"] is True and res["granted"] is True and res["term"] == 1
    assert node.leader_name == "alpha"
    assert node.role == ROLE_FOLLOWER
    assert node._lease_until == pytest.approx(clock.now + 5.0)

    # an active leader lease blocks votes for another term (avoids two bots)
    res = node.handle_vote(2, "beta", (0, 0))
    assert res["granted"] is False
    assert res["reason"] == "lease active"
    assert res["lease_remaining"] > 0
    assert node.term == 1

    # stale term lease is ignored
    res = node.handle_lease(0, "gamma", 5.0)
    assert res["granted"] is False and res["term"] == 1

    # after the lease expires the node votes for a new candidate
    clock.advance(5.01)
    res = node.handle_vote(2, "beta", (0, 0))
    assert res == {"ok": True, "granted": True, "term": 2}
    assert node.term == 2 and node.voted_for == "beta"
    assert node.voted_for == "beta"

    res = node.handle_lease(1, "alpha", 5.0)
    assert res["granted"] is False
    assert res["term"] == 2
    assert node.term == 2
    assert node.leader_name is None

    # higher term lease is accepted and clears the vote
    res = node.handle_lease(3, "gamma", 5.0)
    assert res["ok"] is True and res["granted"] is True and res["term"] == 3
    assert node.term == 3
    assert node.leader_name == "gamma"
    assert node.voted_for is None
    assert node._lease_until == pytest.approx(clock.now + 5.0)


def test_handle_vote_snapshot_order_and_validation(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "beta", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)
    node.term = 2
    node._snapshot = SnapshotInfo(term=2, seq=5, sha256="a" * 64, size=10, source="alpha")

    # candidate with an older snapshot than ours is rejected
    res = node.handle_vote(3, "gamma", (2, 4))
    assert res["granted"] is False
    assert res["reason"] == "candidate is behind"
    assert node.term == 3  # term was adopted even though the vote was denied

    # candidate with an equal (or newer) snapshot gets the vote
    res = node.handle_vote(3, "gamma", (2, 5))
    assert res == {"ok": True, "granted": True, "term": 3}
    assert node.voted_for == "gamma"

    # another node with a newer snapshot cannot be rejected either
    node.term = 4
    node.voted_for = None
    node._lease_until = 0.0
    node.leader_name = None
    res = node.handle_vote(4, "alpha", (2, 6))
    assert res["granted"] is True

    # invalid payloads
    assert node.handle_vote("1", "alpha", (0, 0))["ok"] is False
    assert node.handle_vote(5, "", (0, 0))["ok"] is False
    assert node.handle_lease("x", "alpha", 5)["ok"] is False
    assert node.handle_lease(5, "", 5)["ok"] is False
    assert node.handle_lease(5, "alpha", float("nan"))["ok"] is False
    assert node.handle_lease(5, "alpha", True)["ok"] is False


def test_handle_lease_self_and_leader_step_down(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "beta", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)

    # a lease naming this node as leader is refused (it never votes for itself this way)
    res = node.handle_lease(1, "beta", 5.0)
    assert res["ok"] is True and res["granted"] is False
    assert res["reason"] == "self"

    # leader receiving a lease from another node in the same term steps down
    node.term = 4
    node.role = ROLE_LEADER
    node.leader_name = "beta"
    node._lease_valid_until = clock.now + 10.0
    res = node.handle_lease(4, "alpha", 5.0)
    assert res["ok"] is True and res["granted"] is True
    assert node.role == ROLE_FOLLOWER
    assert node.leader_name == "alpha"
    assert node._lease_valid_until == 0.0

    # a higher-term lease also clears solo mode (normal follower again)
    node.term = 5
    node.role = ROLE_LEADER
    node.leader_name = "beta"
    node._solo = True
    node._lease_valid_until = clock.now + 10.0
    res = node.handle_lease(6, "gamma", 5.0)
    assert res["ok"] is True and res["granted"] is True and res["term"] == 6
    assert node.role == ROLE_FOLLOWER
    assert node.leader_name == "gamma"
    assert node._solo is False
    assert node._lease_valid_until == 0.0


def test_run_election_solo_fallback(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "alpha", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)
    assert node.solo_fallback is True
    assert node.quorum == 2
    assert node.solo_grace == pytest.approx(node.lease * 2.5)
    node._last_contact_at = clock.now
    node.term = 9
    node.role = ROLE_CANDIDATE
    node.voted_for = "alpha"

    # inside the grace window: election fails and the next try waits for grace
    clock.advance(node.solo_grace * 0.5)
    asyncio.run(node._run_election(9))
    assert node.role == ROLE_FOLLOWER
    assert node._solo is False
    assert node.leader_name is None
    assert node._election_deadline >= node._last_contact_at + node.solo_grace

    # still alone after the grace period: the next election makes it solo leader
    node.term = 10
    node.role = ROLE_CANDIDATE
    node.voted_for = "alpha"
    clock.now = node._last_contact_at + node.solo_grace
    asyncio.run(node._run_election(10))
    assert node.role == ROLE_LEADER
    assert node.leader_name == "alpha"
    assert node._solo is True
    assert node.is_active_leader is True
    assert node._lease_valid_until == pytest.approx(clock.now + node.lease)
    status = node.status_payload()
    assert status["solo"] is True
    assert status["solo_fallback"] is True

    # heartbeat with no peer answering renews the solo lease
    clock.advance(node.lease * 0.5)
    asyncio.run(node._heartbeat_round())
    assert node.role == ROLE_LEADER
    assert node._solo is True
    assert node.is_active_leader is True
    assert node._lease_valid_until == pytest.approx(clock.now + node.lease)

    # with the fallback disabled a lone node never leaves the follower role
    strict_clock = FakeClock()
    strict_cfg = make_config(
        tmp_path / "strict", "alpha", THREE_SERVERS, bot_cluster_solo_fallback=False
    )
    strict = ClusterNode(strict_cfg, clock=strict_clock)
    assert strict.solo_fallback is False
    strict._last_contact_at = strict_clock.now
    strict.term = 3
    strict.role = ROLE_CANDIDATE
    strict.voted_for = "alpha"
    strict_clock.advance(strict.solo_grace * 5)
    asyncio.run(strict._run_election(3))
    assert strict.role == ROLE_FOLLOWER
    assert strict._solo is False
    assert strict.leader_name is None
    assert strict.is_active_leader is False


# ------------------------------------------------------------------ HTTP layer
def test_cluster_http_auth_and_peer_routes(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "beta", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)
    app = node.create_app(synth=object())

    async def run() -> None:
        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            async with aiohttp.ClientSession() as session:
                protected = [
                    ("GET", "/health"),
                    ("POST", "/synth"),
                    ("GET", "/peer/status"),
                    ("POST", "/peer/lease"),
                    ("POST", "/peer/vote"),
                    ("POST", "/peer/snapshot"),
                ]
                for method, path in protected:
                    async with session.request(method, f"{base}{path}") as response:
                        assert response.status == 401, path
                        assert await response.json() == {
                            "ok": False,
                            "error": "unauthorized",
                        }
                    async with session.request(
                        method,
                        f"{base}{path}",
                        headers={BOT_SERVER_SECRET_HEADER: "wrong-secret-0000000000"},
                    ) as response:
                        assert response.status == 401, path

                headers = {BOT_SERVER_SECRET_HEADER: SECRET}
                async with session.get(f"{base}/health", headers=headers) as response:
                    assert response.status == 200
                    data = await response.json()
                    assert data["ok"] is True
                    assert data["service"] == "legere-tts-server"
                    assert data["name"] == "beta"

                async with session.get(f"{base}/peer/status", headers=headers) as response:
                    assert response.status == 200
                    data = await response.json()
                    assert data["ok"] is True
                    assert data["name"] == "beta"
                    assert data["role"] == ROLE_FOLLOWER
                    assert data["quorum"] == 2
                    assert data["cluster_size"] == 3
                    assert data["can_lead"] is True
                    assert data["active_leader"] is False
                    assert data["solo"] is False
                    assert data["solo_fallback"] is True

                # lease via HTTP
                async with session.post(
                    f"{base}/peer/lease",
                    headers=headers,
                    json={"term": 1, "leader": "alpha", "lease_seconds": 5},
                ) as response:
                    assert response.status == 200
                    data = await response.json()
                    assert data["ok"] is True and data["granted"] is True
                    assert data["term"] == 1
                assert node.leader_name == "alpha"
                assert node._lease_until == pytest.approx(clock.now + 5.0)

                async with session.get(f"{base}/peer/status", headers=headers) as response:
                    data = await response.json()
                    assert data["leader"] == "alpha"
                    assert data["lease_remaining"] > 0

                # vote while the lease is active is denied
                async with session.post(
                    f"{base}/peer/vote",
                    headers=headers,
                    json={
                        "term": 2,
                        "candidate": "gamma",
                        "snapshot": {"term": 0, "seq": 0},
                    },
                ) as response:
                    assert response.status == 200
                    data = await response.json()
                    assert data["granted"] is False
                    assert data["reason"] == "lease active"

                # malformed bodies / payloads → 400
                async with session.post(
                    f"{base}/peer/lease",
                    headers={**headers, "Content-Type": "application/json"},
                    data=b"not json",
                ) as response:
                    assert response.status == 400
                async with session.post(
                    f"{base}/peer/lease",
                    headers=headers,
                    json={"term": "x", "leader": "alpha", "lease_seconds": 5},
                ) as response:
                    assert response.status == 400
                    data = await response.json()
                    assert data["ok"] is False
                async with session.post(
                    f"{base}/peer/vote",
                    headers=headers,
                    json={"term": 2, "candidate": "", "snapshot": {"term": 0, "seq": 0}},
                ) as response:
                    assert response.status == 400

    asyncio.run(run())


def test_cluster_snapshot_http_route(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "beta", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)

    src = tmp_path / "src.db"
    conn = sqlite3.connect(str(src))
    try:
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO meta VALUES ('k', 'v')")
        conn.commit()
    finally:
        conn.close()
    data = src.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    app = node.create_app(synth=object())

    async def run() -> None:
        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            base_headers = {
                BOT_SERVER_SECRET_HEADER: SECRET,
                "Content-Type": "application/octet-stream",
                PEER_HEADER_TERM: "1",
                PEER_HEADER_SEQ: "1",
                PEER_HEADER_SHA256: sha,
                PEER_HEADER_SOURCE: "alpha",
            }
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{base}/peer/snapshot", data=data, headers=base_headers
                ) as response:
                    assert response.status == 200
                    payload = await response.json()
                assert payload["ok"] is True
                assert payload["stored"] is True
                assert payload["snapshot"]["term"] == 1
                assert payload["snapshot"]["seq"] == 1
                assert node._snapshot == SnapshotInfo(
                    term=1, seq=1, sha256=sha, size=len(data), source="alpha"
                )
                assert node.snapshot_db_path.read_bytes() == data
                assert json.loads(node.snapshot_meta_path.read_text())["seq"] == 1

                # same snapshot again → accepted but not stored twice
                async with session.post(
                    f"{base}/peer/snapshot", data=data, headers=base_headers
                ) as response:
                    assert response.status == 200
                    payload = await response.json()
                assert payload["stored"] is False

                # sha mismatch
                async with session.post(
                    f"{base}/peer/snapshot",
                    data=data,
                    headers={**base_headers, PEER_HEADER_SHA256: "0" * 64},
                ) as response:
                    assert response.status == 400
                    payload = await response.json()
                assert payload["error"] == "sha256 mismatch"

                # not a SQLite file
                bad = b"this is not sqlite"
                async with session.post(
                    f"{base}/peer/snapshot",
                    data=bad,
                    headers={
                        **base_headers,
                        PEER_HEADER_TERM: "2",
                        PEER_HEADER_SHA256: hashlib.sha256(bad).hexdigest(),
                    },
                ) as response:
                    assert response.status == 400
                    payload = await response.json()
                assert "SQLite" in payload["error"]

                # SQLite magic but corrupt content
                corrupt = SQLITE_MAGIC + b"garbage" * 64
                async with session.post(
                    f"{base}/peer/snapshot",
                    data=corrupt,
                    headers={
                        **base_headers,
                        PEER_HEADER_TERM: "2",
                        PEER_HEADER_SEQ: "2",
                        PEER_HEADER_SHA256: hashlib.sha256(corrupt).hexdigest(),
                    },
                ) as response:
                    assert response.status == 400
                    payload = await response.json()
                assert payload["ok"] is False

                # missing headers
                async with session.post(
                    f"{base}/peer/snapshot",
                    data=data,
                    headers={BOT_SERVER_SECRET_HEADER: SECRET},
                ) as response:
                    assert response.status == 400
                # snapshot still the valid one
                assert node._snapshot.key() == (1, 1)

    asyncio.run(run())


def test_cluster_snapshot_route_handles_aborted_upload(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "beta", THREE_SERVERS)
    node = ClusterNode(cfg, clock=clock)

    class _AbortingRequest:
        """Par que abriu o POST /peer/snapshot e fechou a conexao no meio do corpo."""

        def __init__(self) -> None:
            self.app = {SECRET_KEY: SECRET}
            self.headers = {
                BOT_SERVER_SECRET_HEADER: SECRET,
                PEER_HEADER_TERM: "3",
                PEER_HEADER_SEQ: "1",
                PEER_HEADER_SHA256: "0" * 64,
                PEER_HEADER_SOURCE: "alpha",
            }
            self.remote = "203.0.113.10"

        async def read(self) -> bytes:
            raise ConnectionResetError(104, "Connection reset by peer")

    response = asyncio.run(node._route_snapshot(_AbortingRequest()))
    assert response.status == 400
    assert json.loads(response.text) == {
        "ok": False,
        "error": "connection closed while receiving snapshot",
    }
    assert node._snapshot == SnapshotInfo()


async def test_snapshot_push_to_all_skips_peers_already_being_pushed(tmp_path: Path):
    clock = FakeClock()
    cfg = make_config(tmp_path, "alpha", THREE_SERVERS)
    leader = ClusterNode(cfg, clock=clock)
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def fake_push(peer, data, info):
        calls.append(peer.name)
        started.set()
        await release.wait()
        return {"ok": True, "term": info.term}

    leader._push_snapshot_to_peer = fake_push  # type: ignore[method-assign]
    info = SnapshotInfo(term=2, seq=1, sha256="0" * 64, size=4, source="alpha")
    first = asyncio.create_task(leader._push_snapshot_to_all(b"data", info))
    try:
        await asyncio.wait_for(started.wait(), timeout=2.0)
        # Enquanto o envio anterior nao termina, outro publish nao empilha uploads.
        await asyncio.wait_for(leader._push_snapshot_to_all(b"data", info), timeout=1.0)
        assert leader._pushing == {"beta", "gamma"}
    finally:
        release.set()
    await first
    assert sorted(calls) == ["beta", "gamma"]
    assert leader._pushing == set()

    # Depois que o envio termina, o proximo publish volta a enviar para todos.
    calls.clear()
    await leader._push_snapshot_to_all(b"data", info)
    assert sorted(calls) == ["beta", "gamma"]


# ---------------------------------------------------------- snapshot replication
async def test_publish_receive_and_restore_snapshot(tmp_path: Path):
    clock = FakeClock()
    urls = THREE_SERVERS
    leader_cfg = make_config(tmp_path, "alpha", urls)
    leader = ClusterNode(leader_cfg, clock=clock)
    leader.role = ROLE_LEADER
    leader.term = 2
    leader.leader_name = "alpha"
    leader._lease_valid_until = clock.now + 30.0

    db = Database(leader_cfg.db_path)
    await db.connect()
    await db.set_meta("cluster_test", "hello")
    await db.close()

    info = await leader.publish_snapshot(force_term=True)
    assert info is not None
    assert info.term == 2 and info.seq == 1 and info.source == "alpha"
    assert leader._snapshot == info
    assert leader.snapshot_db_path.is_file()
    assert leader.snapshot_db_path.stat().st_size == info.size
    assert hashlib.sha256(leader.snapshot_db_path.read_bytes()).hexdigest() == info.sha256
    assert json.loads(leader.applied_path.read_text())["seq"] == 1

    # nothing changed → no new snapshot
    assert await leader.publish_snapshot() is None

    # database changed → next sequence
    db = Database(leader_cfg.db_path)
    await db.connect()
    await db.set_meta("cluster_test2", "world")
    await db.close()
    info3 = await leader.publish_snapshot()
    assert info3 is not None and info3.term == 2 and info3.seq == 2
    snapshot_bytes = leader.snapshot_db_path.read_bytes()
    assert hashlib.sha256(snapshot_bytes).hexdigest() == info3.sha256

    # follower stores it and restores the DB before hosting the bot
    follower_cfg = make_config(tmp_path, "beta", urls)
    follower = ClusterNode(follower_cfg, clock=clock)
    assert await follower.receive_snapshot(info3, snapshot_bytes) is True
    assert await follower.receive_snapshot(info3, snapshot_bytes) is False
    assert follower._snapshot == info3
    assert follower.snapshot_db_path.read_bytes() == snapshot_bytes

    follower.role = ROLE_LEADER
    follower.term = 3
    follower.leader_name = "beta"
    assert await follower.prepare_leader() is True
    assert read_meta(follower_cfg.db_path, "cluster_test") == "hello"
    assert read_meta(follower_cfg.db_path, "cluster_test2") == "world"
    assert json.loads(follower.applied_path.read_text())["seq"] == 2
    assert await follower.prepare_leader() is False

    # if ttsbot.db disappears, the snapshot is restored again even with same keys
    follower_cfg.db_path.unlink()
    with contextlib.suppress(OSError):
        Path(str(follower_cfg.db_path) + "-wal").unlink()
    with contextlib.suppress(OSError):
        Path(str(follower_cfg.db_path) + "-shm").unlink()
    assert await follower.prepare_leader() is True
    assert read_meta(follower_cfg.db_path, "cluster_test2") == "world"

    # older term / older key snapshots are ignored
    stale = SnapshotInfo(term=1, seq=99, sha256=info3.sha256, size=info3.size, source="x")
    assert await follower.receive_snapshot(stale, snapshot_bytes) is False
    older_seq = SnapshotInfo(term=2, seq=1, sha256=info3.sha256, size=info3.size, source="x")
    assert await follower.receive_snapshot(older_seq, snapshot_bytes) is False

    # corrupt snapshot is rejected with SnapshotError
    bad = b"not sqlite"
    with pytest.raises(SnapshotError):
        await follower.receive_snapshot(
            SnapshotInfo(term=9, seq=1, sha256=hashlib.sha256(bad).hexdigest(), size=len(bad)),
            bad,
        )
    assert follower._snapshot == info3

    # new term forces a snapshot even with the same database content
    leader.term = 3
    leader._lease_valid_until = clock.now + 30.0
    info4 = await leader.publish_snapshot(force_term=True)
    assert info4 is not None and info4.term == 3 and info4.seq == 1
    assert info4.key() > info3.key()


async def test_prepare_leader_keeps_local_settings_missing_from_snapshot(tmp_path: Path):
    clock = FakeClock()
    urls = THREE_SERVERS
    guild_id = 1234567890
    user_id = 987654321

    # Leader alpha saved some settings and published them as a snapshot.
    alpha_cfg = make_config(tmp_path, "alpha", urls)
    alpha = ClusterNode(alpha_cfg, clock=clock)
    alpha.role = ROLE_LEADER
    alpha.term = 2
    alpha.leader_name = "alpha"
    alpha._lease_valid_until = clock.now + 30.0
    alpha_db = Database(alpha_cfg.db_path)
    await alpha_db.connect()
    try:
        await alpha_db.enable_sync("alpha", sync_state_path(alpha_cfg))
        await alpha_db.update_guild(guild_id, channel=111, prefix="!")
        await alpha_db.update_guild(guild_id, auto_join=False)
    finally:
        await alpha_db.close()
    info = await alpha.publish_snapshot(force_term=True)
    assert info is not None
    snapshot_bytes = alpha.snapshot_db_path.read_bytes()

    # Follower beta had a setting saved before sync existed, received alpha's
    # snapshot, then saved settings alpha did not have yet.
    beta_cfg = make_config(tmp_path, "beta", urls)
    beta = ClusterNode(beta_cfg, clock=clock)
    pre_sync = Database(beta_cfg.db_path)
    await pre_sync.connect()
    try:
        await pre_sync.update_guild(guild_id, xsaid=False)  # saved before sync
    finally:
        await pre_sync.close()
    assert await beta.receive_snapshot(info, snapshot_bytes) is True

    beta_db = Database(beta_cfg.db_path)
    await beta_db.connect()
    try:
        # enable_sync seeds the old xsaid=False with stamp 0.
        await beta_db.enable_sync("beta", sync_state_path(beta_cfg))
        await asyncio.sleep(0.01)
        await beta_db.update_guild(guild_id, channel=222)  # newer than alpha's 111
        await beta_db.set_guild_voice(guild_id, "edge", "en-US-GuyNeural")
        await beta_db.set_nickname(guild_id, user_id, "Ally")
        highest_before = max(e["stamp"] for e in await beta_db.export_changes())
    finally:
        await beta_db.close()

    beta.role = ROLE_LEADER
    beta.term = 3
    beta.leader_name = "beta"
    assert await beta.prepare_leader() is True

    restored = Database(beta_cfg.db_path)
    await restored.connect()
    try:
        settings = await restored.get_guild(guild_id)
        assert settings.channel == 222  # beta's more recent change beat the snapshot
        assert settings.prefix == "!"  # only in the snapshot
        assert settings.xsaid is False  # seeded local value kept (not in the snapshot)
        assert settings.auto_join is False
        assert await restored.get_guild_voice(guild_id, "edge") == "en-US-GuyNeural"
        assert await restored.get_nickname(guild_id, user_id) == "Ally"

        # A new change after taking over still gets a stamp newer than all known ones.
        await restored.enable_sync("beta", sync_state_path(beta_cfg))
        await restored.update_guild(guild_id, msg_length=45)
        entries = await restored.export_changes()
        by_key = {(e["entity"], e["key"], e["field"]): e for e in entries}
        msg = by_key[("guild", str(guild_id), "msg_length")]
        assert msg["stamp"] > highest_before
        assert msg["stamp"] > max(
            e["stamp"] for e in entries if e is not msg
        )
    finally:
        await restored.close()

    # A second prepare_leader() for the same snapshot is a no-op.
    assert await beta.prepare_leader() is False


# --------------------------------------------------------------- end-to-end
class FakeBot:
    """Stand-in for TTSBot: start() blocks until close() is called."""

    def __init__(self, name: str, registry: dict[str, list["FakeBot"]]):
        self.name = name
        self.started = False
        self.closed = False
        self.token: str | None = None
        self._stop = asyncio.Event()
        registry.setdefault(name, []).append(self)

    async def start(self, token: str) -> None:
        self.token = token
        self.started = True
        try:
            await self._stop.wait()
        finally:
            self.started = False

    async def close(self) -> None:
        self.closed = True
        self._stop.set()


@dataclass
class RunningNode:
    name: str
    config: Config
    node: ClusterNode
    runner: web.AppRunner
    port: int


def free_ports(count: int) -> list[int]:
    sockets: list[socket.socket] = []
    ports: list[int] = []
    try:
        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            ports.append(sock.getsockname()[1])
            sockets.append(sock)
    finally:
        for sock in sockets:
            sock.close()
    return ports


async def start_cluster_node(
    tmp_path: Path,
    name: str,
    urls: dict[str, str],
    port: int,
    registry: dict[str, list[FakeBot]],
    **overrides: Any,
) -> RunningNode:
    config = make_config(tmp_path, name, urls, **overrides)
    node = ClusterNode(
        config,
        bot_factory=lambda cfg: FakeBot(cfg.bot_server_name or name, registry),
    )
    app = node.create_app(synth=object())
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    await node.start()
    return RunningNode(name=name, config=config, node=node, runner=runner, port=port)


async def stop_cluster_node(running: RunningNode) -> None:
    await running.node.stop()
    await running.runner.cleanup()


async def wait_until(
    predicate: Callable[[], bool], *, timeout: float = 10.0, interval: float = 0.03
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return predicate()


async def test_cluster_three_nodes_elect_replicate_and_failover(tmp_path: Path):
    names = ["alpha", "beta", "gamma"]
    ports = dict(zip(names, free_ports(3)))
    urls = {name: f"http://127.0.0.1:{ports[name]}" for name in names}
    registry: dict[str, list[FakeBot]] = {}
    running: dict[str, RunningNode] = {}
    sampler_stop = False
    max_running = 0

    async def sample_bots() -> None:
        nonlocal max_running
        while not sampler_stop:
            max_running = max(
                max_running,
                sum(1 for bots in registry.values() for bot in bots if bot.started),
            )
            await asyncio.sleep(0.01)

    sampler = asyncio.create_task(sample_bots())
    try:
        for name in names:
            running[name] = await start_cluster_node(
                tmp_path, name, urls, ports[name], registry
            )

        def active() -> list[RunningNode]:
            return [rn for rn in running.values() if rn.node.is_active_leader]

        def leader_up() -> bool:
            leaders = active()
            return (
                len(leaders) == 1
                and leaders[0].node._bot is not None
                and any(bot.started for bot in registry.get(leaders[0].name, []))
            )

        assert await wait_until(leader_up), "no single leader with a running bot was elected"
        leader = active()[0]
        followers = [rn for rn in running.values() if rn is not leader]
        assert leader.node.term >= 1
        assert leader.node._snapshot.empty
        assert registry[leader.name][-1].token == "test-token"
        for follower in followers:
            assert follower.node._bot is None
            assert not registry.get(follower.name)

        # write to the leader's SQLite: must reach followers via snapshot
        db = Database(leader.config.db_path)
        await db.connect()
        await db.set_meta("cluster_test", "v1")
        await db.close()

        assert await wait_until(
            lambda: leader.node._snapshot.key() > (0, 0)
            and all(
                f.node._snapshot.key() == leader.node._snapshot.key() for f in followers
            )
        ), "followers did not receive the first snapshot"
        first_key = leader.node._snapshot.key()
        for follower in followers:
            assert read_meta(follower.node.snapshot_db_path, "cluster_test") == "v1"

        # second write → new snapshot sequence
        db = Database(leader.config.db_path)
        await db.connect()
        await db.set_meta("cluster_test2", "v2")
        await db.close()
        assert await wait_until(
            lambda: leader.node._snapshot.key() > first_key
            and all(
                f.node._snapshot.key() == leader.node._snapshot.key() for f in followers
            )
        ), "followers did not receive the updated snapshot"
        for follower in followers:
            assert read_meta(follower.node.snapshot_db_path, "cluster_test2") == "v2"

        old_term = leader.node.term
        old_name = leader.name
        # stop the node hosting the bot (as if the old "main server" went down)
        await stop_cluster_node(leader)
        del running[old_name]
        assert registry[old_name][-1].closed is True

        def new_leader_up() -> bool:
            leaders = active()
            return (
                len(leaders) == 1
                and leaders[0].node.term > old_term
                and leaders[0].node._bot is not None
                and bool(registry.get(leaders[0].name))
                and registry[leaders[0].name][-1].started
            )

        assert await wait_until(new_leader_up), "remaining nodes did not elect a new leader"
        new_leader = active()[0]
        assert new_leader.name != old_name
        other = next(rn for rn in running.values() if rn is not new_leader)
        # new leader restored the latest replicated SQLite before starting the bot
        assert read_meta(new_leader.config.db_path, "cluster_test") == "v1"
        assert read_meta(new_leader.config.db_path, "cluster_test2") == "v2"
        assert new_leader.node._bot is not None
        # new leader publishes a snapshot in its own term; the other node stores it
        assert await wait_until(
            lambda: new_leader.node._snapshot.term == new_leader.node.term
            and other.node._snapshot.key() == new_leader.node._snapshot.key()
        ), "new leader snapshot did not reach the other node"
        assert read_meta(other.node.snapshot_db_path, "cluster_test2") == "v2"

        # old host comes back: must rejoin as follower and catch up on snapshots
        running[old_name] = await start_cluster_node(
            tmp_path, old_name, urls, ports[old_name], registry
        )
        rejoined = running[old_name]
        assert await wait_until(
            lambda: rejoined.node.role == ROLE_FOLLOWER
            and rejoined.node.leader_name == new_leader.name
            and rejoined.node._snapshot.key() == new_leader.node._snapshot.key()
        ), "restarted node did not rejoin as follower / catch up on snapshots"
        assert rejoined.node._bot is None
        assert all(not bot.started for bot in registry[old_name][-1:])
        # it must stay a follower and never start a second bot
        await asyncio.sleep(0.6)
        assert [rn.name for rn in active()] == [new_leader.name]
        assert len(registry[old_name]) == 1
        assert rejoined.node._bot is None
        assert max_running <= 1, "more than one node ran the bot at the same time"
    finally:
        sampler_stop = True
        sampler.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sampler
        for rn in list(running.values()):
            with contextlib.suppress(Exception):
                await stop_cluster_node(rn)


async def test_cluster_node_without_lead_flag_never_hosts_bot(tmp_path: Path):
    names = ["alpha", "beta", "gamma"]
    ports = dict(zip(names, free_ports(3)))
    urls = {name: f"http://127.0.0.1:{ports[name]}" for name in names}
    registry: dict[str, list[FakeBot]] = {}
    running: dict[str, RunningNode] = {}
    try:
        running["alpha"] = await start_cluster_node(
            tmp_path, "alpha", urls, ports["alpha"], registry
        )
        running["beta"] = await start_cluster_node(
            tmp_path, "beta", urls, ports["beta"], registry
        )
        running["gamma"] = await start_cluster_node(
            tmp_path,
            "gamma",
            urls,
            ports["gamma"],
            registry,
            token="",
            bot_cluster_can_lead=False,
        )
        gamma = running["gamma"]
        assert gamma.node.can_lead is False

        def leader_up() -> bool:
            leaders = [rn for rn in running.values() if rn.node.is_active_leader]
            return (
                len(leaders) == 1
                and leaders[0].name in ("alpha", "beta")
                and leaders[0].node._bot is not None
                and bool(registry.get(leaders[0].name))
                and registry[leaders[0].name][-1].started
            )

        assert await wait_until(leader_up), "a leading node was not elected"
        leader = next(rn for rn in running.values() if rn.node.is_active_leader)
        assert await wait_until(
            lambda: gamma.node.leader_name == leader.name
            and gamma.node.role == ROLE_FOLLOWER
        )
        assert gamma.node._bot is None
        assert not registry.get("gamma")

        # kill the leader: the voter node's vote lets the other node take over
        await stop_cluster_node(leader)
        del running[leader.name]
        survivor = next(rn for rn in running.values() if rn.name != "gamma")

        assert await wait_until(
            lambda: survivor.node.is_active_leader
            and survivor.node._bot is not None
            and bool(registry.get(survivor.name))
            and registry[survivor.name][-1].started
        ), "surviving node did not take over with the voter's vote"
        assert survivor.node.role == ROLE_LEADER
        assert gamma.node._bot is None
        assert gamma.node.role == ROLE_FOLLOWER
        assert not registry.get("gamma")
        await asyncio.sleep(0.4)
        assert gamma.node._bot is None
        assert not registry.get("gamma")
    finally:
        for rn in list(running.values()):
            with contextlib.suppress(Exception):
                await stop_cluster_node(rn)


async def test_cluster_leader_steps_down_when_it_loses_contact(tmp_path: Path):
    names = ["alpha", "beta", "gamma"]
    ports = dict(zip(names, free_ports(3)))
    urls = {name: f"http://127.0.0.1:{ports[name]}" for name in names}
    registry: dict[str, list[FakeBot]] = {}
    running: dict[str, RunningNode] = {}
    try:
        for name in names:
            running[name] = await start_cluster_node(
                tmp_path,
                name,
                urls,
                ports[name],
                registry,
                bot_cluster_solo_fallback=False,
            )

        def leader_up() -> bool:
            leaders = [rn for rn in running.values() if rn.node.is_active_leader]
            return (
                len(leaders) == 1
                and leaders[0].node._bot is not None
                and bool(registry.get(leaders[0].name))
                and registry[leaders[0].name][-1].started
            )

        assert await wait_until(leader_up), "no leader with a running bot was elected"
        leader = next(rn for rn in running.values() if rn.node.is_active_leader)
        # cut the leader off from both followers (it keeps running, alone)
        for rn in [item for item in running.values() if item is not leader]:
            await stop_cluster_node(rn)
            del running[rn.name]

        # without quorum the leader must stop hosting the bot (no split brain)
        assert await wait_until(
            lambda: not leader.node.is_active_leader and leader.node.role != ROLE_LEADER,
            timeout=3.0,
        ), "isolated leader did not step down"
        assert await wait_until(
            lambda: leader.node._bot is None
            and registry[leader.name][-1].closed
            and not registry[leader.name][-1].started,
            timeout=3.0,
        ), "isolated leader did not close its bot"
        # with BOT_CLUSTER_SOLO_FALLBACK=0 it keeps trying elections but can
        # never reach quorum alone
        await asyncio.sleep(0.5)
        assert leader.node.is_active_leader is False
        assert leader.node._solo is False
        assert leader.node._bot is None
        assert len(registry[leader.name]) == 1
    finally:
        for rn in list(running.values()):
            with contextlib.suppress(Exception):
                await stop_cluster_node(rn)


async def test_cluster_minority_node_does_not_become_leader(tmp_path: Path):
    names = ["alpha", "beta", "gamma"]
    ports = dict(zip(names, free_ports(3)))
    # only alpha listens; beta/gamma ports stay closed (unreachable peers)
    urls = {name: f"http://127.0.0.1:{ports[name]}" for name in names}
    registry: dict[str, list[FakeBot]] = {}
    running = await start_cluster_node(
        tmp_path,
        "alpha",
        urls,
        ports["alpha"],
        registry,
        bot_cluster_solo_fallback=False,
    )
    try:
        assert await wait_until(lambda: running.node.term >= 1, timeout=5.0)
        await asyncio.sleep(1.2)
        assert running.node.is_active_leader is False
        assert running.node.role != ROLE_LEADER
        assert running.node._solo is False
        assert running.node._bot is None
        assert not registry.get("alpha")
        status = running.node.status_payload()
        assert status["active_leader"] is False
        assert status["quorum"] == 2
        assert status["solo"] is False
    finally:
        await stop_cluster_node(running)


async def test_cluster_lone_node_hosts_bot_with_solo_fallback(tmp_path: Path):
    names = ["alpha", "beta", "gamma"]
    ports = dict(zip(names, free_ports(3)))
    # only alpha listens; beta/gamma ports stay closed (unreachable peers)
    urls = {name: f"http://127.0.0.1:{ports[name]}" for name in names}
    registry: dict[str, list[FakeBot]] = {}
    alpha = await start_cluster_node(
        tmp_path, "alpha", urls, ports["alpha"], registry
    )
    beta: RunningNode | None = None
    try:
        started_at = time.monotonic()

        def solo_up() -> bool:
            bots = registry.get("alpha") or []
            return (
                alpha.node.is_active_leader
                and alpha.node._solo is True
                and alpha.node._bot is not None
                and bool(bots)
                and bots[-1].started
            )

        assert await wait_until(solo_up, timeout=10.0), (
            "lone node did not host the bot with the solo fallback"
        )
        # the grace period was respected before hosting alone
        assert time.monotonic() - started_at >= alpha.node.solo_grace * 0.9
        assert alpha.node.leader_name == "alpha"
        assert alpha.node.term >= 1
        assert registry["alpha"][-1].token == "test-token"
        assert alpha.node.status_payload()["solo"] is True

        # while alone it does not keep inflating the term with failed elections
        solo_term = alpha.node.term
        await asyncio.sleep(0.35)
        assert alpha.node.term == solo_term
        assert alpha.node.is_active_leader and alpha.node._solo is True

        # the solo leader still publishes snapshots of its database
        db = Database(alpha.config.db_path)
        await db.connect()
        await db.set_meta("solo_test", "v1")
        await db.close()
        assert await wait_until(
            lambda: alpha.node._snapshot.key() > (0, 0)
            and alpha.node._snapshot.source == "alpha",
            timeout=5.0,
        ), "solo leader did not publish a snapshot"

        # another node comes back: it follows the solo leader, which confirms
        # quorum again and leaves solo mode (single bot the whole time)
        beta = await start_cluster_node(tmp_path, "beta", urls, ports["beta"], registry)
        assert await wait_until(
            lambda: alpha.node._solo is False
            and alpha.node.is_active_leader
            and beta.node.role == ROLE_FOLLOWER
            and beta.node.leader_name == "alpha"
            and beta.node._snapshot.key() == alpha.node._snapshot.key(),
            timeout=5.0,
        ), "returning node did not restore quorum for the solo leader"
        assert beta.node._bot is None
        assert not registry.get("beta")
        assert alpha.node._bot is not None
        assert registry["alpha"][-1].started
        assert read_meta(beta.node.snapshot_db_path, "solo_test") == "v1"

        await asyncio.sleep(0.4)
        assert alpha.node.is_active_leader and alpha.node._solo is False
        assert beta.node._bot is None
        assert len(registry.get("alpha", [])) == 1
    finally:
        if beta is not None:
            with contextlib.suppress(Exception):
                await stop_cluster_node(beta)
        with contextlib.suppress(Exception):
            await stop_cluster_node(alpha)


async def test_cluster_lost_quorum_leader_resumes_alone_then_returns_to_quorum(
    tmp_path: Path,
):
    names = ["alpha", "beta", "gamma"]
    ports = dict(zip(names, free_ports(3)))
    urls = {name: f"http://127.0.0.1:{ports[name]}" for name in names}
    registry: dict[str, list[FakeBot]] = {}
    running: dict[str, RunningNode] = {}
    try:
        for name in names:
            running[name] = await start_cluster_node(
                tmp_path, name, urls, ports[name], registry
            )

        def active() -> list[RunningNode]:
            return [rn for rn in running.values() if rn.node.is_active_leader]

        def leader_up() -> bool:
            leaders = active()
            return (
                len(leaders) == 1
                and leaders[0].node._bot is not None
                and bool(registry.get(leaders[0].name))
                and registry[leaders[0].name][-1].started
            )

        assert await wait_until(leader_up), "no leader with a running bot was elected"
        leader = active()[0]
        survivor = next(rn for rn in running.values() if rn is not leader)
        # cut the leader off from both followers (it keeps running, alone)
        for rn in [item for item in running.values() if item is not leader]:
            await stop_cluster_node(rn)
            del running[rn.name]

        # the isolated leader first steps down (short outages stay safe) ...
        assert await wait_until(
            lambda: not leader.node.is_active_leader and leader.node.role != ROLE_LEADER,
            timeout=3.0,
        ), "isolated leader did not step down"
        assert await wait_until(
            lambda: leader.node._bot is None
            and registry[leader.name][-1].closed
            and not registry[leader.name][-1].started,
            timeout=3.0,
        ), "isolated leader did not close its bot"

        # ... then, still alone after the grace period, it resumes hosting alone
        def solo_up() -> bool:
            bots = registry.get(leader.name) or []
            return (
                leader.node.is_active_leader
                and leader.node._solo is True
                and leader.node._bot is not None
                and len(bots) >= 2
                and bots[-1].started
            )

        assert await wait_until(solo_up, timeout=10.0), (
            "lonely node did not resume hosting the bot with the solo fallback"
        )
        solo_term = leader.node.term
        await asyncio.sleep(0.25)
        assert leader.node.term == solo_term
        assert leader.node.is_active_leader and leader.node._solo is True

        # a follower comes back: it follows the solo leader, which confirms
        # quorum again and leaves solo mode
        running[survivor.name] = await start_cluster_node(
            tmp_path, survivor.name, urls, ports[survivor.name], registry
        )
        returning = running[survivor.name]
        assert await wait_until(
            lambda: leader.node._solo is False
            and leader.node.is_active_leader
            and returning.node.role == ROLE_FOLLOWER
            and returning.node.leader_name == leader.name,
            timeout=5.0,
        ), "returning follower did not restore quorum for the solo leader"
        assert returning.node._bot is None
        assert not registry.get(returning.name)
        assert leader.node._bot is not None
        assert registry[leader.name][-1].started
        assert len(active()) == 1 and active()[0] is leader
    finally:
        for rn in list(running.values()):
            with contextlib.suppress(Exception):
                await stop_cluster_node(rn)
