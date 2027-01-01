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

    if config.is_cluster:
        # Modo cluster (sem servidor chefe): todos os nos sao iguais e elegem
        # quem conecta o bot no Discord. Import tardio de proposito: quem fica
        # de reserva (seguidor) nao carrega discord.py/PyNaCl.
        from ttsbot.cluster import run_cluster

        return run_cluster(config)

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
