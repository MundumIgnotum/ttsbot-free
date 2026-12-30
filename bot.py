"""Entry point for TTS Bot Free.

Usage:
    python bot.py
"""

from __future__ import annotations

import logging
import sys

from ttsbot.bot_core import TTSBot
from ttsbot.config import Config


def main() -> int:
    config = Config.from_env()

    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("ttsbot")

    if not config.token:
        log.error(
            "DISCORD_TOKEN is missing. Copy .env.example to .env and fill in your bot token."
        )
        return 1

    bot = TTSBot(config)
    try:
        bot.run(config.token, log_handler=None)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
