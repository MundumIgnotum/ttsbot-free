"""Shared pytest fixtures for the TTS Bot Free test-suite."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ttsbot.catalog import Catalog  # noqa: E402
from ttsbot.config import Config  # noqa: E402
from ttsbot.database import Database  # noqa: E402


def pytest_collection_modifyitems(config, items):
    if os.getenv("TTSBOT_ONLINE_TESTS") == "1":
        return
    skip_online = pytest.mark.skip(
        reason="online test: set TTSBOT_ONLINE_TESTS=1 to run live network tests"
    )
    for item in items:
        if "online" in item.keywords:
            item.add_marker(skip_online)


def _ffmpeg_path() -> str:
    configured = os.getenv("FFMPEG_PATH", "").strip()
    if configured:
        return configured
    found = shutil.which("ffmpeg")
    return found or "ffmpeg"


@pytest.fixture
def config(tmp_path) -> Config:
    cfg = Config(
        token="test-token",
        data_dir=tmp_path / "data",
        ffmpeg_path=_ffmpeg_path(),
        edge_refresh_hours=0.0,
    )
    cfg.ensure_dirs()
    return cfg


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "test.db")
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def catalog(tmp_path) -> Catalog:
    return Catalog(tmp_path / "catalog-data")
