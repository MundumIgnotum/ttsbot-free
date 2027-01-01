"""Entrada de implantacao no Wispbyte (Wispbyte/bot.py e Wispbyte/requirements.txt)."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
WISP_DIR = ROOT / "Wispbyte"
ENTRY_PATH = WISP_DIR / "bot.py"


def _load_entry_module():
    spec = importlib.util.spec_from_file_location("wispbyte_entry_under_test", ENTRY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def wispbyte_entry():
    return _load_entry_module()


def _unset_env(monkeypatch, *keys: str) -> None:
    # Registra a remocao no monkeypatch para limpar valores gravados direto em
    # os.environ por load_env_file (delenv em chave ausente nao registra undo).
    for key in keys:
        monkeypatch.setenv(key, "temp")
        monkeypatch.delenv(key, raising=False)


def test_wispbyte_requirements_cover_root_requirements_and_bundle_ffmpeg():
    def requirement_lines(path: Path) -> list[str]:
        lines = []
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                lines.append(line)
        return lines

    root_reqs = requirement_lines(ROOT / "requirements.txt")
    wisp_reqs = requirement_lines(WISP_DIR / "requirements.txt")

    for req in root_reqs:
        assert req in wisp_reqs, f"dependencia ausente em Wispbyte/requirements.txt: {req}"
    ffmpeg_reqs = [req for req in wisp_reqs if req.startswith("imageio-ffmpeg")]
    assert len(ffmpeg_reqs) == 1
    assert ">=0.8.2" in ffmpeg_reqs[0]
    # O pacote pip "ffmpeg" nao traz o binario; o Wispbyte precisa do imageio-ffmpeg.
    assert all(not req.lower().startswith("ffmpeg") for req in wisp_reqs)


@pytest.mark.parametrize("relative_path", ["requirements.txt", "Wispbyte/requirements.txt"])
def test_requirements_pin_davey_0_1_for_discordpy_2_7_voice(relative_path):
    # discord.py 2.7.1 nao chama prepare_transition/execute_transition do davey
    # 0.2.x; o resultado e entrar na call e tocar mudo, sem erro no FFmpeg.
    # Os dois arquivos precisam fixar a linha 0.1.x (com wheel cp311).
    lines = [
        raw.strip()
        for raw in (ROOT / relative_path).read_text(encoding="utf-8").splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    davey_reqs = [line for line in lines if line.lower().startswith("davey")]

    assert len(davey_reqs) == 1, f"fixe o davey em {relative_path}"
    assert ">=0.1.7" in davey_reqs[0]
    assert "<0.2" in davey_reqs[0]


def test_resolve_ffmpeg_prefers_system_binary_when_present(wispbyte_entry, monkeypatch):
    monkeypatch.setenv("FFMPEG_PATH", "")
    calls: list[str] = []

    def fake_which(name: str):
        calls.append(name)
        return "/usr/bin/ffmpeg" if name == "ffmpeg" else None

    assert wispbyte_entry.resolve_ffmpeg(which=fake_which) == "ffmpeg"
    assert calls[0] == "ffmpeg"


def test_resolve_ffmpeg_falls_back_to_imageio_binary(wispbyte_entry, monkeypatch, tmp_path):
    monkeypatch.setenv("FFMPEG_PATH", "ffmpeg")
    bundled = tmp_path / "ffmpeg-linux"
    bundled.write_bytes(b"fake")
    fake_imageio = SimpleNamespace(get_ffmpeg_exe=lambda: str(bundled))
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_imageio)

    resolved = wispbyte_entry.resolve_ffmpeg(which=lambda _name: None)

    assert resolved == str(bundled)


def test_resolve_ffmpeg_uses_imageio_when_formula_blank(wispbyte_entry, monkeypatch, tmp_path):
    monkeypatch.setenv("FFMPEG_PATH", "")
    bundled = tmp_path / "ffmpeg-linux"
    bundled.write_bytes(b"fake")
    fake_imageio = SimpleNamespace(get_ffmpeg_exe=lambda: str(bundled))
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_imageio)

    assert wispbyte_entry.resolve_ffmpeg(which=lambda _name: None) == str(bundled)


def test_resolve_ffmpeg_keeps_explicit_path(wispbyte_entry, monkeypatch):
    monkeypatch.setenv("FFMPEG_PATH", "/opt/custom/ffmpeg")
    monkeypatch.setitem(
        sys.modules,
        "imageio_ffmpeg",
        SimpleNamespace(get_ffmpeg_exe=lambda: (_ for _ in ()).throw(AssertionError("nao deveria usar imageio"))),
    )

    assert wispbyte_entry.resolve_ffmpeg(which=lambda _name: None) == "/opt/custom/ffmpeg"


def test_resolve_ffmpeg_returns_configured_when_nothing_available(wispbyte_entry, monkeypatch):
    monkeypatch.setenv("FFMPEG_PATH", "ffmpeg-custom")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)

    assert wispbyte_entry.resolve_ffmpeg(which=lambda _name: None) == "ffmpeg-custom"


def test_prepare_environment_defaults_data_dir_inside_wispbyte(wispbyte_entry, monkeypatch):
    monkeypatch.setattr(wispbyte_entry, "_load_dotenv_files", lambda: None)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("FFMPEG_PATH", "ffmpeg")
    monkeypatch.setattr(wispbyte_entry, "resolve_ffmpeg", lambda **kwargs: "/fake/ffmpeg")

    resolved = wispbyte_entry.prepare_environment()

    assert resolved == "/fake/ffmpeg"
    assert os.environ["FFMPEG_PATH"] == "/fake/ffmpeg"
    assert os.environ["DATA_DIR"] == str(wispbyte_entry.HERE / "data")
    assert str(wispbyte_entry.ROOT) in sys.path


def test_prepare_environment_keeps_configured_data_dir(wispbyte_entry, monkeypatch):
    monkeypatch.setattr(wispbyte_entry, "_load_dotenv_files", lambda: None)
    monkeypatch.setenv("DATA_DIR", "Wispbyte/data")
    monkeypatch.setenv("FFMPEG_PATH", "ffmpeg")
    monkeypatch.setattr(wispbyte_entry, "resolve_ffmpeg", lambda **kwargs: "/fake/ffmpeg")

    wispbyte_entry.prepare_environment()

    assert os.environ["DATA_DIR"] == "Wispbyte/data"


def test_env_files_precedence_panel_over_wispbyte_over_root(wispbyte_entry, monkeypatch, tmp_path):
    root_dir = tmp_path / "repo"
    wisp_dir = root_dir / "Wispbyte"
    wisp_dir.mkdir(parents=True)
    (root_dir / ".env").write_text(
        "DISCORD_TOKEN=root-token\nBOT_NAME=RootBot\nPREFIX=+\n", encoding="utf-8"
    )
    (wisp_dir / ".env").write_text(
        "DISCORD_TOKEN=wisp-token\nBOT_NAME=WispBot\n", encoding="utf-8"
    )
    monkeypatch.setattr(wispbyte_entry, "ROOT", root_dir)
    monkeypatch.setattr(wispbyte_entry, "HERE", wisp_dir)
    monkeypatch.setenv("PREFIX", "-")
    _unset_env(monkeypatch, "DISCORD_TOKEN", "BOT_NAME")

    report = "\n".join(wispbyte_entry._load_dotenv_files())

    assert os.environ["DISCORD_TOKEN"] == "wisp-token"
    assert os.environ["BOT_NAME"] == "WispBot"
    assert os.environ["PREFIX"] == "-"
    assert "DISCORD_TOKEN=file" in report
    assert "root-token" not in report
    assert "wisp-token" not in report


def test_env_files_fill_blank_panel_vars_with_wispbyte_priority(
    wispbyte_entry, monkeypatch, tmp_path
):
    root_dir = tmp_path / "repo"
    wisp_dir = root_dir / "Wispbyte"
    wisp_dir.mkdir(parents=True)
    (root_dir / ".env").write_text(
        "BOT_SERVER_MODE=cluster\n"
        "BOT_SERVERS=root=https://root.test\n"
        "DISCORD_TOKEN=root-token\n",
        encoding="utf-8",
    )
    (wisp_dir / ".env").write_text(
        "BOT_SERVER_MODE=worker\nDISCORD_TOKEN=wisp-token\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(wispbyte_entry, "ROOT", root_dir)
    monkeypatch.setattr(wispbyte_entry, "HERE", wisp_dir)
    monkeypatch.setenv("BOT_SERVER_MODE", "")
    monkeypatch.setenv("BOT_SERVERS", "  ")
    _unset_env(monkeypatch, "DISCORD_TOKEN")

    report = "\n".join(wispbyte_entry._load_dotenv_files())

    assert os.environ["BOT_SERVER_MODE"] == "worker"
    assert os.environ["DISCORD_TOKEN"] == "wisp-token"
    assert os.environ["BOT_SERVERS"] == "root=https://root.test"
    assert "BOT_SERVER_MODE=env-empty->file" in report
    assert "BOT_SERVERS=env-empty->file" in report
    assert "DISCORD_TOKEN=file" in report
    assert "root-token" not in report
    assert "wisp-token" not in report


def test_load_root_bot_rejects_incomplete_repository(wispbyte_entry, monkeypatch, tmp_path):
    monkeypatch.setattr(wispbyte_entry, "ROOT", tmp_path)

    with pytest.raises(FileNotFoundError, match="Repositorio incompleto"):
        wispbyte_entry.load_root_bot()


def test_load_root_bot_loads_real_root_entrypoint(wispbyte_entry):
    root_bot = wispbyte_entry.load_root_bot()

    assert Path(root_bot.__file__).resolve() == (ROOT / "bot.py").resolve()
    assert callable(root_bot.main)


def test_main_prints_ffmpeg_and_returns_root_exit_code(wispbyte_entry, monkeypatch, capsys):
    monkeypatch.setattr(wispbyte_entry, "prepare_environment", lambda: "/fake/ffmpeg")
    monkeypatch.setattr(
        wispbyte_entry,
        "load_root_bot",
        lambda: SimpleNamespace(main=lambda: 7),
    )

    assert wispbyte_entry.main() == 7
    assert "[wispbyte] FFmpeg: /fake/ffmpeg" in capsys.readouterr().out


def test_main_reports_incomplete_repo_without_traceback(wispbyte_entry, monkeypatch, capsys):
    monkeypatch.setattr(wispbyte_entry, "prepare_environment", lambda: "/fake/ffmpeg")

    def broken_loader():
        raise FileNotFoundError("Repositorio incompleto: explique no README")

    monkeypatch.setattr(wispbyte_entry, "load_root_bot", broken_loader)

    assert wispbyte_entry.main() == 2
    captured = capsys.readouterr()
    assert "[wispbyte] ERRO: Repositorio incompleto" in captured.err


def test_wispbyte_env_example_is_safe_and_wispbyte_ready():
    text = (WISP_DIR / ".env.example").read_text(encoding="utf-8")
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()

    assert values["DISCORD_TOKEN"] == "seu_token_aqui"
    assert values["FFMPEG_PATH"] == ""
    assert values["ESPEAK_PATH"] == ""
    assert values["DATA_DIR"] == "Wispbyte/data"
    assert values["CACHE_MAX_MB"] == "64"
    assert values["BOT_NAME"] == "Legere Bot"
