"""Entry point for Legere Bot.

Usage:
    python bot.py
"""

from __future__ import annotations

import logging
import sys

from ttsbot.config import Config


def main() -> int:
    config = Config.from_env()

    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("ttsbot")

    if config.is_worker:
        # Servidor do bot (pool de TTS): nao conecta no Discord, so gera audio.
        # Import tardio de proposito: o worker nao carrega discord.py/PyNaCl,
        # o que economiza RAM em planos pequenos (256/315 MB).
        from ttsbot.worker_server import run_worker

        return run_worker(config)

    if not config.token:
        log.error(
            "DISCORD_TOKEN is missing. Copy .env.example to .env and fill in your bot token."
        )
        return 1

    from ttsbot.bot_core import TTSBot

    bot = TTSBot(config)
    try:
        bot.run(config.token, log_handler=None)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
