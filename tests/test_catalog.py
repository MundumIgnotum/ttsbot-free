"""Tests for the free voice/language catalogs."""

from __future__ import annotations

import json

import pytest

from ttsbot.catalog import (
    DEFAULT_MODE,
    DEFAULT_VOICES,
    ESPEAK_FALLBACK_VOICES,
    GTTS_LANGS,
    MODES,
    Catalog,
    default_voice,
    normalize_mode,
)


# ------------------------------------------------------------------- modes
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("edge", "edge"),
        ("EDGE", "edge"),
        ("neural", "edge"),
        ("ms", "edge"),
        ("microsoft", "edge"),
        ("polly", "edge"),
        ("gcloud", "edge"),
        ("google_cloud", "edge"),
        ("azure", "edge"),
        ("gtts", "gtts"),
        ("google", "gtts"),
        ("googletranslate", "gtts"),
        ("gtx", "gtts"),
        ("espeak", "espeak"),
        ("eSpeak-NG", "espeak"),
        ("espeak_ng", "espeak"),
        (" espeak ", "espeak"),
    ],
)
def test_normalize_mode(raw, expected):
    assert normalize_mode(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "unknown", "polly2"])
def test_normalize_mode_invalid(raw):
    assert normalize_mode(raw) is None


def test_defaults():
    assert DEFAULT_MODE == "edge"
    assert MODES == ("edge", "gtts", "espeak")
    assert DEFAULT_VOICES == {"edge": "en-US-AriaNeural", "gtts": "en", "espeak": "en"}
    assert default_voice("edge") == "en-US-AriaNeural"
    assert default_voice("gtts") == "en"
    assert default_voice("espeak") == "en"
    assert default_voice("something-else") == "en-US-AriaNeural"
    assert len(GTTS_LANGS) >= 60
    assert "en" in ESPEAK_FALLBACK_VOICES


# -------------------------------------------------------------- edge voices
def test_bundled_edge_voices_loaded(catalog):
    assert len(catalog.edge_voices) >= 300
    assert catalog.edge_by_id["en-us-arianeural"]["id"] == "en-US-AriaNeural"
    assert all(v["id"] and v["locale"] and v["language"] for v in catalog.edge_voices)
    # sorted by language/locale/id
    keys = [(v["language"].lower(), v["locale"], v["id"]) for v in catalog.edge_voices]
    assert keys == sorted(keys)


