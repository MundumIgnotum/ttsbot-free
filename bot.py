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

    # Diagnostico de inicializacao: mostra qual .env foi lido e de onde veio
    # cada configuracao importante, sem imprimir valores de segredos.
    for line in config.env_report:
        log.info("%s", line)
    log.info(
        "Config: mode=%s name=%s servers=%d settings_sync=%s secret=%s "
        "token=%s auth_server=%s prefs_sync=%s solo_fallback=%s",
        config.bot_server_mode,
        config.bot_server_name or "-",
        len(config.bot_servers),
        "on" if config.bot_server_pool_enabled else "off",
        "set" if config.bot_server_secret else "missing",
        "set" if config.token else "missing",
        "set" if config.auth_server_url else "missing",
        "on" if config.auth_server_url and config.bot_sync_secret else "off",
        "on" if config.bot_cluster_solo_fallback else "off",
    )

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
