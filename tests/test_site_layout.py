"""Testes da organizacao da area do utilizador no site (docs/index.html + app.js).

Garante que, no perfil:
- "Adicionar o Legere Bot ao seu servidor" aparece primeiro;
- as opcoes de voz/preferencias vem logo em seguida (aba principal "Bot e voz");
- as opcoes de administrador, o codigo de verificacao e os comandos /set ficam na aba "Avancados" (oculta por padrao);
- os Primeiros passos mostram o /setup com exemplo de canal e o /join na ordem certa.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "docs" / "index.html"
APP_PATH = ROOT / "docs" / "app.js"

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


class LayoutParser(HTMLParser):
    """Mapeia cada elemento com id: posicao, ancestrais (ids), classes, atributos e texto."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str | None, set[str]]] = []
        self.positions: dict[str, int] = {}
        self.ancestors: dict[str, list[str]] = {}
        self.ancestor_tags: dict[str, list[str]] = {}
        self.classes: dict[str, set[str]] = {}
        self.attrs: dict[str, dict[str, str]] = {}
        self.tags: dict[str, str] = {}
        self._text: dict[str, list[str]] = {}
        self._order = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: (value or "") for key, value in attrs}
        element_id = attr.get("id")
        element_classes = set((attr.get("class") or "").split())
        if element_id:
            self._order += 1
            self.positions[element_id] = self._order
            self.ancestors[element_id] = [s[1] for s in self.stack if s[1]]
            self.ancestor_tags[element_id] = [s[0] for s in self.stack]
            self.classes[element_id] = element_classes
            self.attrs[element_id] = attr
            self.tags[element_id] = tag
            self._text[element_id] = []
        if tag not in VOID_TAGS:
            self.stack.append((tag, element_id, element_classes))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        for _tag, element_id, _classes in self.stack:
            if element_id and element_id in self._text:
                self._text[element_id].append(data)

    def text_of(self, element_id: str) -> str:
        return " ".join("".join(self._text.get(element_id, [])).split())