def test_custom_edge_voice_cache_file_is_used(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    payload = {
        "fetched_at": 0,
        "voices": [
            {
                "id": "xx-YY-TestNeural",
                "locale": "xx-YY",
                "gender": "Female",
                "language": "Testish",
                "friendly_name": "Microsoft Test Online (Natural) - Testish",
            }
        ],
    }
    (data_dir / "edge_voices.json").write_text(json.dumps(payload), encoding="utf-8")
    custom = Catalog(data_dir)
    assert [v["id"] for v in custom.edge_voices] == ["xx-YY-TestNeural"]
    assert custom.default_voice("edge") == "en-US-AriaNeural"
    # default voice is not in the custom list
    assert custom.resolve_voice("edge", "xx-YY-TestNeural") == "xx-YY-TestNeural"


def test_resolve_edge_voice(catalog):
    assert catalog.resolve_voice("edge", "en-US-AriaNeural") == "en-US-AriaNeural"
    assert catalog.resolve_voice("edge", "en-us-arianeural") == "en-US-AriaNeural"
    assert catalog.resolve_voice("edge", "AriaNeural") == "en-US-AriaNeural"
    assert catalog.resolve_voice("edge", "GuyNeural") == "en-US-GuyNeural"
    assert catalog.resolve_voice("edge", "en-US-Ari") == "en-US-AriaNeural"
    assert catalog.resolve_voice("edge", "Hollie Online") == "en-GB-HollieNeural"
    assert catalog.resolve_voice("edge", "en-US") is None  # ambiguous
    assert catalog.resolve_voice("edge", "definitely-not-a-voice") is None
    assert catalog.resolve_voice("edge", "") is None
    assert catalog.resolve_voice("edge", "   ") is None
    assert catalog.resolve_voice("edge", None) is None


def test_is_valid_voice(catalog):
    assert catalog.is_valid_voice("edge", "en-US-AriaNeural")
    assert catalog.is_valid_voice("edge", "EN-US-ARIANEURAL")
    assert not catalog.is_valid_voice("edge", "not-a-voice")
    assert catalog.is_valid_voice("gtts", "en")
    assert catalog.is_valid_voice("gtts", "PT-BR")
    assert not catalog.is_valid_voice("gtts", "xx")
    assert catalog.is_valid_voice("espeak", "en-us")
    assert not catalog.is_valid_voice("espeak", "xx-zz")
    assert not catalog.is_valid_voice("unknown", "en")


def test_resolve_gtts_voice(catalog):
    assert catalog.resolve_voice("gtts", "EN") == "en"
    assert catalog.resolve_voice("gtts", "pt-br") == "pt"
    assert catalog.resolve_voice("gtts", "Portuguese (Brazil)") == "pt"
    assert catalog.resolve_voice("gtts", " portuguese (portugal) ") == "pt-PT"
    assert catalog.resolve_voice("gtts", "klingon") is None
    assert catalog.resolve_voice("gtts", None) is None


def test_resolve_espeak_voice(catalog):
    assert catalog.resolve_voice("espeak", "en") == "en"
    assert catalog.resolve_voice("espeak", "EN-US") == "en-us"
    assert catalog.resolve_voice("espeak", "pt-br") == "pt-br"
    assert catalog.resolve_voice("espeak", "xx") is None
    assert catalog.resolve_voice("espeak", "") is None


def test_voice_display_and_label(catalog):
    assert (
        catalog.voice_display("edge", "en-US-AriaNeural")
        == "en-US-AriaNeural - English (United States) (Female)"
    )
    assert catalog.voice_display("edge", "unknown") == "unknown"
    assert catalog.voice_display("gtts", "pt") == "pt - Portuguese (Brazil)"
    assert catalog.voice_display("espeak", "en") == "en"
    assert catalog.voice_label("edge", "en-US-AriaNeural") == "en-US-AriaNeural"
    assert catalog.voice_label("gtts", "pt") == "Portuguese (Brazil)"
    assert catalog.voice_label("espeak", "en") == "en"


# ---------------------------------------------------------- translation langs
def test_resolve_translation_lang(catalog):
    assert catalog.resolve_translation_lang("pt") == "pt"
    assert catalog.resolve_translation_lang("PT") == "pt"
    assert catalog.resolve_translation_lang("Portuguese") == "pt"
    assert catalog.resolve_translation_lang("portuguese") == "pt"
    assert catalog.resolve_translation_lang("zh-cn") == "zh-CN"
    assert catalog.resolve_translation_lang("Chinese (Simplified)") == "zh-CN"
    assert catalog.resolve_translation_lang("klingon") is None
    assert catalog.resolve_translation_lang("") is None
    assert catalog.resolve_translation_lang(None) is None
    assert len(catalog.translation_langs) >= 100


# -------------------------------------------------------------------- pages
def test_edge_pages_cover_every_locale(catalog):
    pages = catalog.edge_pages()
    locales = {v["locale"] for v in catalog.edge_voices}
    assert len(pages) == len(locales)
    assert len(pages) > 100
    page_locales = [p[0] for p in pages]
    assert len(set(page_locales)) == len(page_locales)
    for locale, language, body in pages:
        assert locale and language
        assert body.startswith(f"**{language}** (`{locale}`)")
        assert len(body) < 4000
    assert catalog.edge_pages() is pages  # cached


def test_page_for_voice(catalog):
    pages = catalog.edge_pages()
    index = catalog.page_for_voice("edge", "en-US-AriaNeural")
    locale, _language, body = pages[index]
    assert locale == "en-US"
    assert "`en-US-AriaNeural`" in body
    assert catalog.page_for_voice("edge", "EN-US-ARIANEURAL") == index
    assert catalog.page_for_voice("gtts", "en") == 0
    assert catalog.page_for_voice("edge", "not-a-voice") == 0


# ------------------------------------------------------------- autocomplete
def test_autocomplete_edge(catalog):
    exact = catalog.autocomplete_voices("edge", "en-US-Aria")
    assert exact == [("en-US-AriaNeural — Female, English (United States)", "en-US-AriaNeural")]
    assert catalog.autocomplete_voices("edge", "zzzzzz") == []
    many = catalog.autocomplete_voices("edge", "en-")
    assert 0 < len(many) <= 25
    assert all(value.lower().startswith("en-") for _label, value in many)
    assert all(len(label) <= 100 and len(value) <= 100 for label, value in many)
    us = catalog.autocomplete_voices("edge", "en-US")
    assert any(value == "en-US-AriaNeural" for _label, value in us)
    empty = catalog.autocomplete_voices("edge", "")
    assert len(empty) == 25
    limited = catalog.autocomplete_voices("edge", "en-", limit=3)
    assert len(limited) == 3


def test_autocomplete_gtts_espeak_and_unknown(catalog):
    pt = catalog.autocomplete_voices("gtts", "pt")
    assert [value for _label, value in pt] == ["pt", "pt-PT"]
    assert pt[0][0] == "pt — Portuguese (Brazil)"
    en = catalog.autocomplete_voices("espeak", "en")
    values = [value for _label, value in en]
    assert values[0] == "en"
    assert "en-us" in values
    assert catalog.autocomplete_voices("espeak", "zzz") == []
    assert catalog.autocomplete_voices("unknown", "en") == []
    assert len(catalog.autocomplete_voices("gtts", "")) == 25


def test_autocomplete_translation_langs(catalog):
    assert catalog.autocomplete_translation_langs("port") == [("pt — Portuguese", "pt")]
    assert len(catalog.autocomplete_translation_langs("")) == 25
    assert catalog.autocomplete_translation_langs("zzzzz") == []
    assert all(len(label) <= 100 for label, _value in catalog.autocomplete_translation_langs(""))


def test_supported_voice_codes(catalog):
    gtts = list(catalog.supported_voice_codes("gtts"))
    assert set(gtts) == set(GTTS_LANGS)
    espeak = list(catalog.supported_voice_codes("espeak"))
    assert espeak == catalog.espeak_voices
    edge = list(catalog.supported_voice_codes("edge"))
    assert len(edge) == len(catalog.edge_voices)
