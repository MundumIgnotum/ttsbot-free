"""Testes do catalogo estatico do site (docs/voices-data.js)."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from ttsbot.catalog import (
    DEFAULT_VOICES,
    ESPEAK_FALLBACK_VOICES,
    GTTS_LANGS,
    MODES,
    PITCH_RANGE,
    SPEAKING_RATE_INFO,
    TRANSLATION_LANGS,
    VOLUME_RANGE,
)

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "docs" / "voices-data.js"


def _load_builder():
    spec = importlib.util.spec_from_file_location(
        "build_site_catalog_under_test", ROOT / "scripts" / "build_site_catalog.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_voices_data_matches_generator():
    builder = _load_builder()
    rendered = builder.render_js(builder.build_catalog())
    assert OUTPUT.exists()
    assert OUTPUT.read_text(encoding="utf-8") == rendered


def test_payload_shape_matches_bot_catalog():
    builder = _load_builder()
    payload = builder.build_catalog()

    assert [item["value"] for item in payload["modes"]] == list(MODES)
    for item in payload["modes"]:
        assert item["label"] and item["description"]
    assert payload["defaults"] == {mode: DEFAULT_VOICES[mode] for mode in MODES}

    for mode in MODES:
        low, default, high, kind = SPEAKING_RATE_INFO[mode]
        rate = payload["speakingRate"][mode]
        assert (rate["min"], rate["default"], rate["max"]) == (low, default, high)
        assert rate["kind"] == kind.strip()
        assert rate["step"] > 0

    assert (payload["pitch"]["min"], payload["pitch"]["max"]) == PITCH_RANGE
    assert (payload["volume"]["min"], payload["volume"]["max"]) == VOLUME_RANGE
    assert payload["gttsLangs"] == [{"code": c, "name": n} for c, n in GTTS_LANGS.items()]
    assert payload["espeakVoices"] == list(ESPEAK_FALLBACK_VOICES)
    assert payload["translationLangs"] == [{"code": c, "name": n} for c, n in TRANSLATION_LANGS.items()]


def test_edge_voices_are_sorted_and_complete():
    builder = _load_builder()
    voices = builder.load_edge_voices()
    raw = json.loads((ROOT / "ttsbot" / "data" / "edge_voices.json").read_text(encoding="utf-8"))
    assert len(voices) == len(raw["voices"])
    keys = [(v["language"].lower(), v["locale"], v["id"]) for v in voices]
    assert keys == sorted(keys)
    assert all(v["id"] and v["locale"] and v["language"] and v["friendly_name"] for v in voices)
    assert any(v["id"] == DEFAULT_VOICES["edge"] for v in voices)


def test_committed_file_exposes_legere_voices_and_is_loaded_before_app():
    text = OUTPUT.read_text(encoding="utf-8")
    assert "window.LEGERE_VOICES = Object.freeze({" in text
    assert re.search(r"Object\.freeze\(\{.*\}\);\s*$", text, re.S)
    payload = _load_builder().build_catalog()
    assert len(payload["edgeVoices"]) >= 300

    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    voices_tag = html.find('src="voices-data.js"')
    app_tag = html.find('src="app.js"')
    assert voices_tag != -1 and app_tag != -1 and voices_tag < app_tag