def _parse() -> LayoutParser:
    parser = LayoutParser()
    parser.feed(HTML_PATH.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _inside(parser: LayoutParser, element_id: str, ancestor_id: str) -> bool:
    return ancestor_id in parser.ancestors.get(element_id, [])


def test_profile_tabs_exist_and_advanced_is_hidden_by_default():
    parser = _parse()
    assert parser.tags["profile-tab-main"] == "button"
    assert parser.tags["profile-tab-advanced"] == "button"
    assert parser.text_of("profile-tab-main") == "Bot e voz"
    assert parser.text_of("profile-tab-advanced") == "Avançados"
    assert "hidden" not in parser.classes["profile-panel-main"]
    assert "hidden" in parser.classes["profile-panel-advanced"]
    assert "active" in parser.classes["profile-tab-main"]
    assert "active" not in parser.classes["profile-tab-advanced"]


def test_add_bot_is_first_and_voice_options_come_right_after():
    parser = _parse()
    order = parser.positions

    # Ambos ficam na aba principal, visivel por padrao.
    for element_id in (
        "bot-invite-box", "invite-guild", "invite-guild-note", "invite-bot",
        "bot-config-box", "config-mode", "config-mode-hint", "config-voice-language",
        "config-voice", "config-voice-hint", "config-speaking-rate",
        "config-speaking-rate-range", "config-speaking-rate-hint",
        "config-pitch-wrap", "config-pitch", "config-pitch-range",
        "config-volume-wrap", "config-volume", "config-volume-range",
        "config-nick", "config-apply", "config-save", "config-apply-note",
        "config-status",
    ):
        assert element_id in parser.positions, element_id
        assert _inside(parser, element_id, "profile-panel-main"), element_id
        assert not _inside(parser, element_id, "profile-panel-advanced"), element_id

    # Ordem: convite do bot primeiro; voz/preferencias logo depois; depois passos e comandos.
    assert order["bot-invite-box"] < order["bot-config-box"]
    assert order["invite-bot"] < order["config-mode"]
    assert order["bot-config-box"] < order["config-apply"] < order["first-steps"]
    assert order["first-steps"] < order["bot-commands-box"]
    assert _inside(parser, "bot-commands-box", "profile-panel-main")

    # O codigo de verificacao fica na aba Avancados, nao na aba principal.
    assert not _inside(parser, "verify-key-box", "profile-panel-main")

    # Nada de configuracao de servidor ou /set antes da voz.
    for advanced_id in ("config-guild", "config-prefix", "config-commands"):
        assert order[advanced_id] > order["bot-config-box"], advanced_id


def test_first_steps_shows_setup_channel_and_join_commands_in_order():
    parser = _parse()
    text = parser.text_of("first-steps")
    assert _inside(parser, "first-steps", "profile-panel-main")
    # O comando exato para configurar o canal de mensagens aparece com exemplo.
    assert "/setup #canal-de-texto" in text
    assert "/setup #geral" in text
    # Demais comandos do fluxo inicial.
    for command in ("/join", "/tts sua mensagem", "/settings", "/leave", "/help"):
        assert command in text, command
    # O /setup (configurar o canal) vem antes do /join.
    assert text.index("/setup #canal-de-texto") < text.index("/join") < text.index("/tts sua mensagem")


def test_advanced_options_are_in_the_advanced_tab():
    parser = _parse()
    advanced_ids = (
        "verify-key-box", "verify-key", "copy-verify-key", "verify-key-note",
        "config-guild", "config-guild-note", "config-clear", "config-empty",
        "config-commands", "config-copy", "config-server-settings",
        "config-prefix", "config-required-prefix", "config-server-mode",
        "config-server-voice", "config-autojoin", "config-xsaid",
        "config-botignore", "config-require-voice", "config-audience-ignore",
        "config-text-in-voice", "config-skip-emoji", "config-translation",
        "config-translation-lang", "config-msg-length", "config-char-limit",
        "config-queue-limit", "config-repeated-chars",
    )
    for element_id in advanced_ids:
        assert element_id in parser.positions, element_id
        assert _inside(parser, element_id, "profile-panel-advanced"), element_id
        assert not _inside(parser, element_id, "profile-panel-main"), element_id

    # Configuracoes de servidor ficam num bloco recolhivel dentro de Avancados.
    assert parser.tags["config-server-settings"] == "details"
    assert "open" not in parser.attrs["config-server-settings"]
    for element_id in ("config-prefix", "config-server-mode", "config-repeated-chars"):
        assert _inside(parser, element_id, "config-server-settings"), element_id


def test_bot_commands_list_is_collapsible_inside_main_tab():
    parser = _parse()
    assert parser.tags["bot-commands-details"] == "details"
    assert "open" not in parser.attrs["bot-commands-details"]
    assert _inside(parser, "bot-commands-list", "bot-commands-details")
    assert _inside(parser, "bot-commands-list", "bot-commands-box")
    assert _inside(parser, "bot-commands-list", "profile-panel-main")


def test_oauth_view_invite_button_first_and_technical_info_in_advanced():
    parser = _parse()
    order = parser.positions
    for element_id in ("discord-invite", "discord-login", "auth-mode-note", "gate-back"):
        assert element_id in parser.positions, element_id
        assert _inside(parser, element_id, "view-oauth"), element_id

    assert order["discord-invite"] < order["discord-login"] < order["auth-mode-note"]
    assert "invite" in parser.classes["discord-invite"]
    assert parser.text_of("discord-invite") == "Adicionar o Legere Bot ao meu servidor"
    assert parser.text_of("discord-login") == "Entrar com Discord"

    # URI de redirecionamento e escopos ficam no bloco recolhivel "Avancados".
    assert parser.tags["oauth-advanced"] == "details"
    assert "open" not in parser.attrs["oauth-advanced"]
    assert "Avançados" in parser.text_of("oauth-advanced")
    for element_id in ("redirect-title", "redirect-uri", "copy-redirect", "redirect-note"):
        assert _inside(parser, element_id, "oauth-advanced"), element_id
        assert _inside(parser, element_id, "view-oauth"), element_id
    assert order["discord-login"] < order["oauth-advanced"]


def test_app_js_switches_tabs_and_keeps_main_tab_on_profile_open():
    source = APP_PATH.read_text(encoding="utf-8")
    assert "function showProfileTab(" in source
    assert '"profile-tab-main"' in source
    assert '"profile-tab-advanced"' in source
    assert '"profile-panel-main"' in source
    assert '"profile-panel-advanced"' in source
    assert re.search(r"function showProfileView\(\)[^{]*\{.*?showProfileTab\(\"main\"\)", source, re.S)
    assert re.search(r"profile-tab-advanced\"\);\s*\n\s*if \(tabAdvanced\) tabAdvanced\.addEventListener\(\"click\", \(\) => showProfileTab\(\"advanced\"\)\)", source)
    # Aba Avancados mencionada na nota do modo estatico (comandos /set ficam la).
    note_match = re.search(r"Modo estático: o site não envia preferências ao bot\.[^\n]+\n?[^\n]*", source)
    assert note_match and "Avançados" in note_match.group(0) and "/set" in note_match.group(0)
