"""Tests for unhandled command error diagnostics."""

from __future__ import annotations

import logging
from types import SimpleNamespace

from discord.ext import commands

from tests.fakes import FakeMember
from ttsbot.bot_core import COMMAND_ERROR_LOG_NAME, TTSBot
from ttsbot.config import Config


def _make_context(config: Config, sent: list[tuple[tuple[object, ...], dict[str, object]]]):
    async def send(*args, **kwargs):
        sent.append((args, kwargs))

    bot = SimpleNamespace(
        config=config, _unwrap_error=staticmethod(TTSBot._unwrap_error)
    )
    return SimpleNamespace(
        command=SimpleNamespace(qualified_name="set mode"),
        bot=bot,
        guild=None,
        channel=SimpleNamespace(
            permissions_for=lambda member: SimpleNamespace(embed_links=True)
        ),
        author=FakeMember(id=444, name="tester"),
        interaction=None,
        send=send,
    )


async def test_unhandled_command_error_is_logged_and_saved(tmp_path, caplog):
    config = Config(token="test-token", data_dir=tmp_path / "data")
    sent = []
    ctx = _make_context(config, sent)
    try:
        raise RuntimeError("falha de teste")
    except RuntimeError as exc:
        wrapped = commands.CommandInvokeError(exc)
        wrapped.__cause__ = exc

    with caplog.at_level(logging.INFO, logger="ttsbot.bot_core"):
        await TTSBot.on_command_error(ctx.bot, ctx, wrapped)

    text = (config.data_dir / COMMAND_ERROR_LOG_NAME).read_text(encoding="utf-8")
    assert "command=set mode" in text
    assert "RuntimeError: falha de teste" in text
    assert "Traceback (most recent call last)" in text
    assert "test_unhandled_command_error_is_logged_and_saved" in text
    assert "Wrapper: CommandInvokeError" in text
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "Unhandled error in command set mode: RuntimeError: falha de teste" in message
        for message in messages
    )
    assert any("Saved command error traceback to" in message for message in messages)
    assert len(sent) == 1


async def test_command_error_log_failure_still_replies(tmp_path, caplog):
    blocked = tmp_path / "blocked"
    blocked.write_text("nao e diretorio", encoding="utf-8")
    config = Config(token="test-token", data_dir=blocked)
    sent = []
    ctx = _make_context(config, sent)
    try:
        raise ValueError("sem traceback novo")
    except ValueError as exc:
        error = exc
    error.__traceback__ = None

    with caplog.at_level(logging.WARNING, logger="ttsbot.bot_core"):
        await TTSBot.on_command_error(ctx.bot, ctx, error)

    messages = [record.getMessage() for record in caplog.records]
    assert any("Could not save command error traceback" in message for message in messages)
    assert len(sent) == 1
