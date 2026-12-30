"""Branding defaults: Legere Bot name in config and UI footers."""

from __future__ import annotations

from types import SimpleNamespace

from ttsbot import ui
from ttsbot.config import Config


def test_bot_name_defaults_to_legere_bot(monkeypatch):
    monkeypatch.setenv("BOT_NAME", "")
    monkeypatch.setenv("DISCORD_TOKEN", "fake-token")
    config = Config.from_env()

    assert config.bot_name == "Legere Bot"
    assert config.prefix == "-"


def test_bot_name_can_be_overridden(monkeypatch):
    monkeypatch.setenv("BOT_NAME", "Custom Bot")
    config = Config.from_env()

    assert config.bot_name == "Custom Bot"


def test_footer_uses_bot_name_when_no_support_invite(monkeypatch):
    monkeypatch.setenv("BOT_NAME", "")
    monkeypatch.setenv("SUPPORT_SERVER_INVITE", "")
    bot = SimpleNamespace(config=Config.from_env())

    assert ui.footer_text(bot) == "Legere Bot • every feature is free"
    assert ui.support_footer(bot) == "Legere Bot • every feature is free"


def test_footer_prefers_support_invite(monkeypatch):
    monkeypatch.setenv("SUPPORT_SERVER_INVITE", "https://discord.gg/example")
    bot = SimpleNamespace(config=Config.from_env())

    assert ui.footer_text(bot) == "Support server: https://discord.gg/example"
    assert ui.support_footer(bot) == "Support Server: https://discord.gg/example"


def test_footer_falls_back_to_legere_bot_without_config():
    bot = SimpleNamespace(config=SimpleNamespace())

    assert ui.footer_text(bot) == "Legere Bot • every feature is free"
    assert ui.support_footer(bot) == "Legere Bot • every feature is free"
