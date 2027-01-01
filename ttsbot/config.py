"""Environment based configuration for the bot."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import dotenv_values

# Limite de servidores do bot configurados (o menu do Discord aceita 25 opcoes;
# 24 servidores + a opcao "Automatico" = 25).
MAX_BOT_SERVERS = 24
BOT_SERVER_MODES = frozenset({"bot", "worker", "cluster"})
_BOT_SERVER_SPLIT_RE = re.compile(r"[,;\r\n]+")
_WORKER_MODE_ALIASES = frozenset({"worker", "node", "server", "tts"})
_CLUSTER_MODE_ALIASES = frozenset({"cluster", "peer", "hybrid"})
_FALSE_STRINGS = frozenset({"0", "false", "no", "off", "nao", "não"})
# Variaveis mostradas no diagnostico de inicializacao (apenas nomes e origem).
_ENV_DIAG_KEYS = (
    "BOT_SERVER_MODE",
    "BOT_SERVER_NAME",
    "BOT_SERVERS",
    "BOT_SERVER_SECRET",
    "DISCORD_TOKEN",
    "AUTH_SERVER_URL",
    "BOT_SYNC_SECRET",
    "DATA_DIR",
)


def load_env_file(path: Path) -> tuple[str, ...]:
    """Carrega um .env sem sobrescrever variaveis nao vazias ja definidas.

    Variaveis ausentes ou vazias no ambiente (comuns em paineis que cadastram a
    variavel sem valor) recebem o valor do arquivo. Devolve linhas de
    diagnostico seguras: apenas nomes de variaveis e origem, nunca valores.
    """
    path = Path(path)
    if not path.is_file():
        return (
            f"Env file: {path} (exists=False, keys=0, loaded=0, "
            "filled_empty_env=0, kept_env=0)",
        )
    try:
        values = dotenv_values(path)
    except Exception as exc:  # arquivo ilegivel ou formato invalido
        return (f"Env file: {path} (exists=True, error={type(exc).__name__})",)

    before = {key: os.environ.get(key) for key in _ENV_DIAG_KEYS}
    loaded = 0
    filled_empty = 0
    kept = 0
    for key, raw in values.items():
        if not key or raw is None:
            continue
        value = raw.strip()
        if not value:
            continue
        current = os.environ.get(key)
        if current is None or not current.strip():
            os.environ[key] = value
            loaded += 1
            if current is not None:
                filled_empty += 1
        else:
            kept += 1

    sources: list[str] = []
    for key in _ENV_DIAG_KEYS:
        raw_file = values.get(key)
        file_ok = isinstance(raw_file, str) and bool(raw_file.strip())
        raw_before = before[key]
        if raw_before is not None and raw_before.strip():
            label = "env"
        elif file_ok and raw_before is not None:
            label = "env-empty->file"
        elif file_ok:
            label = "file"
        elif raw_before is not None:
            label = "env-empty"
        else:
            label = "missing"
        sources.append(f"{key}={label}")
    return (
        f"Env file: {path} (exists=True, keys={len(values)}, loaded={loaded}, "
        f"filled_empty_env={filled_empty}, kept_env={kept})",
        "Env sources: " + ", ".join(sources),
    )


def normalize_bot_server_url(value: str | None) -> str | None:
    """Normaliza a URL de um servidor do bot (aceita sem esquema, forca http/https)."""
    raw = (value or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parts = urlsplit(raw)
        port = parts.port  # valida a porta (ValueError se invalida)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None
    if parts.username or parts.password:
        return None
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    netloc = host if port is None or default_port else f"{host}:{port}"
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, "", ""))


def bot_server_name_from_url(url: str) -> str:
    """Nome curto derivado do host (ex.: legere-2.wispbyte.app -> legere-2)."""
    try:
        host = (urlsplit(url).hostname or "server").strip()
    except ValueError:
        host = "server"
    if not host:
        return "server"
    if host.replace(".", "").isdigit() or ":" in host:
        return host
    label = host.removeprefix("www.").split(".")[0]
    return label or host


def parse_bot_servers(value: str | None) -> tuple[tuple[str, str], ...]:
    """Le BOT_SERVERS: entradas ``nome=https://url`` ou ``https://url`` separadas por , ; ou quebra de linha."""
    if not value:
        return ()
    entries: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    used_names: set[str] = set()
    for chunk in _BOT_SERVER_SPLIT_RE.split(value):
        item = chunk.strip()
        if not item:
            continue
        name_raw = ""
        url_raw = item
        if "=" in item:
            name_raw, url_raw = item.split("=", 1)
        url = normalize_bot_server_url(url_raw)
        if url is None or url in seen_urls:
            continue
        base_name = " ".join(name_raw.split())[:60] or bot_server_name_from_url(url)
        name = base_name[:60]
        suffix = 2
        while name.lower() in used_names:
            tail = f" ({suffix})"
            name = f"{base_name[: 60 - len(tail)]}{tail}"
            suffix += 1
        used_names.add(name.lower())
        seen_urls.add(url)
        entries.append((name, url))
        if len(entries) >= MAX_BOT_SERVERS:
            break
    return tuple(entries)


