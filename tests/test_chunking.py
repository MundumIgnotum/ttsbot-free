"""Tests for the long-text chunker."""

from __future__ import annotations

from ttsbot.chunking import split_text


def test_empty_and_short_texts():
    assert split_text("", 10) == []
    assert split_text("   \n ", 10) == []
    assert split_text("hello", 10) == ["hello"]
    assert split_text("  hello  ", 5) == ["hello"]


def test_sentence_boundaries_preferred():
    assert split_text("One. Two. Three.", 10) == ["One. Two.", "Three."]
    assert split_text("One. Two. Three.", 8) == ["One.", "Two.", "Three."]


def test_paragraphs_split_on_newlines():
    chunks = split_text("First line\nSecond line\nThird line", 25)
    assert chunks
    assert all(len(c) <= 25 for c in chunks)
    joined = " ".join(chunks)
    assert "First line" in joined and "Third line" in joined


def test_long_word_is_hard_split():
    assert split_text("abcdefghij", 4) == ["abcd", "efgh", "ij"]


def test_long_sentence_without_boundaries():
    text = "word " * 12
    chunks = split_text(text.strip(), 20)
    assert all(len(c) <= 20 for c in chunks)
    assert " ".join(chunks) == text.strip()


def test_every_chunk_respects_maximum():
    text = (
        "This is a sentence with several words. "
        "Another sentence follows here! "
        "Supercalifragilisticexpialidocious " * 5
    )
    for max_chars in (10, 25, 50, 120):
        chunks = split_text(text, max_chars)
        assert chunks
        assert all(0 < len(c) <= max_chars for c in chunks)
