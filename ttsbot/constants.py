"""Shared constants (colours, separators, limits used by the UI)."""

from __future__ import annotations

RED = 0xFF0000
FREE_NEUTRAL_COLOUR = 0x3498DB
PREMIUM_NEUTRAL_COLOUR = 0xCAA652
YELLOW = 0xFEE75C

OPTION_SEPERATORS = (
    ":small_orange_diamond:",
    ":small_blue_diamond:",
    ":small_red_triangle:",
    ":star:",
)

DEFAULT_PREFIX = "-"
MAX_PREFIX_LENGTH = 5
MAX_PREFIX_SPACES = 1

# Hard safety limits of Discord itself (not configurable, Discord rejects these).
MAX_DISCORD_MESSAGE_LENGTH = 2000

# Protocolo HTTP entre o bot principal e os servidores do bot (workers de TTS).
BOT_SERVER_SECRET_HEADER = "X-Bot-Server-Secret"
BOT_SERVER_SERVICE = "legere-tts-server"
BOT_SERVER_PROTOCOL = 1
BOT_SERVER_USER_AGENT = "LegereBot-ServerPool/1"

GTTS_DISABLED_ERROR = (
    "The `gTTS` voice mode is currently disabled due to maintenance so cannot be used."
)

BAN_MESSAGE = (
    "\nYou have been banned from the bot. This is not reversable and is only given out "
    "in exceptional circumstances.\n"
    "You may have:\n"
    "- Committed a hate crime against the developers of the bot.\n"
    "- Exploited an issue in the bot to bring it down or receive premium without paying.\n"
    "- Broken the Legere Bot terms of service."
)
