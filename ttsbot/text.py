"""Message cleaning pipeline, ported 1:1 from the original bot's ``process.rs``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

import regex

# ----------------------------------------------------------------- regexes
SPOILER_RE = regex.compile(r"\|\|(?s:.)*?\|\|")
CODE_BLOCK_RE = regex.compile(r"```(?s:.)*?```")
CODE_SNIPPET_RE = regex.compile(r"`(?s:.)*?`")
EMOJI_CAPTURE_RE = regex.compile(r"<(a?):([^<>]+):\d+>")
EMOJI_FILTER_RE = regex.compile(r"(?s:<a?:[^<>]+:\d+>)|\p{Emoji_Presentation}")

URL_RE = regex.compile(
    r"(?:https?://|www\.)[^\s<>]+"
    r"|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:com|org|net|io|gg|br|pt|dev|app|me|tv|co|edu|gov|info|xyz|ly|link|site|"
    r"online|store|shop|club|live|fun|ai|to|be|uk|de|fr|jp|ru|cn|eu)"
    r"(?:/[^\s<>]*)?",
    regex.IGNORECASE,
)

USER_MENTION_RE = regex.compile(r"<@!?(\d+)>")
ROLE_MENTION_RE = regex.compile(r"<@&(\d+)>")
CHANNEL_MENTION_RE = regex.compile(r"<#(\d+)>")

ACRONYMS: dict[str, str] = {
    "iirc": "if I recall correctly",
    "afaik": "as far as I know",
    "wdym": "what do you mean",
    "imo": "in my opinion",
    "brb": "be right back",
    "wym": "what you mean",
    "irl": "in real life",
    "jk": "just kidding",
    "btw": "by the way",
    ":)": "smiley face",
    "gtg": "got to go",
    "rn": "right now",
    ":(": "sad face",
    "ig": "i guess",
    "ppl": "people",
    "rly": "really",
    "cya": "see ya",
    "ik": "i know",
    "@": "at",
    "™️": "tm",
}

IMAGE_EXTENSIONS = {"bmp", "gif", "ico", "png", "psd", "svg", "jpg", "jpeg", "webp"}
AUDIO_EXTENSIONS = {"mid", "midi", "mp3", "ogg", "wav", "wma", "flac", "m4a", "opus"}
VIDEO_EXTENSIONS = {"avi", "mp4", "wmv", "m4v", "mpg", "mpeg", "mov", "mkv", "webm"}
COMPRESSED_EXTENSIONS = {"zip", "7z", "rar", "gz", "xz", "tar", "bz2"}
TEXT_EXTENSIONS = {"doc", "docx", "txt", "odt", "rtf", "pdf", "md"}
SCRIPT_EXTENSIONS = {"bat", "sh", "jar", "py", "php", "js", "ps1", "cmd"}
PROGRAM_EXTENSIONS = {"apk", "exe", "msi", "deb"}
DISK_EXTENSIONS = {"dmg", "iso", "img", "ima"}

# Characters that do not count as "real" content when deciding to skip a message.
_SYMBOL_ONLY_CHARS = frozenset(" ?.)'!\":")


# ------------------------------------------------------------------ emojis
def strip_emoji(content: str) -> str:
    return EMOJI_FILTER_RE.sub("", content)


def make_emoji_readable(content: str) -> str:
    def replace(match: regex.Match[str]) -> str:
        is_animated = match.group(1)
        emoji_name = match.group(2)
        prefix = "animated emoji" if is_animated else "emoji"
        return f"{prefix} {emoji_name}"

    return EMOJI_CAPTURE_RE.sub(replace, content)


def run_regex_replacements(content: str, skip_emoji: bool) -> str:
    content = strip_emoji(content) if skip_emoji else make_emoji_readable(content)
    content = SPOILER_RE.sub(". spoiler avoided.", content)
    content = CODE_BLOCK_RE.sub(". code block.", content)
    content = CODE_SNIPPET_RE.sub(". code snippet.", content)
    return content


def parse_acronyms(original: str) -> str:
    return " ".join(ACRONYMS.get(word, word) for word in original.split(" "))


# ------------------------------------------------------------- attachments
def attachments_to_format(attachments: Iterable[Any]) -> str | None:
    attachments = list(attachments)
    if not attachments:
        return None
    if len(attachments) >= 2:
        return "multiple files"

    filename = getattr(attachments[0], "filename", "") or ""
    if "." not in filename:
        return "a file"
    extension = filename.rsplit(".", 1)[-1].lower()

    if extension in IMAGE_EXTENSIONS:
        return "an image file"
    if extension in AUDIO_EXTENSIONS:
        return "an audio file"
    if extension in VIDEO_EXTENSIONS:
        return "a video file"
    if extension in COMPRESSED_EXTENSIONS:
        return "a compressed file"
    if extension in TEXT_EXTENSIONS:
        return "a text file"
    if extension in SCRIPT_EXTENSIONS:
        return "a script file"
    if extension in PROGRAM_EXTENSIONS:
        return "a program file"
    if extension in DISK_EXTENSIONS:
        return "a disk image"
    return "a file"


# ------------------------------------------------------------ text helpers
def remove_repeated_chars(content: str, limit: int) -> str:
    if limit <= 0:
        return content
    out: list[str] = []
    previous: str | None = None
    count = 0
    for char in content:
        if char == previous:
            count += 1
            if count <= limit:
                out.append(char)
        else:
            previous = char
            count = 1
            out.append(char)
    return "".join(out)


def format_message(
    said_name: str | None,
    text: str,
    contained_url: bool,
    attached_file_format: str | None,
    kind: str,
) -> str:
    """Build the spoken sentence. ``kind`` is ``"default"`` or ``"forward"``."""
    forward = kind == "forward"
    has_text = text != ""
    has_url = contained_url
    has_file = attached_file_format is not None

    if said_name is not None:
        if not has_text:
            if has_url and has_file:
                if forward:
                    return f"{said_name} forwarded a message with a link and {attached_file_format}"
                return f"{said_name} sent a link and attached {attached_file_format}"
            if has_url:
                if forward:
                    return f"{said_name} forwarded a message with a link"
                return f"{said_name} sent a link"
            if has_file:
                if forward:
                    return f"{said_name} forwarded a message with {attached_file_format}"
                return f"{said_name} sent {attached_file_format}"
            if forward:
                return f"{said_name} forwarded a message"
            return f"{said_name} sent a message"

        if has_url and has_file:
            if forward:
                return (
                    f"{said_name} forwarded a message with a link, "
                    f"{attached_file_format}, and that says {text}"
                )
            return f"{said_name} sent a link, attached {attached_file_format}, and said {text}"
        if has_url:
            if forward:
                return f"{said_name} forwarded a message with a link that says {text}"
            return f"{said_name} sent a link and said {text}"
        if has_file:
            if forward:
                return f"{said_name} forwarded a message with {attached_file_format} that says {text}"
            return f"{said_name} sent {attached_file_format} and said {text}"
        if forward:
            return f"{said_name} forwarded a message that says {text}"
        return f"{said_name} said {text}"

    # No "X said" prefix
    if not has_text:
        if has_url and has_file:
            if forward:
                return f"forwarded message with a link and {attached_file_format}"
            return f"a link and {attached_file_format}"
        if has_url:
            return "forwarded message with a link" if forward else "a link"
        if has_file:
            if forward:
                return f"forwarded message with {attached_file_format}"
            return attached_file_format  # type: ignore[return-value]
        return "forwarded message" if forward else ""

    if has_url and has_file:
        if forward:
            return f"forwarded message that says {text} with {attached_file_format} and a link"
        return f"{text} with {attached_file_format} and a link"
    if has_url:
        if forward:
            return f"forwarded message that says {text} with a link"
        return f"{text} with a link"
    if has_file:
        if forward:
            return f"forwarded message that says {text} with {attached_file_format}"
        return f"{text} with {attached_file_format}"
    if forward:
        return f"forwarded message that says {text}"
    return text


# ------------------------------------------------------------ content_safe
def content_safe(guild: Any, content: str, mentions: Iterable[Any] | None = None) -> str:
    """Replace raw mentions with readable names (like serenity's content_safe)."""
    mention_names: dict[int, str] = {}
    for mention in mentions or ():
        try:
            name = getattr(mention, "display_name", None) or getattr(mention, "name", None)
            if name:
                mention_names[int(mention.id)] = name
        except Exception:
            continue

    def replace_user(match: regex.Match[str]) -> str:
        user_id = int(match.group(1))
        name = mention_names.get(user_id)
        if name is None and guild is not None:
            member = guild.get_member(user_id)
            if member is not None:
                name = member.display_name
        return f"@{name}" if name else "@unknown"

    def replace_role(match: regex.Match[str]) -> str:
        role_id = int(match.group(1))
        role = guild.get_role(role_id) if guild is not None else None
        return f"@{role.name}" if role is not None else "@deleted-role"

    def replace_channel(match: regex.Match[str]) -> str:
        channel_id = int(match.group(1))
        channel = guild.get_channel(channel_id) if guild is not None else None
        name = getattr(channel, "name", None) if channel is not None else None
        return f"#{name}" if name else "#deleted-channel"

    content = ROLE_MENTION_RE.sub(replace_role, content)
    content = CHANNEL_MENTION_RE.sub(replace_channel, content)
    content = USER_MENTION_RE.sub(replace_user, content)
    return content


# -------------------------------------------------------------------- clean
@dataclass
class CleanInput:
    voice: str
    xsaid: bool
    skip_emoji: bool
    repeated_limit: int  # 0 = disabled/unlimited
    nickname: str | None
    member_nick: str | None
    global_name: str | None
    username: str
    kind: str = "default"  # "default" or "forward"
    attachments: tuple[Any, ...] = ()


def clean(
    content: str,
    data: CleanInput,
    get_should_announce: Callable[[], bool],
) -> str:
    """Clean a message the same way the original bot does before TTS."""
    text = content
    if text == "?":
        text = "what"
        contained_url = False
    else:
        text = run_regex_replacements(text, data.skip_emoji)
        if data.voice.lower().startswith("en"):
            text = parse_acronyms(text)

        filtered = URL_RE.sub("", text)
        contained_url = filtered != text
        if contained_url:
            text = filtered

    attached_file_format = attachments_to_format(data.attachments)
    said_name: str | None = None
    if data.xsaid and get_should_announce():
        said_name = (
            data.nickname
            or data.member_nick
            or data.global_name
            or data.username
        )

    text = format_message(said_name, text.strip(), contained_url, attached_file_format, data.kind)

    if data.repeated_limit and data.repeated_limit > 0:
        text = remove_repeated_chars(text, data.repeated_limit)

    return text


def is_meaningful(text: str) -> bool:
    """False when the message only contains whitespace/punctuation that is not worth reading."""
    return any(char not in _SYMBOL_ONLY_CHARS for char in text)
