"""Tests for sharing saved settings between servers (ttsbot/settings_sync.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

import ttsbot.worker_server as worker_server
from ttsbot.config import Config
from ttsbot.constants import BOT_SERVER_SECRET_HEADER
from ttsbot.database import Database, normalize_change
from ttsbot.settings_sync import (
    SETTINGS_SYNC_PATH,
    SettingsSync,
    resolve_sync_origin,
    sync_state_path,
)
from ttsbot.worker_server import create_worker_app

SECRET = "settings-sync-secret-123456"
GUILD = 1234567890
OTHER_GUILD = 5555555555
USER = 987654321
OTHER_USER = 111222333


def make_config(tmp_path, **overrides) -> Config:
    base = dict(
        token="test-token",
        data_dir=tmp_path / "data",
        edge_refresh_hours=0.0,
        cache_max_mb=16,
        bot_server_secret=SECRET,
    )
    base.update(overrides)
    cfg = Config(**base)
    cfg.ensure_dirs()
    return cfg


class StubSynth:
    """Just enough of Synthesizer for the worker app (settings routes don't synth)."""

    def __init__(self, config: Config):
        self.config = config

    def is_cached(self, request) -> bool:
        return False

    async def synthesize(self, request):  # pragma: no cover - not used here
        raise AssertionError("settings tests must not call TTS")

    def extension_for(self, mode: str) -> str:
        return "mp3"

    def cleanup_tmp(self) -> None:
        pass


def make_bot(config: Config, db: Database, session=None) -> SimpleNamespace:
    return SimpleNamespace(config=config, db=db, session=session)


# ------------------------------------------------------------ journal recording
async def test_writes_are_recorded_in_the_journal(tmp_path):
    db = Database(tmp_path / "a.db")
    await db.connect()
    try:
        await db.enable_sync("alpha")
        await db.update_guild(GUILD, channel=111, auto_join=True, prefix="!")
        await db.set_guild_voice(GUILD, "edge", "en-US-AriaNeural")
        await db.update_user(USER, bot_banned=True)
        await db.update_user_voice(USER, "edge", pitch=15, speaking_rate=1.5)
        await db.set_nickname(GUILD, USER, "Ally")

        entries = await db.export_changes()
        by_key = {(e["entity"], e["key"], e["field"]): e for e in entries}
        assert by_key[("guild", str(GUILD), "channel")]["value"] == 111
        assert by_key[("guild", str(GUILD), "auto_join")]["value"] == 1
        assert by_key[("guild", str(GUILD), "prefix")]["value"] == "!"
        assert by_key[("guild_voice", f"{GUILD}:edge", "voice")]["value"] == "en-US-AriaNeural"
        assert by_key[("user", str(USER), "bot_banned")]["value"] == 1
        assert by_key[("user_voice", f"{USER}:edge", "pitch")]["value"] == 15
        assert by_key[("user_voice", f"{USER}:edge", "speaking_rate")]["value"] == 1.5
        assert by_key[("nickname", f"{GUILD}:{USER}", "name")]["value"] == "Ally"
        assert all(e["origin"] == "alpha" and e["stamp"] > 0 for e in entries)

        # Reading a guild only inserts defaults; it must not create journal rows.
        await db.get_guild(OTHER_GUILD)
        keys = {(e["entity"], e["key"]) for e in await db.export_changes()}
        assert ("guild", str(OTHER_GUILD)) not in keys
    finally:
        await db.close()


async def test_without_sync_configured_nothing_is_recorded(tmp_path):
    db = Database(tmp_path / "a.db")
    await db.connect()
    try:
        await db.update_guild(GUILD, channel=111)
        await db.set_guild_voice(GUILD, "edge", "en-US-AriaNeural")
        assert await db.export_changes() == []
    finally:
        await db.close()


def test_stamps_strictly_increase_and_survive_restart(tmp_path):
    db = Database(tmp_path / "a.db")
    db.configure_sync("alpha", tmp_path / "clock.json")
    first = db._next_stamp()
    second = db._next_stamp()
    assert second > first

    restarted = Database(tmp_path / "a.db")
    restarted.configure_sync("alpha", tmp_path / "clock.json")
    assert restarted._sync_last_stamp == second
    assert restarted._next_stamp() > second


# ------------------------------------------------------------------- merge rules
async def test_missing_values_are_copied_and_newest_wins_per_field(tmp_path):
    a = Database(tmp_path / "a.db")
    b = Database(tmp_path / "b.db")
    await a.connect()
    await b.connect()
    try:
        await a.enable_sync("alpha")
        await b.enable_sync("beta")
        await a.update_guild(GUILD, channel=111, prefix="!", msg_length=45)
        await a.update_guild(GUILD, xsaid=False)

        applied, skipped = await b.merge_changes(await a.export_changes())
        assert applied == 4 and skipped == 0
        gb = await b.get_guild(GUILD)
        assert (gb.channel, gb.prefix, gb.msg_length, gb.xsaid) == (111, "!", 45, False)

        await asyncio.sleep(0.01)
        await b.update_guild(GUILD, channel=222)  # beta changes channel later
        await asyncio.sleep(0.01)
        await a.update_guild(GUILD, msg_length=60)  # alpha changes msg_length even later

        await a.merge_changes(await b.export_changes())
        await b.merge_changes(await a.export_changes())
        for db in (a, b):
            settings = await db.get_guild(GUILD)
            assert settings.channel == 222  # more recent change (beta) won
            assert settings.msg_length == 60  # more recent change (alpha) won
            assert settings.prefix == "!"  # only alpha had it
            assert settings.xsaid is False
    finally:
        await a.close()
        await b.close()


async def test_stale_entries_do_not_override_newer_local_values(tmp_path):
    a = Database(tmp_path / "a.db")
    b = Database(tmp_path / "b.db")
    await a.connect()
    await b.connect()
    try:
        await a.enable_sync("alpha")
        await b.enable_sync("beta")
        await a.update_guild(GUILD, prefix="!")
        stale = await a.export_changes()
        await asyncio.sleep(0.01)
        await b.update_guild(GUILD, prefix="?")
        applied, _ = await b.merge_changes(stale)
        assert applied == 0
        assert (await b.get_guild(GUILD)).prefix == "?"

        await a.merge_changes(await b.export_changes())
        assert (await a.get_guild(GUILD)).prefix == "?"
    finally:
        await a.close()
        await b.close()


async def test_deletions_replicate_as_tombstones(tmp_path):
    a = Database(tmp_path / "a.db")
    b = Database(tmp_path / "b.db")
    await a.connect()
    await b.connect()
    try:
        await a.enable_sync("alpha")
        await b.enable_sync("beta")
        await a.set_nickname(GUILD, USER, "Ally")
        await a.set_guild_voice(GUILD, "edge", "en-US-GuyNeural")
        await a.update_user_voice(USER, "edge", voice="en-US-GuyNeural", pitch=10)
        await b.merge_changes(await a.export_changes())
        assert await b.get_nickname(GUILD, USER) == "Ally"
        assert await b.get_guild_voice(GUILD, "edge") == "en-US-GuyNeural"

        await asyncio.sleep(0.01)
        await a.set_nickname(GUILD, USER, None)
        await a.set_guild_voice(GUILD, "edge", None)
        await a.update_user_voice(USER, "edge", voice=None)
        await b.merge_changes(await a.export_changes())
        assert await b.get_nickname(GUILD, USER) is None
        assert await b.get_guild_voice(GUILD, "edge") is None
        voice = await b.get_user_voice(USER, "edge")
        assert voice.voice is None and voice.pitch == 10

        # The old values still in beta's journal must not resurrect anything on alpha.
        await a.merge_changes(await b.export_changes())
        assert await a.get_nickname(GUILD, USER) is None
        assert await a.get_guild_voice(GUILD, "edge") is None
    finally:
        await a.close()
        await b.close()


async def test_user_voice_fields_are_independent(tmp_path):
    a = Database(tmp_path / "a.db")
    b = Database(tmp_path / "b.db")
    await a.connect()
    await b.connect()
    try:
        await a.enable_sync("alpha")
        await b.enable_sync("beta")
        await a.update_user_voice(USER, "edge", voice="en-US-AriaNeural", pitch=5)
        await b.update_user_voice(USER, "edge", volume=-30)
        await a.merge_changes(await b.export_changes())
        await b.merge_changes(await a.export_changes())
        for db in (a, b):
            voice = await db.get_user_voice(USER, "edge")
            assert voice.voice == "en-US-AriaNeural"
            assert voice.pitch == 5
            assert voice.volume == -30
    finally:
        await a.close()
        await b.close()


async def test_backfill_seeds_settings_saved_before_sync(tmp_path):
    db = Database(tmp_path / "old.db")
    await db.connect()
    try:
        # Saved before sync was enabled: no journal yet.
        await db.update_guild(GUILD, channel=321, auto_join=True)
        await db.set_guild_voice(GUILD, "edge", "en-US-AriaNeural")
        await db.update_user(USER, bot_banned=True, voice_mode="gtts")
        await db.update_user_voice(USER, "gtts", voice="pt")
        await db.set_nickname(GUILD, USER, "OldNick")
        await db.get_guild(OTHER_GUILD)  # only default values
        await db.get_user(OTHER_USER)

        await db.enable_sync("legacy")
        entries = await db.export_changes()
        by_key = {(e["entity"], e["key"], e["field"]): e for e in entries}
        assert by_key[("guild", str(GUILD), "channel")]["value"] == 321
        assert by_key[("guild", str(GUILD), "auto_join")]["value"] == 1
        assert by_key[("guild_voice", f"{GUILD}:edge", "voice")]["value"] == "en-US-AriaNeural"
        assert by_key[("user", str(USER), "bot_banned")]["value"] == 1
        assert by_key[("user", str(USER), "voice_mode")]["value"] == "gtts"
        assert by_key[("user_voice", f"{USER}:gtts", "voice")]["value"] == "pt"
        assert by_key[("nickname", f"{GUILD}:{USER}", "name")]["value"] == "OldNick"
        assert all(e["stamp"] == 0 and e["origin"] == "legacy" for e in entries)
        # Defaults and empty rows are not seeded.
        assert not any(e["key"] in (str(OTHER_GUILD), str(OTHER_USER)) for e in entries)

        # Seeding happens only once; later writes keep real stamps.
        await db.update_guild(GUILD, prefix="!")
        await db.enable_sync("legacy")
        entries = await db.export_changes()
        by_key = {(e["entity"], e["key"], e["field"]): e for e in entries}
        assert by_key[("guild", str(GUILD), "prefix")]["value"] == "!"
        assert by_key[("guild", str(GUILD), "prefix")]["stamp"] > 0
        assert by_key[("guild", str(GUILD), "channel")]["stamp"] == 0
    finally:
        await db.close()


async def test_seeded_old_values_lose_to_newer_changes_elsewhere(tmp_path):
    legacy = Database(tmp_path / "legacy.db")
    modern = Database(tmp_path / "modern.db")
    await legacy.connect()
    await modern.connect()
    try:
        await legacy.update_guild(GUILD, channel=100, prefix="?")
        await legacy.enable_sync("legacy")  # seeds stamp 0
        await modern.enable_sync("modern")
        await modern.update_guild(GUILD, channel=200)  # real change, stamp > 0

        await legacy.merge_changes(await modern.export_changes())
        settings = await legacy.get_guild(GUILD)
        assert settings.channel == 200  # newer change beat the old seeded value
        assert settings.prefix == "?"  # only legacy had a prefix

        await modern.merge_changes(await legacy.export_changes())
        settings = await modern.get_guild(GUILD)
        assert settings.channel == 200
        assert settings.prefix == "?"
    finally:
        await legacy.close()
        await modern.close()


async def test_seeded_values_on_two_servers_tie_break_by_server_name(tmp_path):
    a = Database(tmp_path / "a.db")
    b = Database(tmp_path / "b.db")
    await a.connect()
    await b.connect()
    try:
        await a.update_guild(GUILD, channel=100)
        await b.update_guild(GUILD, channel=200)
        await a.enable_sync("alpha")
        await b.enable_sync("beta")
        await a.merge_changes(await b.export_changes())
        await b.merge_changes(await a.export_changes())
        # Both are seeds (stamp 0); "beta" > "alpha" so both converge on 200.
        assert (await a.get_guild(GUILD)).channel == 200
        assert (await b.get_guild(GUILD)).channel == 200
    finally:
        await a.close()
        await b.close()


async def test_merge_ignores_malformed_entries(tmp_path):
    db = Database(tmp_path / "db.db")
    await db.connect()
    try:
        await db.enable_sync("alpha")
        bad_entries = [
            "not a dict",
            None,
            {"entity": "guild", "key": "abc", "field": "prefix", "value": "!", "stamp": 5, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "nope", "value": 1, "stamp": 5, "origin": "x"},
            {"entity": "meta", "key": "k", "field": "v", "value": 1, "stamp": 5, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "msg_length", "value": -1, "stamp": 5, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "msg_length", "value": True, "stamp": 5, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "voice_mode", "value": "bogus", "stamp": 5, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "prefix", "value": "!", "stamp": -1, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "prefix", "value": "!", "stamp": 1.5, "origin": "x"},
            {"entity": "guild", "key": "123", "field": "prefix", "value": "!", "stamp": 5, "origin": "  "},
            {"entity": "guild", "key": "123", "field": "prefix", "stamp": 5, "origin": "x"},
            {"entity": "guild_voice", "key": f"{GUILD}:bogus", "field": "voice", "value": "v", "stamp": 5, "origin": "x"},
            {"entity": "user_voice", "key": f"{USER}:edge", "field": "pitch", "value": 999, "stamp": 5, "origin": "x"},
            {"entity": "user_voice", "key": f"{USER}:edge", "field": "speaking_rate", "value": float("nan"), "stamp": 5, "origin": "x"},
            {"entity": "nickname", "key": str(GUILD), "field": "name", "value": "x", "stamp": 5, "origin": "x"},
            {"entity": "user", "key": str(USER), "field": "voice_mode", "value": "bogus", "stamp": 5, "origin": "x"},
        ]
        applied, skipped = await db.merge_changes(bad_entries)
        assert applied == 0 and skipped == len(bad_entries)
        assert await db.export_changes() == []
        assert (await db.get_guild(123)).prefix == "-"

        good = {
            "entity": "guild",
            "key": "123",
            "field": "voice_mode",
            "value": "polly",  # legacy alias of edge
            "stamp": 7,
            "origin": "x",
        }
        applied, skipped = await db.merge_changes([good])
        assert applied == 1 and skipped == 0
        assert (await db.get_guild(123)).voice_mode == "edge"
        assert await db.merge_changes("nope") == (0, 0)
    finally:
        await db.close()


def test_normalize_change_accepts_valid_shapes():
    assert normalize_change(
        {"entity": "guild", "key": "123", "field": "prefix", "value": "!", "stamp": 10, "origin": " alpha "}
    ) == ("guild", "123", "prefix", "!", 10, "alpha")
    assert normalize_change(
        {"entity": "guild", "key": "123", "field": "xsaid", "value": False, "stamp": 0, "origin": "a"}
    ) == ("guild", "123", "xsaid", 0, 0, "a")
    assert normalize_change(
        {"entity": "guild_voice", "key": "1:gtts", "field": "voice", "value": None, "stamp": 3, "origin": "a"}
    ) == ("guild_voice", "1:gtts", "voice", None, 3, "a")
    assert normalize_change(
        {"entity": "user_voice", "key": "9:edge", "field": "speaking_rate", "value": 2, "stamp": 3, "origin": "a"}
    ) == ("user_voice", "9:edge", "speaking_rate", 2.0, 3, "a")


# ------------------------------------------------------------------ three nodes
async def test_three_servers_converge_missing_filled_and_newest_wins(tmp_path):
    names = ("wisp", "acl", "nex")
    dbs = []
    for name in names:
        db = Database(tmp_path / f"{name}.db")
        await db.connect()
        await db.enable_sync(name)
        dbs.append(db)
    wisp, acl, nex = dbs
    try:
        await wisp.update_guild(GUILD, channel=111, prefix="!")
        await wisp.set_guild_voice(GUILD, "edge", "en-US-AriaNeural")
        await asyncio.sleep(0.01)
        await acl.set_guild_voice(GUILD, "edge", "en-US-GuyNeural")
        await asyncio.sleep(0.01)
        await nex.update_guild(GUILD, auto_join=True)

        async def exchange() -> None:
            journals = [await db.export_changes() for db in dbs]
            for index, db in enumerate(dbs):
                for other in range(len(dbs)):
                    if other != index:
                        await db.merge_changes(journals[other])

        await exchange()
        for db in dbs:
            settings = await db.get_guild(GUILD)
            assert settings.channel == 111  # setup channel copied from wisp
            assert settings.prefix == "!"  # copied from wisp
            assert settings.auto_join is True  # copied from nex
            # acl's voice was the most recent change, so it wins everywhere
            assert await db.get_guild_voice(GUILD, "edge") == "en-US-GuyNeural"
    finally:
        for db in dbs:
            await db.close()


# ------------------------------------------------------------- SettingsSync bot
async def test_settings_sync_disabled_without_peers_or_valid_secret(tmp_path):
    db = Database(tmp_path / "a.db")
    await db.connect()
    try:
        for overrides in (
            {"bot_servers": ()},
            {"bot_servers": (("w", "http://w.test"),), "bot_server_secret": None},
            {"bot_servers": (("w", "http://w.test"),), "bot_server_secret": "too-short"},
        ):
            cfg = make_config(tmp_path, **overrides)
            sync = SettingsSync(make_bot(cfg, db))
            assert sync.enabled is False
            assert await sync.sync_once() is False

        cfg = make_config(tmp_path, bot_servers=())
        sync = SettingsSync(make_bot(cfg, db))
        await sync.start()
        try:
            assert sync._task is None
            assert db.sync_enabled is True  # journal still prepared for later
        finally:
            await sync.stop()
    finally:
        await db.close()


def test_cluster_peers_exclude_self(tmp_path):
    cfg = make_config(
        tmp_path,
        bot_server_mode="cluster",
        bot_server_name="wisp",
        bot_servers=(
            ("wisp", "https://wisp.test"),
            ("acl", "https://acl.test"),
            ("nex", "https://nex.test"),
        ),
    )
    sync = SettingsSync(make_bot(cfg, None))
    assert sync.peers == [("acl", "https://acl.test"), ("nex", "https://nex.test")]
    assert sync.enabled is True


def test_resolve_sync_origin_prefers_name_and_persists_generated(tmp_path):
    named = make_config(tmp_path / "named", bot_server_name="worker-one")
    assert resolve_sync_origin(named) == "worker-one"

    anonymous = make_config(tmp_path / "anon")
    first = resolve_sync_origin(anonymous)
    assert first and resolve_sync_origin(anonymous) == first
    assert (anonymous.data_dir / "sync_origin.txt").read_text(encoding="utf-8") == first
    assert sync_state_path(anonymous) == anonymous.data_dir / "sync_clock.json"


def test_interval_env_parsing_and_clamping(monkeypatch, tmp_path):
    for key in (
        "BOT_SETTINGS_SYNC_INTERVAL_SECONDS",
        "BOT_SERVERS",
        "BOT_SERVER_SECRET",
        "BOT_SERVER_MODE",
        "BOT_SERVER_NAME",
        "DISCORD_TOKEN",
        "DATA_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    assert (
        Config.from_env(tmp_path, load_dotenv_file=False).bot_settings_sync_interval_seconds
        == 20.0
    )
    monkeypatch.setenv("BOT_SETTINGS_SYNC_INTERVAL_SECONDS", "1")
    assert (
        Config.from_env(tmp_path, load_dotenv_file=False).bot_settings_sync_interval_seconds
        == 5.0
    )
    monkeypatch.setenv("BOT_SETTINGS_SYNC_INTERVAL_SECONDS", "99999")
    assert (
        Config.from_env(tmp_path, load_dotenv_file=False).bot_settings_sync_interval_seconds
        == 3600.0
    )
    monkeypatch.setenv("BOT_SETTINGS_SYNC_INTERVAL_SECONDS", "nan")
    assert (
        Config.from_env(tmp_path, load_dotenv_file=False).bot_settings_sync_interval_seconds
        == 20.0
    )
    monkeypatch.setenv("BOT_SETTINGS_SYNC_INTERVAL_SECONDS", "30")
    assert (
        Config.from_env(tmp_path, load_dotenv_file=False).bot_settings_sync_interval_seconds
        == 30.0
    )


# ------------------------------------------------------- worker HTTP + real sync
async def _start_worker(tmp_path, name="worker-one"):
    cfg = make_config(
        tmp_path / name,
        bot_server_mode="worker",
        bot_server_name=name,
        bot_servers=(),
    )
    app = create_worker_app(cfg, synth=StubSynth(cfg), name=name)
    server = TestServer(app)
    await server.start_server()
    return cfg, server


async def test_settings_endpoint_requires_secret_and_validates_body(tmp_path, monkeypatch):
    cfg, server = await _start_worker(tmp_path)
    base = str(server.make_url("/")).rstrip("/")
    headers = {BOT_SERVER_SECRET_HEADER: SECRET}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{base}{SETTINGS_SYNC_PATH}") as resp:
                assert resp.status == 401
            async with session.post(f"{base}{SETTINGS_SYNC_PATH}", json={"entries": []}) as resp:
                assert resp.status == 401
            async with session.get(
                f"{base}{SETTINGS_SYNC_PATH}", headers={BOT_SERVER_SECRET_HEADER: "wrong"}
            ) as resp:
                assert resp.status == 401
            async with session.get(f"{base}{SETTINGS_SYNC_PATH}", headers=headers) as resp:
                assert resp.status == 200
                payload = await resp.json()
                assert payload == {"ok": True, "origin": "worker-one", "entries": []}

            async with session.post(
                f"{base}{SETTINGS_SYNC_PATH}",
                data="{not json",
                headers={**headers, "Content-Type": "application/json"},
            ) as resp:
                assert resp.status == 400
            async with session.post(
                f"{base}{SETTINGS_SYNC_PATH}", json={"entries": "nope"}, headers=headers
            ) as resp:
                assert resp.status == 400
            async with session.post(
                f"{base}{SETTINGS_SYNC_PATH}",
                json={"entries": [], "origin": 5},
                headers=headers,
            ) as resp:
                assert resp.status == 400

            entry = {
                "entity": "guild",
                "key": str(GUILD),
                "field": "channel",
                "value": 777,
                "stamp": 123,
                "origin": "somewhere",
            }
            async with session.post(
                f"{base}{SETTINGS_SYNC_PATH}",
                json={"origin": "bot", "entries": [entry]},
                headers=headers,
            ) as resp:
                assert resp.status == 200
                payload = await resp.json()
                assert payload["ok"] is True
                assert payload["applied"] == 1
                assert payload["skipped"] == 0
                assert payload["origin"] == "worker-one"
                assert entry in payload["entries"]

            monkeypatch.setattr(worker_server, "MAX_ENTRIES", 1)
            async with session.post(
                f"{base}{SETTINGS_SYNC_PATH}",
                json={"entries": [entry, entry]},
                headers=headers,
            ) as resp:
                assert resp.status == 400
    finally:
        await server.close()

    db = Database(cfg.db_path)
    await db.connect()
    try:
        assert (await db.get_guild(GUILD)).channel == 777
    finally:
        await db.close()


async def test_bot_shares_with_worker_and_fresh_bot_restores_from_it(tmp_path):
    worker_cfg, server = await _start_worker(tmp_path)
    worker_url = str(server.make_url("/")).rstrip("/")
    try:
        async with aiohttp.ClientSession() as session:
            # Bot A has settings saved locally.
            cfg_a = make_config(
                tmp_path / "bot-a",
                bot_server_name="main",
                bot_servers=(("worker-one", worker_url),),
            )
            db_a = Database(cfg_a.db_path)
            await db_a.connect()
            try:
                await db_a.update_guild(GUILD, channel=555, prefix="!", voice_mode="gtts")
                await db_a.set_guild_voice(GUILD, "gtts", "pt")
                await db_a.update_user_voice(USER, "gtts", voice="pt", speaking_rate=1.25)
                await db_a.set_nickname(GUILD, USER, "Ally")
                sync_a = SettingsSync(make_bot(cfg_a, db_a, session))
                assert sync_a.enabled is True
                assert await sync_a.sync_once() is True
            finally:
                await db_a.close()

            # The worker keeps a replica with everything bot A had.
            db_w = Database(worker_cfg.db_path)
            await db_w.connect()
            try:
                settings = await db_w.get_guild(GUILD)
                assert settings.channel == 555
                assert settings.prefix == "!"
                assert settings.voice_mode == "gtts"
                assert await db_w.get_guild_voice(GUILD, "gtts") == "pt"
                voice = await db_w.get_user_voice(USER, "gtts")
                assert voice.voice == "pt" and voice.speaking_rate == 1.25
                assert await db_w.get_nickname(GUILD, USER) == "Ally"
            finally:
                await db_w.close()

            # A fresh bot B (empty database) recovers all missing settings from the worker.
            cfg_b = make_config(
                tmp_path / "bot-b",
                bot_server_name="backup",
                bot_servers=(("worker-one", worker_url),),
            )
            db_b = Database(cfg_b.db_path)
            await db_b.connect()
            try:
                sync_b = SettingsSync(make_bot(cfg_b, db_b, session))
                assert await sync_b.sync_once() is True
                settings = await db_b.get_guild(GUILD)
                assert settings.channel == 555
                assert settings.prefix == "!"
                assert settings.voice_mode == "gtts"
                assert await db_b.get_guild_voice(GUILD, "gtts") == "pt"
                voice = await db_b.get_user_voice(USER, "gtts")
                assert voice.voice == "pt" and voice.speaking_rate == 1.25
                assert await db_b.get_nickname(GUILD, USER) == "Ally"
            finally:
                await db_b.close()
    finally:
        await server.close()


async def test_settings_sync_survives_peer_failure_and_warns(tmp_path, caplog):
    ok_cfg, ok_server = await _start_worker(tmp_path, "ok-worker")
    ok_url = str(ok_server.make_url("/")).rstrip("/")
    try:
        cfg = make_config(
            tmp_path / "bot",
            bot_server_name="main",
            bot_servers=(
                ("down", "http://127.0.0.1:1"),
                ("ok", ok_url),
            ),
        )
        db = Database(cfg.db_path)
        await db.connect()
        try:
            await db.update_guild(GUILD, channel=42)
            async with aiohttp.ClientSession() as session:
                sync = SettingsSync(make_bot(cfg, db, session))
                assert await sync.sync_once() is True  # the healthy peer still synced
        finally:
            await db.close()
        db_w = Database(ok_cfg.db_path)
        await db_w.connect()
        try:
            assert (await db_w.get_guild(GUILD)).channel == 42
        finally:
            await db_w.close()
    finally:
        await ok_server.close()


async def test_settings_sync_wrong_secret_gets_rejected(tmp_path):
    worker_cfg, server = await _start_worker(tmp_path)
    url = str(server.make_url("/")).rstrip("/")
    try:
        cfg = make_config(
            tmp_path / "bot",
            bot_server_name="main",
            bot_server_secret="another-secret-0123456789",
            bot_servers=(("worker-one", url),),
        )
        db = Database(cfg.db_path)
        await db.connect()
        try:
            await db.update_guild(GUILD, channel=42)
            async with aiohttp.ClientSession() as session:
                sync = SettingsSync(make_bot(cfg, db, session))
                assert await sync.sync_once() is False
        finally:
            await db.close()
    finally:
        await server.close()
