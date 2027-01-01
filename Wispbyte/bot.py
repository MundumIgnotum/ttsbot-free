"""Ponto de entrada do Legere Bot no Wispbyte.

No painel do Wispbyte (Startup), use:
    PY_FILE=Wispbyte/bot.py
    REQUIREMENTS_FILE=Wispbyte/requirements.txt

Este arquivo reaproveita o codigo normal do repositorio (bot.py + ttsbot/ na
raiz) e cuida apenas das diferencas do Wispbyte:
- carrega Wispbyte/.env (se existir) e depois o .env da raiz, sem sobrescrever
  variaveis ja definidas no painel;
- usa o FFmpeg embutido no pacote imageio-ffmpeg quando FFMPEG_PATH nao aponta
  para um binario disponivel (a imagem Python do Wispbyte nao tem ffmpeg/apt);
- guarda SQLite, cache e temporarios em Wispbyte/data por padrao.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ENV_REPORT: tuple[str, ...] = ()


def _load_dotenv_files() -> tuple[str, ...]:
    """Carrega .env do Wispbyte e da raiz, sem sobrescrever o ambiente do painel."""
    try:
        from ttsbot.config import load_env_file
    except Exception:
        return ()
    report: list[str] = []
    # O .env da pasta Wispbyte tem prioridade sobre o .env da raiz.
    # Variaveis nao vazias ja definidas no painel nunca sao sobrescritas;
    # variaveis ausentes ou vazias sao preenchidas pelo .env.
    for candidate in (HERE / ".env", ROOT / ".env"):
        report.extend(load_env_file(candidate))
    return tuple(report)


def resolve_ffmpeg(*, which=None) -> str:
    """Escolhe o executavel do FFmpeg: PATH -> imageio-ffmpeg -> valor configurado."""
    which = which or shutil.which
    configured = os.getenv("FFMPEG_PATH", "").strip()

    if configured and configured != "ffmpeg":
        # Caminho explicito (com diretorio) e respeitado como esta; um nome de
        # comando so e aceito se existir no PATH.
        if os.path.dirname(configured) or which(configured):
            return configured

    if which(configured or "ffmpeg"):
        return configured or "ffmpeg"

    try:
        import imageio_ffmpeg
    except Exception:
        return configured or "ffmpeg"

    try:
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return configured or "ffmpeg"

    if bundled and Path(bundled).is_file():
        return str(bundled)
    return configured or "ffmpeg"


def prepare_environment() -> str:
    """Prepara sys.path, DATA_DIR e FFMPEG_PATH antes de carregar o bot da raiz."""
    global ENV_REPORT
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    ENV_REPORT = tuple(_load_dotenv_files() or ())
    if not os.getenv("DATA_DIR", "").strip():
        os.environ["DATA_DIR"] = str(HERE / "data")
    ffmpeg = resolve_ffmpeg()
    os.environ["FFMPEG_PATH"] = ffmpeg
    return ffmpeg


def load_root_bot():
    """Carrega o bot.py da raiz sem conflitar com o nome deste arquivo."""
    bot_path = ROOT / "bot.py"
    if not bot_path.is_file() or not (ROOT / "ttsbot").is_dir():
        raise FileNotFoundError(
            f"Repositorio incompleto: {bot_path} ou {ROOT / 'ttsbot'} nao encontrado. "
            "No Wispbyte, clone o repositorio inteiro e use PY_FILE=Wispbyte/bot.py."
        )
    spec = importlib.util.spec_from_file_location("legere_bot_root", bot_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Nao foi possivel carregar {bot_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    ffmpeg = prepare_environment()
    for line in ENV_REPORT:
        print(f"[wispbyte] {line}", flush=True)
    print(f"[wispbyte] FFmpeg: {ffmpeg}", flush=True)
    try:
        root_bot = load_root_bot()
    except (FileNotFoundError, ImportError) as exc:
        print(f"[wispbyte] ERRO: {exc}", file=sys.stderr, flush=True)
        return 2
    return int(root_bot.main() or 0)


if __name__ == "__main__":
    sys.exit(main())
