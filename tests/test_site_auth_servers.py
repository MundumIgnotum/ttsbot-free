"""Testes do suporte a vários servidores de login no site (escolha pelo menor ping).

`docs/auth-config.js` pode listar várias URLs em `apiBases`; `docs/app.js` testa
`GET <servidor>/health` em todos ao mesmo tempo, usa o de menor ping, guarda o
escolhido em `sessionStorage` (`ttsbot.auth_server`) para o retorno do OAuth e
expõe `window.LEGERE_AUTH_SERVERS` para o `admin.js` usar o mesmo servidor.
Com um único servidor configurado nada disso muda (sem teste de ping).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def _read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def test_auth_config_keeps_single_server_and_documents_multi_server_options():
    source = _read("auth-config.js")
    comments, active = source.split("window.LEGERE_AUTH_CONFIG", 1)
    assert 'apiBase: "https://legere-auth.wispbyte.app"' in active
    # Por omissão continua um único servidor (comportamento anterior preservado).
    assert "apiBases" not in active
    for needle in (
        "apiBases",
        "/health",
        "menor ping",
        "pingTimeoutMs",
        "healthPath",
        "ttsbot.auth_server",
    ):
        assert needle in comments, needle
    # Nunca pode haver segredo no arquivo público.
    assert "secret" not in active.lower()


def test_app_config_accepts_api_bases_dedup_and_ping_options():
    source = _read("app.js")
    assert 'apiBase: bases[0] || ""' in source
    assert "if (Array.isArray(cfg.apiBases)) {" in source
    assert "if (base && !bases.includes(base)) bases.push(base);" in source
    assert 'const DEFAULT_HEALTH_PATH = "/health";' in source
    assert "const DEFAULT_PING_TIMEOUT_MS = 2500;" in source
    assert "const AUTH_SERVER_CACHE_MS = 60000;" in source
    assert 'const healthPath = healthRaw.startsWith("/") ? healthRaw : DEFAULT_HEALTH_PATH;' in source
    assert "Number.isFinite(timeoutRaw) && timeoutRaw > 0 ? timeoutRaw : DEFAULT_PING_TIMEOUT_MS;" in source


def test_single_server_is_used_without_ping_and_multi_pings_health_in_parallel():
    source = _read("app.js")
    # Sem servidores: modo estático. Um servidor: usa direto, sem fetch /health.
    assert re.search(
        r"if \(apiBases\.length === 0\) \{\s*return rememberAuthSelection\(makeAuthSelection\(\)\);",
        source,
    )
    assert re.search(
        r"if \(apiBases\.length === 1\) \{\s*return rememberAuthSelection\("
        r"makeAuthSelection\(\{ base: apiBases\[0\], candidates: apiBases \}\)\);",
        source,
    )
    # 2+ servidores: ping em todos ao mesmo tempo via GET <base><healthPath>.
    assert "apiBases.map((base) => pingAuthServer(base, healthPath, pingTimeoutMs))" in source
    assert "const results = await Promise.all(" in source
    assert "const request = fetch(`${base}${healthPath}`, options);" in source
    assert 'const options = { method: "GET", cache: "no-store" };' in source
    assert "if (!response || !response.ok) return { base, ok: false, latencyMs: null };" in source
    assert "if (best === null || result.latencyMs < best.latencyMs) best = result;" in source
    # Timeout por ping (AbortController quando existe + corrida com setTimeout).
    assert 'if (typeof AbortController === "function") {' in source
    assert "const timeout = new Promise((_resolve, reject) => {" in source
    assert "const response = await Promise.race([request, timeout]);" in source
    # Se todos falharem: usa o servidor guardado (se ainda válido) ou o primeiro.
    assert "base: storedValid ? stored : apiBases[0]," in source
    assert 'fallback: storedValid ? "stored" : "first",' in source


def test_selected_server_is_stored_and_kept_on_oauth_callback_and_session():
    source = _read("app.js")
    assert 'authServer: "ttsbot.auth_server",' in source
    # startServerOAuth grava o servidor escolhido antes de redirecionar.
    start_server = re.search(r"function startServerOAuth\(apiBase, flow, inviteGuild\) \{(.*?)\n\}", source, re.S)
    assert start_server
    body = start_server.group(1)
    assert "storageSet(STORAGE_KEYS.authServer, apiBase);" in body
    assert body.index("storageSet(STORAGE_KEYS.authServer, apiBase);") < body.index(
        "window.location.assign("
    )
    assert re.search(
        r'function authCallbackActive\(\) \{.*?query\.has\("auth"\) \|\| query\.has\("handoff"\)',
        source,
        re.S,
    )
    assert (
        "const sticky = storedValid && (authCallbackActive() || Boolean(currentSessionToken()));"
        in source
    )
    assert "if (sticky) {" in source
    assert "sticky: true" in source


def test_auth_mode_note_keeps_single_server_text_and_explains_multi_server_choice():
    source = _read("app.js")
    # Texto do modo de um servidor continua igual ao de antes.
    assert 'return base ? `Servidor de login conectado (${base})` : "";' in source
    assert "Servidores de login conectados (${count}): usando ${base}${suffix}" in source
    assert "menor ping: ${Math.round(selected.latencyMs)} ms" in source
    assert "sem resposta ao teste de ping" in source
    assert 'selected.fallback === "stored" ? "último servidor usado" : "primeiro disponível"' in source
    assert "`${authServerSummary()}: ao entrar com o Discord, seus logins, `" in source
    assert "docs/auth-config.js (apiBase ou apiBases)" in source


def test_auth_servers_shared_api_and_selection_before_render_and_routes():
    source = _read("app.js")
    assert "window.LEGERE_AUTH_SERVERS = Object.freeze({" in source
    for key in ("normalizeBase:", "candidates:", "current:", "selected:", "select:"):
        assert key in source, key

    init_match = re.search(r"async function init\(\) \{(.*?)\n\}", source, re.S)
    assert init_match
    init_body = init_match.group(1)
    select_at = init_body.index("await selectAuthServer()")
    assert select_at < init_body.index("renderAuthMode()")
    assert select_at < init_body.index("handleOAuthCallback()")

    start_match = re.search(r"async function startOAuth\(flow, inviteGuild\) \{(.*?)\n\}", source, re.S)
    assert start_match
    start_body = start_match.group(1)
    assert "const { base: apiBase } = await selectAuthServer();" in start_body
    assert start_body.index("await selectAuthServer()") < start_body.index(
        "startServerOAuth(apiBase, flow, inviteGuild)"
    )
    # O handoff (?auth/handoff) também resolve o servidor escolhido/guardado.
    callback_match = re.search(r"async function handleOAuthCallback\(\) \{(.*?)\n\}", source, re.S)
    assert callback_match
    callback_body = callback_match.group(1)
    assert "const { base: apiBase } = await selectAuthServer();" in callback_body

    # Nenhum ponto sobrou a ler só authConfig().apiBase em vez do servidor ativo.
    assert "authConfig().apiBase ?" not in source
    assert "const { apiBase } = authConfig();" not in source
    assert "const apiBase = activeApiBase();" in source


def test_admin_uses_shared_selected_auth_server_with_legacy_fallback():
    source = _read("admin.js")
    match = re.search(r"function authApiBase\(\) \{(.*?)\n  \}", source, re.S)
    assert match
    body = match.group(1)
    assert "window.LEGERE_AUTH_SERVERS" in body
    assert "shared.current()" in body
    assert "window.LEGERE_AUTH_CONFIG" in body
    assert "Array.isArray(cfg.apiBases)" in body
    assert "${apiBase}/api/admin/login" in source
