"""Voice, language and mode catalogs.

All TTS engines used here are free:
  * ``edge``  - Microsoft Edge online neural voices (via ``edge-tts``, no API key)
  * ``gtts``  - Google Translate TTS (via ``gTTS``, no API key)
  * ``espeak`` - local eSpeak NG binary (optional, no API key)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

MODES: tuple[str, ...] = ("edge", "gtts", "espeak")
DEFAULT_MODE = "edge"

MODE_ALIASES: dict[str, str] = {
    "edge": "edge",
    "neural": "edge",
    "ms": "edge",
    "microsoft": "edge",
    # The paid modes of the original bot are replaced by the free neural Edge mode.
    "polly": "edge",
    "gcloud": "edge",
    "google_cloud": "edge",
    "azure": "edge",
    "gtts": "gtts",
    "google": "gtts",
    "googletranslate": "gtts",
    "gtx": "gtts",
    "espeak": "espeak",
    "espeakng": "espeak",
    "espeak-ng": "espeak",
    "espeak_ng": "espeak",
}

MODE_LABELS: dict[str, str] = {
    "edge": "Edge Neural TTS (free, 300+ voices)",
    "gtts": "Google Translate TTS (free)",
    "espeak": "eSpeak NG (free, local)",
}

# Slash command choices: (value, display name)
MODE_CHOICES: list[tuple[str, str]] = [
    ("edge", "edge — Edge Neural TTS (free, 300+ voices) (default)"),
    ("gtts", "gtts — Google Translate TTS (free)"),
    ("espeak", "espeak — eSpeak NG (free, local)"),
]

DEFAULT_VOICES: dict[str, str] = {
    "edge": "en-US-AriaNeural",
    "gtts": "en",
    "espeak": "en",
}

# (min, default, max, kind)
SPEAKING_RATE_INFO: dict[str, tuple[float, float, float, str]] = {
    "edge": (0.25, 1.0, 4.0, "x"),
    "gtts": (0.25, 1.0, 4.0, "x"),
    "espeak": (80.0, 150.0, 450.0, " words per minute"),
}

# Common locale tags people type that gTTS itself spells differently
# (gTTS uses ``pt`` for Brazilian Portuguese and plain ``en`` for English).
GTTS_ALIASES: dict[str, str] = {
    "pt-br": "pt",
    "pt_br": "pt",
    "ptbr": "pt",
    "en-us": "en",
    "en_us": "en",
    "en-gb": "en",
    "en_gb": "en",
    "es-es": "es",
    "es-mx": "es",
    "fr-fr": "fr",
    "de-de": "de",
    "it-it": "it",
    "ja-jp": "ja",
    "ko-kr": "ko",
    "ru-ru": "ru",
    "zh": "zh-CN",
    "zh-cn": "zh-CN",
    "zh-tw": "zh-TW",
}

PITCH_RANGE: tuple[int, int] = (-50, 50)  # Hz offset, edge only
VOLUME_RANGE: tuple[int, int] = (-90, 100)  # % offset, edge only

GTTS_LANGS: dict[str, str] = {
    "af": "Afrikaans",
    "am": "Amharic",
    "ar": "Arabic",
    "bg": "Bulgarian",
    "bn": "Bengali",
    "bs": "Bosnian",
    "ca": "Catalan",
    "cs": "Czech",
    "cy": "Welsh",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "et": "Estonian",
    "eu": "Basque",
    "fi": "Finnish",
    "fr": "French",
    "fr-CA": "French (Canada)",
    "gl": "Galician",
    "gu": "Gujarati",
    "ha": "Hausa",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "is": "Icelandic",
    "it": "Italian",
    "iw": "Hebrew",
    "ja": "Japanese",
    "jw": "Javanese",
    "km": "Khmer",
    "kn": "Kannada",
    "ko": "Korean",
    "la": "Latin",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "ml": "Malayalam",
    "mr": "Marathi",
    "ms": "Malay",
    "my": "Myanmar (Burmese)",
    "ne": "Nepali",
    "nl": "Dutch",
    "no": "Norwegian",
    "pa": "Punjabi (Gurmukhi)",
    "pl": "Polish",
    "pt": "Portuguese (Brazil)",
    "pt-PT": "Portuguese (Portugal)",
    "ro": "Romanian",
    "ru": "Russian",
    "si": "Sinhala",
    "sk": "Slovak",
    "sq": "Albanian",
    "sr": "Serbian",
    "su": "Sundanese",
    "sv": "Swedish",
    "sw": "Swahili",
    "ta": "Tamil",
    "te": "Telugu",
    "th": "Thai",
    "tl": "Filipino",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "yue": "Cantonese",
    "zh": "Chinese (Mandarin)",
    "zh-CN": "Chinese (Simplified)",
    "zh-TW": "Chinese (Mandarin/Taiwan)",
}

# Languages accepted by the free translation backend (Google Translate endpoint).
TRANSLATION_LANGS: dict[str, str] = {
    "af": "Afrikaans",
    "sq": "Albanian",
    "am": "Amharic",
    "ar": "Arabic",
    "hy": "Armenian",
    "az": "Azerbaijani",
    "eu": "Basque",
    "be": "Belarusian",
    "bn": "Bengali",
    "bs": "Bosnian",
    "bg": "Bulgarian",
    "ca": "Catalan",
    "ceb": "Cebuano",
    "zh-CN": "Chinese (Simplified)",
    "zh-TW": "Chinese (Traditional)",
    "co": "Corsican",
    "hr": "Croatian",
    "cs": "Czech",
    "da": "Danish",
    "nl": "Dutch",
    "en": "English",
    "eo": "Esperanto",
    "et": "Estonian",
    "fi": "Finnish",
    "fr": "French",
    "fy": "Frisian",
    "gl": "Galician",
    "ka": "Georgian",
    "de": "German",
    "el": "Greek",
    "gu": "Gujarati",
    "ht": "Haitian Creole",
    "ha": "Hausa",
    "haw": "Hawaiian",
    "he": "Hebrew",
    "hi": "Hindi",
    "hmn": "Hmong",
    "hu": "Hungarian",
    "is": "Icelandic",
    "ig": "Igbo",
    "id": "Indonesian",
    "ga": "Irish",
    "it": "Italian",
    "ja": "Japanese",
    "jv": "Javanese",
    "kn": "Kannada",
    "kk": "Kazakh",
    "km": "Khmer",
    "rw": "Kinyarwanda",
    "ko": "Korean",
    "ku": "Kurdish",
    "ky": "Kyrgyz",
    "lo": "Lao",
    "la": "Latin",
    "lv": "Latvian",
    "lt": "Lithuanian",
    "lb": "Luxembourgish",
    "mk": "Macedonian",
    "mg": "Malagasy",
    "ms": "Malay",
    "ml": "Malayalam",
    "mt": "Maltese",
    "mi": "Maori",
    "mr": "Marathi",
    "mn": "Mongolian",
    "my": "Myanmar",
    "ne": "Nepali",
    "no": "Norwegian",
    "ny": "Nyanja",
    "or": "Odia",
    "ps": "Pashto",
    "fa": "Persian",
    "pl": "Polish",
    "pt": "Portuguese",
    "pa": "Punjabi",
    "ro": "Romanian",
    "ru": "Russian",
    "sm": "Samoan",
    "gd": "Scots Gaelic",
    "sr": "Serbian",
    "st": "Sesotho",
    "sn": "Shona",
    "sd": "Sindhi",
    "si": "Sinhala",
    "sk": "Slovak",
    "sl": "Slovenian",
    "so": "Somali",
    "es": "Spanish",
    "su": "Sundanese",
    "sw": "Swahili",
    "sv": "Swedish",
    "tl": "Filipino",
    "tg": "Tajik",
    "ta": "Tamil",
    "tt": "Tatar",
    "te": "Telugu",
    "th": "Thai",
    "tr": "Turkish",
    "tk": "Turkmen",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "ug": "Uyghur",
    "uz": "Uzbek",
    "vi": "Vietnamese",
    "cy": "Welsh",
    "xh": "Xhosa",
    "yi": "Yiddish",
    "yo": "Yoruba",
    "zu": "Zulu",
}

ESPEAK_FALLBACK_VOICES: list[str] = [
    "af",
    "ar",
    "bg",
    "bn",
    "bs",
    "ca",
    "cs",
    "cy",
    "da",
    "de",
    "el",
    "en",
    "en-gb",
    "en-us",
    "es",
    "es-419",
    "et",
    "eu",
    "fa",
    "fi",
    "fr",
    "hi",
    "hr",
    "hu",
    "id",
    "is",
    "it",
    "ja",
    "ko",
    "cmn",
    "nl",
    "no",
    "pl",
    "pt",
    "pt-br",
    "ro",
    "ru",
    "sk",
    "sl",
    "sq",
    "sr",
    "sv",
    "sw",
    "ta",
    "tr",
    "uk",
    "vi",
]

_NEURAL_SUFFIX = "neural"


def normalize_mode(value: str | None) -> str | None:
    """Turn user input (including legacy/paid mode names) into a canonical mode."""
    if value is None:
        return None
    return MODE_ALIASES.get(str(value).strip().lower())


def default_voice(mode: str) -> str:
    return DEFAULT_VOICES.get(mode, DEFAULT_VOICES[DEFAULT_MODE])


def _slim_edge_voice(raw: dict[str, Any]) -> dict[str, str]:
    friendly = raw.get("FriendlyName") or raw.get("friendly_name") or ""
    locale = raw.get("Locale") or raw.get("locale") or ""
    language = raw.get("language")
    if not language:
        language = friendly.split(" - ", 1)[1] if " - " in friendly else locale
    return {
        "id": raw.get("ShortName") or raw.get("id") or "",
        "locale": locale,
        "gender": raw.get("Gender") or raw.get("gender") or "Unknown",
        "language": language,
        "friendly_name": friendly,
    }


class Catalog:
    """Holds every voice/language list and resolves user input to canonical ids."""

    def __init__(self, data_dir: Path, *, refresh_hours: float = 24.0, espeak_path: str | None = None):
        self.data_dir = Path(data_dir)
        self.refresh_hours = refresh_hours
        self.espeak_path = espeak_path

        self.edge_voices: list[dict[str, str]] = []
        self.edge_by_id: dict[str, dict[str, str]] = {}
        self._edge_short: dict[str, list[str]] = {}
        self._edge_pages: list[tuple[str, str, str]] | None = None  # (locale, language, body)

        self.gtts_langs: dict[str, str] = dict(GTTS_LANGS)
        self.translation_langs: dict[str, str] = dict(TRANSLATION_LANGS)

        self.espeak_binary: str | None = None
        self.espeak_voices: list[str] = list(ESPEAK_FALLBACK_VOICES)

        self._refresh_task: asyncio.Task[None] | None = None

        bundled = Path(__file__).resolve().parent / "data" / "edge_voices.json"
        self._cache_path = self.data_dir / "edge_voices.json"
        voices_file = self._cache_path if self._cache_path.exists() else bundled
        self._load_edge_file(voices_file)

    # ------------------------------------------------------------- edge voices
    def _load_edge_file(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            voices = [_slim_edge_voice(v) for v in data.get("voices", [])]
            voices = [v for v in voices if v["id"]]
            if voices:
                self._apply_edge_voices(voices)
        except Exception:  # pragma: no cover - defensive
            log.exception("Failed to load edge voices from %s", path)

    def _apply_edge_voices(self, voices: list[dict[str, str]]) -> None:
        voices = sorted(voices, key=lambda v: (v["language"].lower(), v["locale"], v["id"]))
        self.edge_voices = voices
        self.edge_by_id = {v["id"].lower(): v for v in voices}
        short: dict[str, list[str]] = {}
        for v in voices:
            vid = v["id"]
            parts = vid.split("-", 2)
            if len(parts) == 3:
                name = parts[2]
            else:
                name = vid
            name_l = name.lower()
            short.setdefault(name_l, []).append(vid)
            if name_l.endswith(_NEURAL_SUFFIX):
                short.setdefault(name_l[: -len(_NEURAL_SUFFIX)], []).append(vid)
        self._edge_short = short
        self._edge_pages = None

    async def refresh_edge_voices(self) -> bool:
        """Fetch the current voice list from Microsoft (free, no key)."""
        try:
            import edge_tts

            raw = await asyncio.wait_for(edge_tts.list_voices(), timeout=20)
            voices = [_slim_edge_voice(v) for v in raw]
            voices = [v for v in voices if v["id"]]
            if not voices:
                return False
            self._apply_edge_voices(voices)
            payload = {"fetched_at": int(time.time()), "voices": self.edge_voices}
            tmp = self._cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self._cache_path)
            log.info("Refreshed Edge voices: %d voices", len(voices))
            return True
        except Exception as exc:
            log.warning("Could not refresh Edge voices (%s); using cached list", exc)
            return False

    # ------------------------------------------------------------------ espeak
    @staticmethod
    def _find_espeak(configured: str | None) -> str | None:
        if configured:
            if Path(configured).exists():
                return configured
            found = shutil.which(configured)
            if found:
                return found
        for name in ("espeak-ng", "espeak-ng.exe", "espeak", "espeak.exe"):
            found = shutil.which(name)
            if found:
                return found
        return None

    @staticmethod
    def _list_espeak_voices(binary: str) -> list[str]:
        try:
            proc = subprocess.run(
                [binary, "--voices"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except Exception:
            return []
        voices: list[str] = []
        for line in (proc.stdout or "").splitlines()[1:]:
            match = re.match(r"^\s*\d+\s+(\S+)", line)
            if match:
                code = match.group(1).strip()
                if code and code not in voices:
                    voices.append(code)
        return voices

    async def load(self) -> None:
        """Detect optional local engines and schedule a background voice refresh."""
        self.espeak_binary = await asyncio.to_thread(self._find_espeak, self.espeak_path)
        if self.espeak_binary:
            voices = await asyncio.to_thread(self._list_espeak_voices, self.espeak_binary)
            if voices:
                self.espeak_voices = voices
            log.info("eSpeak NG found at %s (%d voices)", self.espeak_binary, len(self.espeak_voices))
        else:
            log.info("eSpeak NG not found; the `espeak` mode stays unavailable until it is installed")

        if self.refresh_hours > 0:
            stale = True
            if self._cache_path.exists():
                age_hours = (time.time() - self._cache_path.stat().st_mtime) / 3600
                stale = age_hours >= self.refresh_hours
            if stale:
                self._refresh_task = asyncio.create_task(self.refresh_edge_voices())

    async def close(self) -> None:
        if self._refresh_task and not self._refresh_task.done():
            self._refresh_task.cancel()

    # ----------------------------------------------------------------- queries
    def default_voice(self, mode: str) -> str:
        return default_voice(mode)

    def _gtts_alias(self, lower: str) -> str | None:
        target = GTTS_ALIASES.get(lower)
        if target is None:
            return None
        for code in self.gtts_langs:
            if code.lower() == target.lower():
                return code
        return None

    def is_valid_voice(self, mode: str, voice: str | None) -> bool:
        if not voice:
            return False
        if mode == "edge":
            return voice.lower() in self.edge_by_id
        if mode == "gtts":
            lower = voice.lower()
            if any(code.lower() == lower for code in self.gtts_langs):
                return True
            return self._gtts_alias(lower) is not None
        if mode == "espeak":
            return voice.lower() in {v.lower() for v in self.espeak_voices}
        return False

    def resolve_voice(self, mode: str, value: str | None) -> str | None:
        """Resolve a (possibly partial) voice input into its canonical identifier."""
        if value is None:
            return None
        raw = str(value).strip()
        if not raw:
            return None
        lower = raw.lower()

        if mode == "edge":
            hit = self.edge_by_id.get(lower)
            if hit:
                return hit["id"]
            short = self._edge_short.get(lower)
            if short and len(set(short)) == 1:
                return short[0]
            prefix = [v["id"] for v in self.edge_voices if v["id"].lower().startswith(lower)]
            if len(prefix) == 1:
                return prefix[0]
            contains = [v["id"] for v in self.edge_voices if lower in v["id"].lower()]
            if len(contains) == 1:
                return contains[0]
            # Allow matching by friendly name, e.g. "Aria Online".
            friendly = [
                v["id"]
                for v in self.edge_voices
                if lower in v["friendly_name"].lower()
            ]
            if len(friendly) == 1:
                return friendly[0]
            return None

        if mode == "gtts":
            for code in self.gtts_langs:
                if code.lower() == lower:
                    return code
            alias = self._gtts_alias(lower)
            if alias is not None:
                return alias
            for code, name in self.gtts_langs.items():
                if name.lower() == lower:
                    return code
            return None

        if mode == "espeak":
            for code in self.espeak_voices:
                if code.lower() == lower:
                    return code
            return None

        return None

    def voice_display(self, mode: str, voice: str) -> str:
        if mode == "edge":
            info = self.edge_by_id.get(voice.lower())
            if info:
                return f"{info['id']} - {info['language']} ({info['gender']})"
            return voice
        if mode == "gtts":
            name = self.gtts_langs.get(voice)
            return f"{voice} - {name}" if name else voice
        return voice

    def voice_label(self, mode: str, voice: str) -> str:
        """Short label used in 'Changed your voice to X' style messages."""
        if mode == "gtts":
            return self.gtts_langs.get(voice, voice)
        return voice

    def resolve_translation_lang(self, value: str | None) -> str | None:
        """Resolve a translation language code or English name to its canonical code."""
        if value is None:
            return None
        raw = str(value).strip()
        if not raw:
            return None
        if raw in self.translation_langs:
            return raw
        lower = raw.lower()
        for code in self.translation_langs:
            if code.lower() == lower:
                return code
        by_name = [code for code, name in self.translation_langs.items() if name.lower() == lower]
        if len(by_name) == 1:
            return by_name[0]
        return None

    # ------------------------------------------------------------- edge pages
    def _build_edge_pages(self) -> list[tuple[str, str, str]]:
        groups: dict[str, list[dict[str, str]]] = {}
        for v in self.edge_voices:
            groups.setdefault(v["locale"], []).append(v)
        pages: list[tuple[str, str, str]] = []
        for locale, voices in groups.items():
            language = voices[0]["language"]
            lines = [f"**{language}** (`{locale}`)"]
            lines.extend(
                f"`{v['id']}` ({v['gender']})" for v in sorted(voices, key=lambda x: x["id"])
            )
            pages.append((locale, language, "\n".join(lines)))
        pages.sort(key=lambda p: (p[1].lower(), p[0]))
        return pages

    def edge_pages(self) -> list[tuple[str, str, str]]:
        if self._edge_pages is None:
            self._edge_pages = self._build_edge_pages()
        return self._edge_pages

    def page_for_voice(self, mode: str, voice: str) -> int:
        if mode != "edge":
            return 0
        locale = (self.edge_by_id.get(voice.lower()) or {}).get("locale")
        if not locale:
            return 0
        for index, page in enumerate(self.edge_pages()):
            if page[0] == locale:
                return index
        return 0

    # ----------------------------------------------------------- autocomplete
    def autocomplete_voices(
        self, mode: str, current: str, limit: int = 25
    ) -> list[tuple[str, str]]:
        """Return a list of (label, value) choices matching ``current``."""
        cur = (current or "").strip().lower()
        scored: list[tuple[int, str, str]] = []

        if mode == "edge":
            for v in self.edge_voices:
                vid = v["id"]
                hay = f"{vid} {v['language']} {v['gender']}".lower()
                if cur and cur not in hay:
                    continue
                if not cur or vid.lower().startswith(cur):
                    score = 0
                elif cur in vid.lower():
                    score = 1
                else:
                    score = 2
                label = f"{vid} — {v['gender']}, {v['language']}"
                scored.append((score, label[:100], vid))
        elif mode == "gtts":
            for code, name in self.gtts_langs.items():
                hay = f"{code} {name}".lower()
                if cur and cur not in hay:
                    continue
                score = 0 if code.lower().startswith(cur) else 1
                scored.append((score, f"{code} — {name}"[:100], code))
        elif mode == "espeak":
            for code in self.espeak_voices:
                if cur and cur not in code.lower():
                    continue
                score = 0 if code.lower().startswith(cur) else 1
                scored.append((score, code[:100], code))

        scored.sort(key=lambda item: (item[0], item[1].lower()))
        return [(label, value) for _, label, value in scored[:limit]]

    def autocomplete_translation_langs(
        self, current: str, limit: int = 25
    ) -> list[tuple[str, str]]:
        cur = (current or "").strip().lower()
        scored: list[tuple[int, str, str]] = []
        for code, name in self.translation_langs.items():
            hay = f"{code} {name}".lower()
            if cur and cur not in hay:
                continue
            score = 0 if code.lower().startswith(cur) else 1
            scored.append((score, f"{code} — {name}"[:100], code))
        scored.sort(key=lambda item: (item[0], item[1].lower()))
        return [(label, value) for _, label, value in scored[:limit]]

    def supported_voice_codes(self, mode: str) -> Iterable[str]:
        if mode == "gtts":
            return self.gtts_langs.keys()
        if mode == "espeak":
            return self.espeak_voices
        return [v["id"] for v in self.edge_voices]
