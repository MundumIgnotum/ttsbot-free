"""Splitting long texts into engine friendly chunks."""

from __future__ import annotations

import re

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？\n])\s+")


def split_text(text: str, max_chars: int) -> list[str]:
    """Split ``text`` into chunks of at most ``max_chars`` characters.

    Tries to break on sentence boundaries first and falls back to word or
    hard boundaries for very long sentences/words.
    """
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current:
            chunks.append(current)
            current = ""

    for sentence in sentences:
        if len(sentence) > max_chars:
            flush()
            words = sentence.split(" ")
            for word in words:
                if len(word) > max_chars:
                    flush()
                    for start in range(0, len(word), max_chars):
                        chunks.append(word[start : start + max_chars])
                    continue
                if current and len(current) + 1 + len(word) > max_chars:
                    flush()
                current = f"{current} {word}".strip()
            continue

        if current and len(current) + 1 + len(sentence) > max_chars:
            flush()
        current = f"{current} {sentence}".strip()

    flush()
    return [c for c in chunks if c]
