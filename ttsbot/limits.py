"""Parsing and formatting of server configurable limits.

Every limit accepts ``unlimited`` (also ``inf``, ``none``, ``off``, ``0`` and the
Portuguese ``ilimitado``) which is stored internally as ``0``.
"""

from __future__ import annotations

import math
import re

UNLIMITED_WORDS = frozenset(
    {
        "unlimited",
        "unlimit",
        "inf",
        "infinite",
        "infinity",
        "none",
        "off",
        "disabled",
        "disable",
        "no",
        "nolimit",
        "no_limit",
        "no-limit",
        "max",
        "infinite_limit",
        "ilimitado",
        "ilimitada",
        "ilimitados",
        "ilimitadas",
        "semlimite",
        "sem_limite",
        "sem-limite",
        "sem limite",
        "∞",
    }
)

_DURATION_RE = re.compile(
    r"^(?:(?P<h>\d+(?:[.,]\d+)?)\s*(?:h|hr|hrs|hora|horas|hour|hours))?\s*"
    r"(?:(?P<m>\d+(?:[.,]\d+)?)\s*(?:m|min|mins|minuto|minutos|minute|minutes))?\s*"
    r"(?:(?P<s>\d+(?:[.,]\d+)?)\s*(?:s|sec|secs|seg|segs|segundo|segundos|second|seconds))?$",
    re.IGNORECASE,
)


def is_unlimited(raw: str | None) -> bool:
    if raw is None:
        return False
    return str(raw).strip().lower() in UNLIMITED_WORDS


def parse_limit(raw: str | None, *, duration: bool = False, min_value: int = 1) -> int:
    """Parse a limit.

    Returns ``0`` when the value means unlimited/disabled, otherwise an integer
    ``>= min_value``. Raises :class:`ValueError` when the input is invalid.
    """
    if raw is None:
        raise ValueError("missing value")
    text = str(raw).strip().lower()
    if not text:
        raise ValueError("missing value")

    if text in UNLIMITED_WORDS:
        return 0

    if duration:
        match = _DURATION_RE.match(text)
        if match and any(match.group(g) is not None for g in ("h", "m", "s")):
            total = 0.0
            if match.group("h"):
                total += float(match.group("h").replace(",", ".")) * 3600
            if match.group("m"):
                total += float(match.group("m").replace(",", ".")) * 60
            if match.group("s"):
                total += float(match.group("s").replace(",", "."))
            seconds = math.ceil(total)
            if seconds <= 0:
                return 0
            return seconds

    try:
        value = int(text, 10)
    except ValueError:
        raise ValueError("not a whole number") from None

    if value == 0:
        return 0
    if value < 0:
        raise ValueError("negative value")
    if value < min_value:
        raise ValueError(f"value below minimum ({min_value})")
    return value


def format_limit(value: int, unit: str = "") -> str:
    """Format a stored limit for display (``0`` -> ``Unlimited``)."""
    if value <= 0:
        return "Unlimited"
    return f"{value}{unit}"


def check_prefix(prefix: str, *, max_length: int = 5, max_spaces: int = 1) -> str | None:
    """Validate a command/required prefix. Returns an error message or ``None``."""
    if len(prefix) > max_length or prefix.count(" ") > max_spaces:
        return (
            "**Error**: Invalid Prefix, please use 5 or less characters "
            "with maximum 1 space"
        )
    return None