def _parse_optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _parse_int(value: str | None, default: int) -> int:
    parsed = _parse_optional_int(value)
    return default if parsed is None else parsed


def _parse_float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    try:
        return float(value.strip())
    except ValueError:
        return default


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() not in _FALSE_STRINGS


def _parse_int_set(value: str | None) -> frozenset[int]:
    if not value:
        return frozenset()
    result: set[int] = set()
    for chunk in value.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            result.add(int(chunk))
    return frozenset(result)


@dataclass(frozen=True)
class Config:
    token: str
    bot_name: str = "Legere Bot"
    prefix: str = "-"
    owner_ids: frozenset[int] = frozenset()
    dev_guild_id: int | None = None
    ffmpeg_path: str = "ffmpeg"
    espeak_path: str | None = None
    data_dir: Path = Path("data")
    cache_max_mb: int = 256
    support_server_invite: str | None = None
    log_level: str = "INFO"
    edge_refresh_hours: float = 24.0
    # Sincronizacao das preferencias de voz salvas no site (auth-server/).
    auth_server_url: str | None = None
    bot_sync_secret: str | None = None
    auth_sync_interval_seconds: float = 20.0
    # Pool de servidores do bot (varias instancias deste bot gerando o audio TTS).
    # "bot" = instancia normal (conecta no Discord e escolhe um servidor);
    # "worker" = instancia que so expoe GET /health e POST /synth via HTTP;
    # "cluster" = todas as instancias sao iguais (sem chefe): uma vira o bot do
    # Discord por eleicao e as outras ficam de reserva gerando TTS.
    bot_server_mode: str = "bot"
    bot_server_name: str = ""
    bot_server_host: str = "0.0.0.0"
    bot_server_port: int = 8080
    bot_server_secret: str | None = None
    bot_server_concurrency: int = 2
    bot_server_ping_interval_seconds: float = 15.0
    bot_server_ping_timeout_seconds: float = 3.0
    bot_server_synth_timeout_seconds: float = 45.0
    bot_servers: tuple[tuple[str, str], ...] = ()
    # Intervalo entre trocas do diario de configuracoes (setup, vozes, prefixos...)
    # com os servidores de BOT_SERVERS (ttsbot/settings_sync.py).
    bot_settings_sync_interval_seconds: float = 20.0
    # Modo cluster (BOT_SERVER_MODE=cluster): eleicao entre os pares de BOT_SERVERS.
    bot_cluster_can_lead: bool = True
    bot_cluster_heartbeat_seconds: float = 2.0
    bot_cluster_lease_seconds: float = 6.0
    bot_cluster_snapshot_interval_seconds: float = 5.0
    # Se nenhum outro no responder por um periodo de carencia (2,5x o aluguel),
    # o no sozinho passa a hospedar o bot sem quorum (em vez de ficar preso em
    # eleicoes perdidas). Desligue para exigir maioria sempre.
    bot_cluster_solo_fallback: bool = True
    # Diagnostico seguro do carregamento do .env (nomes/origem, nunca valores).
    env_report: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def is_worker(self) -> bool:
        return self.bot_server_mode == "worker"

    @property
    def is_cluster(self) -> bool:
        return self.bot_server_mode == "cluster"

    @property
    def bot_server_pool_enabled(self) -> bool:
        return bool(self.bot_servers) and bool(self.bot_server_secret)

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ttsbot.db"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls, base_dir: Path | None = None, *, load_dotenv_file: bool = True) -> "Config":
        if base_dir is None:
            base_dir = Path(__file__).resolve().parent.parent
        env_report: tuple[str, ...] = ()
        if load_dotenv_file:
            env_path = base_dir / ".env"
            env_report = load_env_file(env_path)
            wisp_env = base_dir / "Wispbyte" / ".env"
            if wisp_env.is_file() and wisp_env.resolve() != env_path.resolve():
                env_report += (
                    f"Env note: {wisp_env} exists; it is only read by Wispbyte/bot.py "
                    f"(root bot.py reads {env_path})",
                )

        data_dir_raw = os.getenv("DATA_DIR", "").strip() or "data"
        data_dir = Path(data_dir_raw)
        if not data_dir.is_absolute():
            data_dir = base_dir / data_dir

        espeak_path = os.getenv("ESPEAK_PATH", "").strip() or None
        support_invite = os.getenv("SUPPORT_SERVER_INVITE", "").strip() or None

        auth_server_url = os.getenv("AUTH_SERVER_URL", "").strip().rstrip("/") or None
        bot_sync_secret_raw = os.getenv("BOT_SYNC_SECRET", "").strip()
        bot_sync_secret = bot_sync_secret_raw if len(bot_sync_secret_raw) >= 16 else None
        sync_interval = _parse_float(os.getenv("AUTH_SYNC_INTERVAL_SECONDS"), 20.0)
        if not math.isfinite(sync_interval):
            sync_interval = 20.0
        sync_interval = min(3600.0, max(5.0, sync_interval))

        server_mode_raw = os.getenv("BOT_SERVER_MODE", "").strip().lower()
        if server_mode_raw in _CLUSTER_MODE_ALIASES:
            server_mode = "cluster"
        elif server_mode_raw in _WORKER_MODE_ALIASES:
            server_mode = "worker"
        else:
            server_mode = "bot"
        server_secret_raw = os.getenv("BOT_SERVER_SECRET", "").strip()
        server_secret = server_secret_raw if len(server_secret_raw) >= 16 else None

        def _server_float(name: str, default: float, low: float, high: float) -> float:
            parsed = _parse_float(os.getenv(name), default)
            if not math.isfinite(parsed):
                parsed = default
            return min(high, max(low, parsed))

        server_port = None
        for port_var in ("BOT_SERVER_PORT", "SERVER_PORT", "PORT"):
            candidate = _parse_optional_int(os.getenv(port_var))
            if candidate is not None and 1 <= candidate <= 65535:
                server_port = candidate
                break
        if server_port is None:
            server_port = 8080

        cluster_heartbeat = _server_float("BOT_CLUSTER_HEARTBEAT_SECONDS", 2.0, 0.5, 30.0)
        cluster_lease = _server_float("BOT_CLUSTER_LEASE_SECONDS", 6.0, 3.0, 120.0)
        # O aluguel (lease) do lider precisa ser bem maior que o intervalo do
        # batimento cardiaco; senao os seguidores disputam a lideranca a toa.
        cluster_lease = min(120.0, max(cluster_lease, cluster_heartbeat * 3.0))

        return cls(
            token=os.getenv("DISCORD_TOKEN", "").strip(),
            bot_name=os.getenv("BOT_NAME", "").strip() or "Legere Bot",
            prefix=os.getenv("PREFIX", "-").strip() or "-",
            owner_ids=_parse_int_set(os.getenv("OWNER_IDS")),
            dev_guild_id=_parse_optional_int(os.getenv("DEV_GUILD_ID")),
            ffmpeg_path=os.getenv("FFMPEG_PATH", "").strip() or "ffmpeg",
            espeak_path=espeak_path,
            data_dir=data_dir,
            cache_max_mb=max(16, _parse_int(os.getenv("CACHE_MAX_MB"), 256)),
            support_server_invite=support_invite,
            log_level=(os.getenv("LOG_LEVEL", "INFO").strip() or "INFO").upper(),
            edge_refresh_hours=max(0.0, _parse_float(os.getenv("EDGE_VOICES_REFRESH_HOURS"), 24.0)),
            auth_server_url=auth_server_url,
            bot_sync_secret=bot_sync_secret,
            auth_sync_interval_seconds=sync_interval,
            bot_server_mode=server_mode,
            bot_server_name=os.getenv("BOT_SERVER_NAME", "").strip(),
            bot_server_host=os.getenv("BOT_SERVER_HOST", "").strip() or "0.0.0.0",
            bot_server_port=server_port,
            bot_server_secret=server_secret,
            bot_server_concurrency=max(
                1, min(16, _parse_int(os.getenv("BOT_SERVER_CONCURRENCY"), 2))
            ),
            bot_server_ping_interval_seconds=_server_float(
                "BOT_SERVER_PING_INTERVAL_SECONDS", 15.0, 5.0, 3600.0
            ),
            bot_server_ping_timeout_seconds=_server_float(
                "BOT_SERVER_PING_TIMEOUT_SECONDS", 3.0, 0.5, 60.0
            ),
            bot_server_synth_timeout_seconds=_server_float(
                "BOT_SERVER_SYNTH_TIMEOUT_SECONDS", 45.0, 5.0, 300.0
            ),
            bot_servers=parse_bot_servers(os.getenv("BOT_SERVERS")),
            bot_settings_sync_interval_seconds=_server_float(
                "BOT_SETTINGS_SYNC_INTERVAL_SECONDS", 20.0, 5.0, 3600.0
            ),
            bot_cluster_can_lead=_parse_bool(os.getenv("BOT_CLUSTER_CAN_LEAD"), True),
            bot_cluster_heartbeat_seconds=cluster_heartbeat,
            bot_cluster_lease_seconds=cluster_lease,
            bot_cluster_snapshot_interval_seconds=_server_float(
                "BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS", 5.0, 2.0, 300.0
            ),
            bot_cluster_solo_fallback=_parse_bool(
                os.getenv("BOT_CLUSTER_SOLO_FALLBACK"), True
            ),
            env_report=env_report,
        )
