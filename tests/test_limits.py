"""Tests for configurable server limits parsing/formatting."""

from __future__ import annotations

import pytest

from ttsbot.limits import check_prefix, format_limit, is_unlimited, parse_limit


@pytest.mark.parametrize(
    "raw",
    [
        "unlimited",
        "UNLIMITED",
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
        "ilimitado",
        "ILIMITADO",
        "ilimitada",
        "ilimitados",
        "ilimitadas",
        "semlimite",
        "sem_limite",
        "sem-limite",
        "sem limite",
        "∞",
    ],
)
def test_unlimited_words_parse_to_zero(raw):
    assert is_unlimited(raw)
    assert parse_limit(raw) == 0
    assert parse_limit(raw, duration=True) == 0


def test_zero_parses_as_unlimited():
    assert parse_limit("0") == 0
    assert parse_limit("0", duration=True) == 0
    assert parse_limit(" 0 ") == 0
    assert not is_unlimited(None)
    assert not is_unlimited("0")
    assert not is_unlimited("10")


def test_positive_integers():
    assert parse_limit("1") == 1
    assert parse_limit(" 1500 ") == 1500
    assert parse_limit("999999999999") == 999999999999


def test_duration_parsing():
    assert parse_limit("30", duration=True) == 30
    assert parse_limit("90s", duration=True) == 90
    assert parse_limit("2m", duration=True) == 120
    assert parse_limit("1h", duration=True) == 3600
    assert parse_limit("1h30m", duration=True) == 5400
    assert parse_limit("1m 30s", duration=True) == 90
    assert parse_limit("1h 2m 3s", duration=True) == 3723
    assert parse_limit("1,5m", duration=True) == 90
    assert parse_limit("0.5s", duration=True) == 1  # rounded up
    assert parse_limit("2 horas", duration=True) == 7200
    assert parse_limit("5 minutos", duration=True) == 300
    assert parse_limit("15 segundos", duration=True) == 15


@pytest.mark.parametrize(
    "raw",
    ["-1", "-100", "abc", "", "   ", "1.5", "12x", "1h30", "10 minutes and 2 seconds", None],
)
def test_invalid_values_raise(raw):
    with pytest.raises(ValueError):
        parse_limit(raw, duration=True)


def test_min_value_is_respected():
    # zero always means unlimited, even if min_value is set
    assert parse_limit("0", min_value=1) == 0
    assert parse_limit("5", min_value=1) == 5
    with pytest.raises(ValueError):
        parse_limit("2", min_value=3)
    with pytest.raises(ValueError):
        parse_limit("-1", min_value=1)


def test_format_limit():
    assert format_limit(0) == "Unlimited"
    assert format_limit(-5) == "Unlimited"
    assert format_limit(30, " seconds") == "30 seconds"
    assert format_limit(1500) == "1500"
    assert format_limit(1500, " characters") == "1500 characters"


def test_check_prefix():
    assert check_prefix("-") is None
    assert check_prefix("!") is None
    assert check_prefix("12345") is None
    assert check_prefix("a b") is None
    assert check_prefix("123456") is not None
    assert check_prefix("a b c") is not None
    assert "Invalid Prefix" in (check_prefix("toolong") or "")
