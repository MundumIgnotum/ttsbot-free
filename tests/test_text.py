"""Tests for the message cleaning pipeline (port of the original ``process.rs``)."""

from __future__ import annotations

from types import SimpleNamespace

from ttsbot import text
from ttsbot.text import CleanInput, clean, content_safe, format_message, is_meaningful


class FakeRole:
    def __init__(self, role_id: int, name: str):
        self.id = role_id
        self.name = name


class FakeChannel:
    def __init__(self, channel_id: int, name: str):
        self.id = channel_id
        self.name = name


class FakeGuild:
    def __init__(self):
        self._members = {222: SimpleNamespace(id=222, display_name="Bob")}
        self._roles = {333: FakeRole(333, "Mods")}
        self._channels = {444: FakeChannel(444, "general")}

    def get_member(self, user_id: int):
        return self._members.get(user_id)

    def get_role(self, role_id: int):
        return self._roles.get(role_id)

    def get_channel(self, channel_id: int):
        return self._channels.get(channel_id)


def make_input(**overrides) -> CleanInput:
    values = dict(
        voice="en-US-AriaNeural",
        xsaid=False,
        skip_emoji=False,
        repeated_limit=0,
        nickname=None,
        member_nick=None,
        global_name=None,
        username="alice",
    )
    values.update(overrides)
    return CleanInput(**values)


def announce() -> bool:
    return True


def silent() -> bool:
    return False


# ------------------------------------------------------------------- emojis
def test_custom_emoji_becomes_readable():
    assert text.make_emoji_readable("hi <:smile:123456789012345678>") == "hi emoji smile"
    assert text.make_emoji_readable("hi <a:dance:123456789012345678>") == "hi animated emoji dance"


def test_skip_emoji_removes_custom_and_unicode_emoji():
    stripped = text.strip_emoji("a <:smile:123456789012345678> b 😀 c")
    assert "<:smile" not in stripped
    assert "😀" not in stripped
    assert "a" in stripped and "b" in stripped and "c" in stripped


def test_regex_replacements_spoilers_code_and_emoji():
    content = "||secret|| ```py\nx = 1\n``` look <:wave:123456789012345678>"
    result = text.run_regex_replacements(content, skip_emoji=False)
    assert "secret" not in result
    assert "x = 1" not in result
    assert result.count(". spoiler avoided.") == 1
    assert result.count(". code block.") == 1
    assert "emoji wave" in result

    skipped = text.run_regex_replacements("hi 😀 <:wave:123456789012345678>", skip_emoji=True)
    assert "😀" not in skipped
    assert "wave" not in skipped


def test_regex_replacements_code_snippet():
    result = text.run_regex_replacements("run `print(1)` now", skip_emoji=False)
    assert result == "run . code snippet. now"


# ----------------------------------------------------------------- acronyms
def test_acronyms_are_replaced_word_by_word():
    assert text.parse_acronyms("brb imo this is rly fun") == "be right back in my opinion this is really fun"
    assert text.parse_acronyms("hello world") == "hello world"


def test_acronyms_only_for_english_voices():
    english = clean("brb", make_input(voice="en-US-AriaNeural"), announce)
    assert english == "be right back"

    portuguese = clean("brb", make_input(voice="pt-BR-FranciscaNeural"), announce)
    assert portuguese == "brb"

    gtts_pt = clean("brb", make_input(voice="pt"), announce)
    assert gtts_pt == "brb"


# ------------------------------------------------------------------ mentions
def test_content_safe_replaces_user_role_and_channel_mentions():
    guild = FakeGuild()
    content = "<@111> <@!222> <@&333> <#444> <@&999> <#999> <@999>"
    result = content_safe(guild, content, [SimpleNamespace(id=111, display_name="Alice")])
    assert "@Alice" in result
    assert "@Bob" in result
    assert "@Mods" in result
    assert "#general" in result
    assert "@deleted-role" in result
    assert "#deleted-channel" in result
    assert "@unknown" in result


def test_content_safe_without_guild():
    result = content_safe(None, "<@123> <@&5> <#7>", [])
    assert result == "@unknown @deleted-role #deleted-channel"


# --------------------------------------------------------------- attachments
def test_attachments_to_format():
    def att(filename: str):
        return SimpleNamespace(filename=filename)

    assert text.attachments_to_format([]) is None
    assert text.attachments_to_format([att("a.png")]) == "an image file"
    assert text.attachments_to_format([att("a.MP3")]) == "an audio file"
    assert text.attachments_to_format([att("clip.mp4")]) == "a video file"
    assert text.attachments_to_format([att("archive.zip")]) == "a compressed file"
    assert text.attachments_to_format([att("notes.pdf")]) == "a text file"
    assert text.attachments_to_format([att("run.py")]) == "a script file"
    assert text.attachments_to_format([att("setup.exe")]) == "a program file"
    assert text.attachments_to_format([att("disk.iso")]) == "a disk image"
    assert text.attachments_to_format([att("README")]) == "a file"
    assert text.attachments_to_format([att("weird.xyz")]) == "a file"
    assert text.attachments_to_format([att("a.png"), att("b.png")]) == "multiple files"


