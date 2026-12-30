"""Free translation using the public Google Translate web endpoints (no API key).

Two undocumented endpoints are tried in order:

1. ``translate.googleapis.com/translate_a/single?client=gtx`` (the endpoint the
   original bot's translation relied on via DeepL/Google keys, here keyless).
2. ``clients5.google.com/translate_a/t?client=dict-chrome-ex`` which is the
   endpoint the Chrome dictionary extension uses. It is used as a fallback
   because the first endpoint aggressively rate limits (HTTP 429) shared IPs.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, TYPE_CHECKING

import aiohttp

from ..chunking import split_text

if TYPE_CHECKING:  # pragma: no cover
    from ..catalog import Catalog

log = logging.getLogger(__name__)

TRANSLATE_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
FALLBACK_ENDPOINT = "https://clients5.google.com/translate_a/t"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class TranslationError(RuntimeError):
    pass


def _extract_single(data: Any) -> str:
    """Parse the ``translate_a/single`` response: ``[[[text, orig, ...], ...], ...]``."""
    segments = data[0] or []
    return "".join(seg[0] for seg in segments if seg and seg[0])


def _extract_dict(data: Any) -> str:
    """Parse the ``translate_a/t`` (dict-chrome-ex) response.

    Usually ``[[translated_text, detected_lang]]`` but some inputs return a
    list of ``[translated_text, detected_lang]`` pairs.
    """
    first = data[0]
    if isinstance(first, str):
        return first
    if isinstance(first, list):
        return "".join(
            seg[0] if isinstance(seg, list) and seg else str(seg)
            for seg in first
            if seg
        )
    return ""


async def _translate_chunk(
    session: aiohttp.ClientSession, chunk: str, target: str, *, timeout: float
) -> str:
    attempts = (
        (TRANSLATE_ENDPOINT, {"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": chunk}, _extract_single),
        (FALLBACK_ENDPOINT, {"client": "dict-chrome-ex", "sl": "auto", "tl": target, "q": chunk}, _extract_dict),
    )
    last_error = "translation failed"
    for url, params, extractor in attempts:
        for attempt in range(2):
            try:
                async with session.get(
                    url,
                    params=params,
                    headers=_HEADERS,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as response:
                    if response.status in _RETRY_STATUSES:
                        last_error = f"translation endpoint returned HTTP {response.status}"
                    elif response.status != 200:
                        last_error = f"translation endpoint returned HTTP {response.status}"
                        break
                    else:
                        data = await response.json(content_type=None)
                        try:
                            translated = extractor(data)
                        except Exception as exc:
                            last_error = f"unexpected translation response: {exc}"
                            break
                        if translated and translated.strip():
                            return translated.strip()
                        last_error = "translation endpoint returned an empty translation"
                        break
            except Exception as exc:  # network errors / invalid JSON
                last_error = f"translation request failed: {exc}"
            if attempt == 0:
                await asyncio.sleep(0.5)
        log.debug("Translation endpoint %s failed: %s", url, last_error)
    raise TranslationError(last_error)


async def translate_text(
    session: aiohttp.ClientSession,
    text: str,
    target_lang: str,
    *,
    timeout: float = 12.0,
) -> str:
    """Translate ``text`` to ``target_lang`` (e.g. ``pt``, ``en``, ``ja``)."""
    text = (text or "").strip()
    if not text:
        return ""
    target = (target_lang or "").strip()
    if not target:
        raise TranslationError("missing target language")

    parts: list[str] = []
    for chunk in split_text(text, 900):
        translated = await _translate_chunk(session, chunk, target, timeout=timeout)
        if translated:
            parts.append(translated)
    return " ".join(parts).strip()
