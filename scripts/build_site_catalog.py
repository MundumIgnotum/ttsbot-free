"""Gera docs/voices-data.js a partir do catalogo embutido do bot.

O site (GitHub Pages) e estatico e nao tem acesso ao Python do bot; este script
exporta modos, limites, vozes Edge, idiomas gTTS/eSpeak e idiomas de traducao
para o configurador do site usar selects e sliders sem digitar IDs a mao.

Uso:
    python scripts/build_site_catalog.py            # regrava docs/voices-data.js
    python scripts/build_site_catalog.py --check    # falha se o arquivo estiver desatualizado
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ttsbot.catalog import (  # noqa: E402
    DEFAULT_VOICES,
    ESPEAK_FALLBACK_VOICES,
    GTTS_LANGS,
    MODES,
    PITCH_RANGE,
    SPEAKING_RATE_INFO,
    TRANSLATION_LANGS,
    VOLUME_RANGE,
    _slim_edge_voice,
)

EDGE_VOICES_PATH = ROOT / "ttsbot" / "data" / "edge_voices.json"
OUTPUT_PATH = ROOT / "docs" / "voices-data.js"

# Textos em pt-BR exibidos no site (o bot continua respondendo em ingles).
MODE_SITE_TEXT: dict[str, dict[str, str]] = {
    "edge": {
        "label": "Edge Neural TTS (gratis, 300+ vozes)",
        "description": "Vozes neurais da Microsoft. Suporta tom (pitch) e volume.",
    },
    "gtts": {
        "label": "Google Translate TTS (gratis)",
        "description": "Vozes do Google Translate. Tom e volume nao se aplicam.",
    },
    "espeak": {
        "label": "eSpeak NG (local, gratis)",
        "description": "Voz robotica local; a velocidade e em palavras por minuto.",
    },
}

# Passo dos sliders no site (o bot aceita qualquer valor dentro da faixa).
SPEAKING_RATE_STEPS: dict[str, float] = {"edge": 0.05, "gtts": 0.05, "espeak": 5.0}


def load_edge_voices(path: Path = EDGE_VOICES_PATH) -> list[dict[str, str]]:
    """Le as vozes Edge embutidas e ordena igual ao Catalog do bot."""
    data = json.loads(path.read_text(encoding="utf-8"))
    voices = [_slim_edge_voice(raw) for raw in data.get("voices", [])]
    voices = [voice for voice in voices if voice["id"]]
    voices.sort(key=lambda voice: (voice["language"].lower(), voice["locale"], voice["id"]))
    return voices


def build_catalog() -> dict[str, Any]:
    speaking_rate: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        low, default, high, kind = SPEAKING_RATE_INFO[mode]
        speaking_rate[mode] = {
            "min": low,
            "default": default,
            "max": high,
            "step": SPEAKING_RATE_STEPS.get(mode, 0.05),
            "kind": kind.strip(),
        }

    return {
        "modes": [
            {
                "value": mode,
                "label": MODE_SITE_TEXT[mode]["label"],
                "description": MODE_SITE_TEXT[mode]["description"],
            }
            for mode in MODES
        ],
        "defaults": {mode: DEFAULT_VOICES[mode] for mode in MODES},
        "speakingRate": speaking_rate,
        "pitch": {"min": PITCH_RANGE[0], "default": 0, "max": PITCH_RANGE[1], "step": 1},
        "volume": {"min": VOLUME_RANGE[0], "default": 0, "max": VOLUME_RANGE[1], "step": 1},
        "edgeVoices": load_edge_voices(),
        "gttsLangs": [{"code": code, "name": name} for code, name in GTTS_LANGS.items()],
        "espeakVoices": list(ESPEAK_FALLBACK_VOICES),
        "translationLangs": [{"code": code, "name": name} for code, name in TRANSLATION_LANGS.items()],
    }


def render_js(catalog: dict[str, Any]) -> str:
    """Serializa o catalogo de forma deterministica (vozes uma por linha)."""
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    lines = [
        "/* Arquivo gerado por scripts/build_site_catalog.py a partir de ttsbot/catalog.py",
        " * e ttsbot/data/edge_voices.json. Nao edite a mao: rode o script novamente. */",
        "window.LEGERE_VOICES = Object.freeze({",
        f"  modes: {dump(catalog['modes'])},",
        f"  defaults: {dump(catalog['defaults'])},",
        f"  speakingRate: {dump(catalog['speakingRate'])},",
        f"  pitch: {dump(catalog['pitch'])},",
        f"  volume: {dump(catalog['volume'])},",
        "  edgeVoices: [",
    ]
    for voice in catalog["edgeVoices"]:
        lines.append(f"    {dump(voice)},")
    lines.extend(
        [
            "  ],",
            f"  gttsLangs: {dump(catalog['gttsLangs'])},",
            f"  espeakVoices: {dump(catalog['espeakVoices'])},",
            f"  translationLangs: {dump(catalog['translationLangs'])},",
            "});",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera docs/voices-data.js a partir do catalogo do bot.")
    parser.add_argument("--check", action="store_true", help="somente verifica se o arquivo esta atualizado")
    args = parser.parse_args(argv)

    rendered = render_js(build_catalog())
    if args.check:
        current = OUTPUT_PATH.read_text(encoding="utf-8") if OUTPUT_PATH.exists() else ""
        if current != rendered:
            print(f"{OUTPUT_PATH} esta desatualizado; rode python scripts/build_site_catalog.py", file=sys.stderr)
            return 1
        print(f"{OUTPUT_PATH} esta atualizado.")
        return 0

    OUTPUT_PATH.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"Gerado {OUTPUT_PATH} ({len(rendered)} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