# -------------------------------------------------------------- format_message
def test_format_message_combinations():
    assert format_message("Alice", "hello", False, None, "default") == "Alice said hello"
    assert format_message("Alice", "", False, None, "default") == "Alice sent a message"
    assert format_message("Alice", "", True, None, "default") == "Alice sent a link"
    assert format_message("Alice", "", False, "an image file", "default") == "Alice sent an image file"
    assert (
        format_message("Alice", "", True, "an image file", "default")
        == "Alice sent a link and attached an image file"
    )
    assert (
        format_message("Alice", "hi", True, None, "default")
        == "Alice sent a link and said hi"
    )
    assert (
        format_message("Alice", "hi", False, "a file", "default")
        == "Alice sent a file and said hi"
    )
    assert (
        format_message("Alice", "hi", True, "a file", "default")
        == "Alice sent a link, attached a file, and said hi"
    )

    # forward variants
    assert format_message("Alice", "hi", False, None, "forward") == "Alice forwarded a message that says hi"
    assert format_message("Alice", "", False, None, "forward") == "Alice forwarded a message"
    assert format_message("Alice", "", True, None, "forward") == "Alice forwarded a message with a link"
    assert (
        format_message("Alice", "", False, "an image file", "forward")
        == "Alice forwarded a message with an image file"
    )
    assert (
        format_message("Alice", "", True, "a file", "forward")
        == "Alice forwarded a message with a link and a file"
    )

    # no "said" prefix
    assert format_message(None, "", False, None, "default") == ""
    assert format_message(None, "", True, None, "default") == "a link"
    assert format_message(None, "", False, "a file", "default") == "a file"
    assert format_message(None, "", True, "a file", "default") == "a link and a file"
    assert format_message(None, "hello", False, None, "default") == "hello"
    assert format_message(None, "hello", True, None, "default") == "hello with a link"
    assert format_message(None, "hello", False, "a file", "default") == "hello with a file"
    assert format_message(None, "hello", True, "a file", "default") == "hello with a file and a link"
    assert format_message(None, "", False, None, "forward") == "forwarded message"
    assert format_message(None, "", True, None, "forward") == "forwarded message with a link"
    assert format_message(None, "", False, "a file", "forward") == "forwarded message with a file"
    assert format_message(None, "hi", False, None, "forward") == "forwarded message that says hi"
    assert (
        format_message(None, "hi", True, None, "forward")
        == "forwarded message that says hi with a link"
    )
    assert (
        format_message(None, "hi", False, "a file", "forward")
        == "forwarded message that says hi with a file"
    )
    assert (
        format_message(None, "hi", True, "a file", "forward")
        == "forwarded message that says hi with a file and a link"
    )


# ---------------------------------------------------------------------- clean
def test_clean_question_mark_becomes_what():
    assert clean("?", make_input(), announce) == "what"


def test_clean_extracts_url_and_formats_message():
    result = clean("check https://example.com/page now", make_input(), announce)
    assert "https://" not in result
    assert result == "check  now with a link"


def test_clean_url_without_scheme():
    result = clean("visit example.com today", make_input(), announce)
    assert "example.com" not in result
    assert result.endswith("with a link")


def test_clean_xsaid_name_fallbacks():
    kwargs = dict(xsaid=True)
    assert clean("hello", make_input(**kwargs, username="alice"), announce) == "alice said hello"
    assert (
        clean("hello", make_input(**kwargs, username="alice", global_name="Alice G"), announce)
        == "Alice G said hello"
    )
    assert (
        clean(
            "hello",
            make_input(**kwargs, username="alice", global_name="Alice G", member_nick="Server Nick"),
            announce,
        )
        == "Server Nick said hello"
    )
    assert (
        clean(
            "hello",
            make_input(
                **kwargs,
                username="alice",
                global_name="Alice G",
                member_nick="Server Nick",
                nickname="Custom",
            ),
            announce,
        )
        == "Custom said hello"
    )


def test_clean_should_announce_false_skips_said_name():
    assert clean("hello", make_input(xsaid=True, username="alice"), silent) == "hello"


def test_clean_repeated_characters_limit():
    assert clean("heeeeello", make_input(repeated_limit=3), announce) == "heeello"
    assert clean("heeeeello", make_input(repeated_limit=0), announce) == "heeeeello"
    assert clean("aaaa bbbb", make_input(repeated_limit=1), announce) == "a b"
    assert clean("aaabbb", make_input(repeated_limit=5), announce) == "aaabbb"


def test_clean_attachment_only_message():
    photo = SimpleNamespace(filename="photo.png")
    assert (
        clean("", make_input(xsaid=True, username="alice", attachments=(photo,)), announce)
        == "alice sent an image file"
    )
    assert clean("", make_input(attachments=(photo,)), announce) == "an image file"


def test_clean_xsaid_with_attachment_and_text():
    photo = SimpleNamespace(filename="photo.png")
    assert (
        clean("look", make_input(xsaid=True, username="alice", attachments=(photo,)), announce)
        == "alice sent an image file and said look"
    )


def test_clean_forward_kind():
    assert (
        clean("hi", make_input(xsaid=True, username="alice", kind="forward"), announce)
        == "alice forwarded a message that says hi"
    )
    assert clean("hi", make_input(kind="forward"), announce) == "forwarded message that says hi"


def test_is_meaningful():
    assert is_meaningful("hello")
    assert not is_meaningful("")
    assert not is_meaningful(" ?. ")
    assert not is_meaningful(".")
    assert is_meaningful("a")
