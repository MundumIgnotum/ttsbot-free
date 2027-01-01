/* Legere Bot — painel OAuth2 do Discord (GitHub Pages).
 *
 * Modos:
 *  - Estático (padrão, docs/auth-config.js com apiBase vazio): o fluxo usa o
 *    "authorization code grant" com PKCE (S256) no próprio navegador, usando só
 *    client_id + code_verifier. Nenhum Client Secret é usado neste site público.
 *    Os registros (login, servidores, autorizações, verify_key) ficam no
 *    localStorage deste navegador.
 *  - Servidor de login opcional (auth-server/, apiBase/apiBases preenchido): o
 *    site redireciona para /oauth/login no servidor, que guarda state + PKCE +
 *    o Client Secret, grava login/servidores/autorizações/verify_key e devolve
 *    o utilizador com um código de handoff de uso único. O site troca o
 *    handoff por uma sessão em /api/handoff e carrega o perfil em /api/me.
 *  - Vários servidores de login (apiBases com 2+ URLs): o site testa
 *    GET <servidor>/health em todos ao mesmo tempo e usa o que responder mais
 *    rápido (menor ping); se todos falharem, usa o primeiro (ou o último
 *    servidor usado nesta sessão). Com um único servidor não há teste de ping.
 *    O servidor escolhido fica em sessionStorage (ttsbot.auth_server) para o
 *    retorno do OAuth e as chamadas seguintes continuarem no mesmo servidor.
 *
 * Segurança:
 *  - O login de demonstração (usuário/senha abaixo) roda só no navegador e
 *    serve apenas como portão visual; qualquer pessoa pode ler o app.js.
 *    A identidade real é verificada pelo próprio Discord no OAuth2.
 *  - As permissões (scopes) aceitas são consultadas em GET /oauth2/@me (ou
 *    vindas do servidor de login) e guardadas para o painel admin.
 *  - A área administrativa fica em admin.js e usa dados criptografados
 *    (AES-256-GCM + PBKDF2-SHA256) em admin-data.enc.json.
 */
"use strict";

const BOT_NAME = "Legere Bot";
const CLIENT_ID = "1587907732684410983";
const OAUTH_AUTHORIZE_URL = "https://discord.com/oauth2/authorize";
const API_BASE = "https://discord.com/api/v10";
// Login normal: perfil, e-mail (se permitido), lista de servidores e leitura de mensagens.
const SCOPES = "identify email guilds messages.read";
// Adicionar o bot: "bot" é obrigatório para usar o Legere Bot. A tela do Discord mostra
// exatamente: Adicionar um bot a um servidor (bot), Acessar seu nome de usuário, avatar e
// faixa (identify), Ler todas as mensagens (messages.read) e Criar comandos
// (applications.commands). guilds não é pedido aqui para não acrescentar outra permissão à
// tela; o servidor do convite vem de guild_id no redirecionamento.
const BOT_INVITE_SCOPES = "bot identify messages.read applications.commands";
const BOT_INVITE_PERMISSIONS = "137743424";
// Chave do localStorage compartilhada com admin.js.
const AUTHORIZATIONS_KEY = "legere.authorizations.v1";
// Preferências do configurador do bot salvas neste navegador (por utilizador + servidor).
const BOT_CONFIG_KEY = "legere.botconfig.v1";
// Última lista de servidores gerenciáveis por utilizador (para o convite do bot, que não pede guilds).
const GUILD_CACHE_KEY = "legere.guilds.v1";
// Código de verificação (verify_key) estável por utilizador no modo estático.
const VERIFY_KEYS_KEY = "legere.verifykeys.v1";

// Comandos do Legere Bot exibidos na área do utilizador (com botão Copiar).
const BOT_COMMANDS = [
  ["/join", "Entra no canal de voz em que você está e começa a ler as mensagens."],
  ["/leave", "Sai do canal de voz e para de falar."],
  ["/setup", "Escolhe o canal de texto que o bot deve ler (pede permissão de administrador). Ex.: /setup #geral"],
  ["/settings", "Abre o menu para ajustar as configurações do servidor e as suas preferências."],
  ["/voices", "Mostra as vozes disponíveis e qual voz você está usando."],
  ["/tts", "Gera o áudio TTS na hora e envia no canal de texto. Ex.: /tts olá mundo"],
  ["/set", "Altera uma configuração diretamente. Ex.: /set voice voice:pt-BR-FranciscaNeural"],
  ["/clear", "Limpa a fila de mensagens que ainda vão ser lidas."],
  ["/help", "Mostra a ajuda de todos os comandos do bot."],
  ["/ping", "Mostra a latência atual do bot com o Discord."],
  ["/invite", "Envia o link para adicionar o Legere Bot e entrar no servidor de suporte."],
  ["/translation_languages", "Lista os idiomas disponíveis para tradução automática."],
  ["/setserverviaping", "Mostra os servidores do bot com o ping de cada um e deixa escolher um (ou o automático, de menor ping). Pede permissão de administrador."],
];

// Campos "de servidor" do configurador (não dependem do modo pessoal de voz).
const CONFIG_TEXT_FIELDS = [
  "config-prefix",
  "config-required-prefix",
  "config-server-voice",
  "config-msg-length",
  "config-char-limit",
  "config-queue-limit",
  "config-repeated-chars",
  "config-nick",
];
const CONFIG_SELECT_FIELDS = [
  "config-autojoin",
  "config-xsaid",
  "config-botignore",
  "config-require-voice",
  "config-audience-ignore",
  "config-text-in-voice",
  "config-skip-emoji",
  "config-translation",
  "config-translation-lang",
  "config-server-mode",
];
const CONFIG_SELECT_VALUES = new Set(["", "true", "false", "edge", "gtts", "espeak"]);
const TRANSLATION_LANG_RE = /^[A-Za-z][A-Za-z-]{0,19}$/;

// Ordem dos comandos /set gerados: servidor -> tradução -> limites -> pessoais -> nick.
const CONFIG_COMMAND_PLAN = [
  ["config-prefix", (v) => `/set command_prefix prefix:${quoteArg(v)}`],
  ["config-required-prefix", (v) => `/set required_prefix tts_prefix:${quoteArg(v)}`],
  ["config-server-mode", (v) => `/set server_mode mode:${v}`],
  ["config-server-voice", (v) => `/set server_voice voice:${quoteArg(v)}`],
  ["config-autojoin", (v) => `/set autojoin value:${v}`],
  ["config-xsaid", (v) => `/set xsaid value:${v}`],
  ["config-botignore", (v) => `/set botignore value:${v}`],
  ["config-require-voice", (v) => `/set require_voice value:${v}`],
  ["config-audience-ignore", (v) => `/set audience_ignore value:${v}`],
  ["config-text-in-voice", (v) => `/set text_in_voice value:${v}`],
  ["config-skip-emoji", (v) => `/set skip_emoji value:${v}`],
  ["config-translation", (v) => `/set translation value:${v}`],
  ["config-translation-lang", (v) => `/set translation_lang target_lang:${quoteArg(v)}`],
  ["config-msg-length", (v) => `/set msg_length seconds:${quoteArg(v)}`],
  ["config-char-limit", (v) => `/set char_limit value:${quoteArg(v)}`],
  ["config-queue-limit", (v) => `/set queue_limit value:${quoteArg(v)}`],
  ["config-repeated-chars", (v) => `/set repeated_characters value:${quoteArg(v)}`],
  ["config-mode", (v) => `/set mode mode:${v}`],
  ["config-voice", (v) => `/set voice voice:${quoteArg(v)}`],
  ["config-speaking-rate", (v) => `/set speaking_rate speaking_rate:${quoteArg(v)}`],
  ["config-pitch", (v) => `/set voice_tuning pitch value:${quoteArg(v)}`],
  ["config-volume", (v) => `/set voice_tuning volume value:${quoteArg(v)}`],
  ["config-nick", (v) => `/set nick nickname:${quoteArg(v)}`],
];

// Portão de demonstração (visível no código-fonte de propósito; não é segurança real).
const DEMO_USER = "Utilizauser";
const DEMO_PASSWORD = "PassFuckingHard123";

const STORAGE_KEYS = {
  demo: "ttsbot.demo_ok",
  state: "ttsbot.oauth_state",
  verifier: "ttsbot.oauth_verifier",
  token: "ttsbot.access_token",
  expiresAt: "ttsbot.access_token_expires_at",
  scope: "ttsbot.scope",
  flow: "ttsbot.oauth_flow",
  guildId: "ttsbot.oauth_guild_id",
  guildName: "ttsbot.oauth_guild_name",
  permissions: "ttsbot.oauth_permissions",
  obtainedAt: "ttsbot.token_obtained_at",
  sessionToken: "ttsbot.auth_session_token",
  sessionExpiresAt: "ttsbot.auth_session_expires_at",
  authServer: "ttsbot.auth_server",
};

/* ------------------------------------------- servidor de login (opcional) */
// Vários servidores podem ser configurados em docs/auth-config.js (apiBase e/ou
// apiBases). Com 2+ URLs o site testa GET <servidor>/health em todos ao mesmo
// tempo e usa o que responder mais rápido (menor ping); com uma só URL usa-a
// direto, sem teste. O escolhido fica em sessionStorage para o retorno do OAuth
// (handoff) e a sessão continuarem no mesmo servidor.
const AUTH_SERVER_CACHE_MS = 60000;
const DEFAULT_HEALTH_PATH = "/health";
const DEFAULT_PING_TIMEOUT_MS = 2500;
const authServerState = {
  selected: null,
  key: "",
  at: 0,
  pending: null,
  pendingKey: "",
};

function normalizeAuthBase(raw) {
  const value = typeof raw === "string" ? raw.trim() : "";
  return /^https?:\/\/[^\s]+$/i.test(value) ? value.replace(/\/+$/, "") : "";
}

function authConfig() {
  const cfg = window.LEGERE_AUTH_CONFIG || {};
  const bases = [];
  const add = (raw) => {
    const base = normalizeAuthBase(raw);
    if (base && !bases.includes(base)) bases.push(base);
  };
  add(cfg.apiBase);
  if (Array.isArray(cfg.apiBases)) {
    for (const item of cfg.apiBases) add(item);
  }
  const healthRaw = typeof cfg.healthPath === "string" ? cfg.healthPath.trim() : "";
  const healthPath = healthRaw.startsWith("/") ? healthRaw : DEFAULT_HEALTH_PATH;
  const timeoutRaw = Number(cfg.pingTimeoutMs);
  const pingTimeoutMs =
    Number.isFinite(timeoutRaw) && timeoutRaw > 0 ? timeoutRaw : DEFAULT_PING_TIMEOUT_MS;
  return { apiBase: bases[0] || "", apiBases: bases, healthPath, pingTimeoutMs };
}

// Servidor de login em uso nesta página (depois da seleção, é o escolhido).
function activeApiBase() {
  const selected = authServerState.selected;
  if (selected) return selected.base || "";
  return authConfig().apiBase;
}

function storedAuthServer() {
  return normalizeAuthBase(storageGet(STORAGE_KEYS.authServer));
}

function authCallbackActive() {
  const query = new URLSearchParams(window.location.search || "");
  return query.has("auth") || query.has("handoff");
}

function nowMs() {
  if (typeof performance !== "undefined" && performance && typeof performance.now === "function") {
    return performance.now();
  }
  return Date.now();
}

function makeAuthSelection(overrides) {
  return {
    base: "",
    candidates: [],
    probed: false,
    healthy: null,
    latencyMs: null,
    sticky: false,
    fallback: null,
    ...overrides,
  };
}

function rememberAuthSelection(selection) {
  authServerState.selected = selection;
  authServerState.key = selection.candidates.join("|");
  authServerState.at = Date.now();
  return selection;
}

async function pingAuthServer(base, healthPath, timeoutMs) {
  const started = nowMs();
  let timer = null;
  let manualTimer = null;
  const options = { method: "GET", cache: "no-store" };
  if (typeof AbortController === "function") {
    const controller = new AbortController();
    options.signal = controller.signal;
    timer = window.setTimeout(() => {
      try {
        controller.abort();
      } catch (_err) {
        /* ignora */
      }
    }, timeoutMs);
  }
  try {
    const request = fetch(`${base}${healthPath}`, options);
    // Corrida com timeout próprio: cobre também ambientes sem AbortController.
    const timeout = new Promise((_resolve, reject) => {
      manualTimer = window.setTimeout(() => reject(new Error("timeout")), timeoutMs);
    });
    const response = await Promise.race([request, timeout]);
    const latencyMs = Math.max(0, nowMs() - started);
    if (!response || !response.ok) return { base, ok: false, latencyMs: null };
    return { base, ok: true, latencyMs };
  } catch (_err) {
    return { base, ok: false, latencyMs: null };
  } finally {
    if (timer !== null) window.clearTimeout(timer);
    if (manualTimer !== null) window.clearTimeout(manualTimer);
  }
}

async function selectAuthServer(options) {
  const force = Boolean(options && options.force);
  const { apiBases, healthPath, pingTimeoutMs } = authConfig();
  const key = apiBases.join("|");
  if (
    !force &&
    authServerState.selected &&
    authServerState.key === key &&
    Date.now() - authServerState.at < AUTH_SERVER_CACHE_MS
  ) {
    return authServerState.selected;
  }
  if (authServerState.pending && authServerState.pendingKey === key) {
    return authServerState.pending;
  }

  const stored = storedAuthServer();
  const storedValid = Boolean(stored && apiBases.includes(stored));
  // No retorno do OAuth ou com sessão ativa, mantém o servidor já usado.
  const sticky = storedValid && (authCallbackActive() || Boolean(currentSessionToken()));

  if (apiBases.length === 0) {
    return rememberAuthSelection(makeAuthSelection());
  }
  if (apiBases.length === 1) {
    return rememberAuthSelection(makeAuthSelection({ base: apiBases[0], candidates: apiBases }));
  }
  if (sticky) {
    return rememberAuthSelection(
      makeAuthSelection({ base: stored, candidates: apiBases, sticky: true })
    );
  }

  const pending = (async () => {
    const results = await Promise.all(
      apiBases.map((base) => pingAuthServer(base, healthPath, pingTimeoutMs))
    );
    let best = null;
    for (const result of results) {
      if (!result.ok) continue;
      if (best === null || result.latencyMs < best.latencyMs) best = result;
    }
    if (best) {
      return rememberAuthSelection(
        makeAuthSelection({
          base: best.base,
          candidates: apiBases,
          probed: true,
          healthy: true,
          latencyMs: best.latencyMs,
        })
      );
    }
    return rememberAuthSelection(
      makeAuthSelection({
        base: storedValid ? stored : apiBases[0],
        candidates: apiBases,
        probed: true,
        healthy: false,
        fallback: storedValid ? "stored" : "first",
      })
    );
  })();
  authServerState.pending = pending;
  authServerState.pendingKey = key;
  try {
    return await pending;
  } finally {
    if (authServerState.pending === pending) {
      authServerState.pending = null;
      authServerState.pendingKey = "";
    }
  }
}

function authServerSummary() {
  const { apiBases } = authConfig();
  const base = activeApiBase();
  const selected = authServerState.selected;
  if (apiBases.length <= 1) return base ? `Servidor de login conectado (${base})` : "";
  const count = apiBases.length;
  if (!selected || !selected.probed) {
    const suffix = selected && selected.sticky ? " (sessão atual)" : "";
    return `Servidores de login conectados (${count}): usando ${base}${suffix}`;
  }
  if (selected.healthy && selected.latencyMs !== null) {
    return (
      `Servidores de login conectados (${count}): usando ${base} ` +
      `(menor ping: ${Math.round(selected.latencyMs)} ms)`
    );
  }
  const detail = selected.fallback === "stored" ? "último servidor usado" : "primeiro disponível";
  return (
    `Servidores de login conectados (${count}): sem resposta ao teste de ping; ` +
    `usando ${base} (${detail})`
  );
}

function currentRedirectDisplay() {
  const apiBase = activeApiBase();
  if (apiBase) return `${apiBase}/oauth/callback`;
  return oauthUsable() ? redirectUri() : `${redirectUri()} (abra por http/https para usar)`;
}

function renderAuthMode() {
  const note = $("auth-mode-note");
  if (!note) return;
  const apiBase = activeApiBase();
  note.textContent = apiBase
    ? `${authServerSummary()}: ao entrar com o Discord, seus logins, ` +
      "servidores, autorizações e código de verificação são guardados no servidor e enviados " +
      "automaticamente para o painel administrativo."
    : "Modo estático (GitHub Pages): seus logins, servidores, autorizações e código de " +
      "verificação ficam salvos apenas neste navegador. Para enviar tudo automaticamente ao " +
      "painel administrativo, publique a pasta auth-server/ e coloque a URL do servidor em " +
      "docs/auth-config.js (apiBase ou apiBases).";
}

// Compartilhado com admin.js (que usa o mesmo servidor escolhido).
window.LEGERE_AUTH_SERVERS = Object.freeze({
  normalizeBase: normalizeAuthBase,
  candidates: () => authConfig().apiBases.slice(),
  current: () => activeApiBase(),
  selected: () => {
    const selected = authServerState.selected;
    if (!selected) return null;
    return { ...selected, candidates: selected.candidates.slice() };
  },
  select: (options) => selectAuthServer(options),
});

const $ = (id) => document.getElementById(id);

const views = {
  gate: $("view-gate"),
  oauth: $("view-oauth"),
  profile: $("view-profile"),
  adminLogin: $("view-admin-login"),
  adminPanel: $("view-admin-panel"),
};

function showView(name) {
  for (const [key, element] of Object.entries(views)) {
    element.classList.toggle("hidden", key !== name);
  }
  const card = document.querySelector(".card");
  if (card) card.classList.toggle("admin-wide", name === "adminPanel");
  $("global-error").classList.add("hidden");
  $("global-error").textContent = "";
}

function setGlobalError(message) {
  const box = $("global-error");
  if (!message) {
    box.classList.add("hidden");
    box.textContent = "";
    return;
  }
  box.textContent = message;
  box.classList.remove("hidden");
}

function storageGet(key) {
  try {
    return window.sessionStorage.getItem(key);
  } catch (_err) {
    return null;
  }
}

function storageSet(key, value) {
  try {
    window.sessionStorage.setItem(key, value);
  } catch (_err) {
    /* armazenamento indisponível (modo privado restrito): ignora */
  }
}

function storageRemove(key) {
  try {
    window.sessionStorage.removeItem(key);
  } catch (_err) {
    /* ignora */
  }
}

/* ----------------------------------------------------------- redirect URI */
function redirectUri() {
  let path = window.location.pathname || "/";
  // "/repo/index.html" e "/repo/" levam à mesma página; usa sempre a URL da pasta.
  path = path.replace(/index\.html?$/i, "");
  if (!path.endsWith("/")) path += "/";
  return `${window.location.origin}${path}`;
}

function oauthUsable() {
  return window.location.protocol === "http:" || window.location.protocol === "https:";
}

/* --------------------------------------------------------------- OAuth flow */
function randomState() {
  const bytes = new Uint8Array(16);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function base64Url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return window.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function randomVerifier() {
  // 48 bytes aleatórios -> 64 caracteres base64url (PKCE exige 43 a 128).
  const bytes = new Uint8Array(48);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return base64Url(bytes);
}

async function pkceChallenge(verifier) {
  const digest = await window.crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(verifier)
  );
  return base64Url(new Uint8Array(digest));
}

/* ------------------------------------------ verify_key (modo estático) */
function randomVerifyKey() {
  // 12 bytes aleatórios -> 24 hex -> LGRE-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX (igual ao auth-server).
  const bytes = new Uint8Array(12);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase();
  return `LGRE-${hex.match(/.{4}/g).join("-")}`;
}

function readVerifyKeyStore() {
  try {
    const raw = window.localStorage.getItem(VERIFY_KEYS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch (_err) {
    return {};
  }
}

function stableVerifyKey(userId) {
  const id = String(userId || "");
  if (!id) return "";
  const store = readVerifyKeyStore();
  const existing = store[id];
  if (typeof existing === "string" && /^LGRE(?:-[0-9A-F]{4}){6}$/.test(existing)) return existing;
  const key = randomVerifyKey();
  store[id] = key;
  try {
    const entries = Object.entries(store).slice(-100);
    window.localStorage.setItem(VERIFY_KEYS_KEY, JSON.stringify(Object.fromEntries(entries)));
  } catch (_err) {
    /* localStorage indisponível: o código vale só para esta página */
  }
  return key;
}

function renderVerifyKey(verifyKey, note) {
  const keyEl = $("verify-key");
  const copyBtn = $("copy-verify-key");
  const noteEl = $("verify-key-note");
  if (!keyEl) return;
  const value = typeof verifyKey === "string" ? verifyKey.trim() : "";
  keyEl.textContent = value || "—";
  if (copyBtn) copyBtn.disabled = !value;
  if (noteEl) noteEl.textContent = note || "";
}

/* ------------------------------------------ sessão do servidor de login */
function currentSessionToken() {
  const token = storageGet(STORAGE_KEYS.sessionToken);
  if (!token) return null;
  const expiresAt = Number(storageGet(STORAGE_KEYS.sessionExpiresAt) || "0");
  if (expiresAt && Date.now() >= expiresAt) {
    clearSession();
    return null;
  }
  return token;
}

function clearSession() {
  storageRemove(STORAGE_KEYS.sessionToken);
  storageRemove(STORAGE_KEYS.sessionExpiresAt);
}

function hasActiveSession() {
  return activeApiBase() ? Boolean(currentSessionToken()) : Boolean(currentToken());
}

function rememberServerSession(token, expiresAt, record) {
  storageSet(STORAGE_KEYS.sessionToken, token);
  const expiresMs = expiresAt ? Date.parse(expiresAt) : NaN;
  if (Number.isFinite(expiresMs)) storageSet(STORAGE_KEYS.sessionExpiresAt, String(expiresMs));
  else storageRemove(STORAGE_KEYS.sessionExpiresAt);
  if (record && record.acceptedAt) storageSet(STORAGE_KEYS.obtainedAt, record.acceptedAt);
  storageSet(
    STORAGE_KEYS.flow,
    record && record.source === "bot_invite" ? "bot_invite" : "login"
  );
  if (record) saveAuthorizationRecord(record);
}

function startServerOAuth(apiBase, flow, inviteGuild) {
  const mode = flow === "bot_invite" ? "bot_invite" : "login";
  // Guarda o servidor escolhido para o retorno do OAuth (handoff) usar o mesmo.
  storageSet(STORAGE_KEYS.authServer, apiBase);
  storageRemove(STORAGE_KEYS.guildId);
  storageRemove(STORAGE_KEYS.guildName);
  storageSet(STORAGE_KEYS.flow, mode);
  const params = new URLSearchParams({ flow: mode, return_to: redirectUri() });
  if (mode === "bot_invite") {
    const guildId =
      inviteGuild && /^\d{1,25}$/.test(String(inviteGuild.guildId || ""))
        ? String(inviteGuild.guildId)
        : "";
    if (guildId) {
      const guildName =
        typeof inviteGuild.guildName === "string" ? inviteGuild.guildName.slice(0, 100) : "";
      params.set("guild_id", guildId);
      if (guildName) params.set("guild_name", guildName);
      storageSet(STORAGE_KEYS.guildId, guildId);
      storageSet(STORAGE_KEYS.guildName, guildName);
    }
  }
  window.location.assign(`${apiBase}/oauth/login?${params.toString()}`);
}

async function startOAuth(flow, inviteGuild) {
  if (!oauthUsable()) {
    setGlobalError(
      "O OAuth do Discord só funciona com a página servida por http(s) — publique no GitHub Pages " +
        "ou rode um servidor local (ex.: python -m http.server 8000 --directory docs)."
    );
    return;
  }
  // Com vários servidores configurados, escolhe o de menor ping antes de entrar.
  const { base: apiBase } = await selectAuthServer();
  if (apiBase) {
    startServerOAuth(apiBase, flow, inviteGuild);
    return;
  }
  if (!(window.crypto && window.crypto.subtle && window.TextEncoder)) {
    setGlobalError(
      "Este navegador não disponibilizou Web Crypto (PKCE). Abra o site por HTTPS, em um " +
        "navegador moderno, para entrar com o Discord."
    );
    return;
  }

  const mode = flow === "bot_invite" ? "bot_invite" : "login";
  const state = randomState();
  const verifier = randomVerifier();
  let challenge;
  try {
    challenge = await pkceChallenge(verifier);
  } catch (_err) {
    setGlobalError("Não foi possível gerar o desafio PKCE neste navegador.");
    return;
  }

  storageSet(STORAGE_KEYS.state, state);
  storageSet(STORAGE_KEYS.verifier, verifier);
  storageSet(STORAGE_KEYS.flow, mode);
  storageRemove(STORAGE_KEYS.guildName);

  const params = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: "code",
    redirect_uri: redirectUri(),
    scope: mode === "bot_invite" ? BOT_INVITE_SCOPES : SCOPES,
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  if (mode === "bot_invite") {
    params.set("permissions", BOT_INVITE_PERMISSIONS);
    // Convite iniciado pelo perfil (com o utilizador já conectado): o servidor escolhido
    // no site vai pré-selecionado no Discord, sem o seletor de servidor.
    const guildId =
      inviteGuild && /^\d{1,25}$/.test(String(inviteGuild.guildId || ""))
        ? String(inviteGuild.guildId)
        : "";
    if (guildId) {
      const guildName =
        typeof inviteGuild.guildName === "string" ? inviteGuild.guildName.slice(0, 100) : "";
      params.set("guild_id", guildId);
      params.set("disable_guild_select", "true");
      // O convite não pede o escopo guilds; guarda o nome escolhido para o registro/admin.
      storageSet(STORAGE_KEYS.guildName, guildName);
    }
  }
  window.location.assign(`${OAUTH_AUTHORIZE_URL}?${params.toString()}`);
}

function rememberToken(accessToken, expiresIn, scope) {
  const lifetime = Number.parseInt(expiresIn || "0", 10);
  const lifetimeMs = (Number.isFinite(lifetime) && lifetime > 0 ? lifetime : 3600) * 1000;
  storageSet(STORAGE_KEYS.token, accessToken);
  storageSet(STORAGE_KEYS.expiresAt, String(Date.now() + lifetimeMs));
  storageSet(STORAGE_KEYS.scope, scope || "");
  storageSet(STORAGE_KEYS.obtainedAt, new Date().toISOString());
}

function cleanupCallbackUrl() {
  // Remove código/parâmetros do OAuth da URL e do histórico.
  try {
    window.history.replaceState(null, "", window.location.pathname);
  } catch (_err) {
    window.location.hash = "";
  }
}

function rememberInviteQuery(query, hash) {
  const guildId = query.get("guild_id") || (hash && hash.get("guild_id"));
  if (guildId) storageSet(STORAGE_KEYS.guildId, String(guildId));
  else storageRemove(STORAGE_KEYS.guildId);
  const permissions = query.get("permissions") || (hash && hash.get("permissions"));
  if (permissions) storageSet(STORAGE_KEYS.permissions, String(permissions));
  else storageRemove(STORAGE_KEYS.permissions);
}

async function handleOAuthCallback() {
  const query = new URLSearchParams(window.location.search);
  const rawHash = window.location.hash.startsWith("#")
    ? window.location.hash.slice(1)
    : window.location.hash;
  const hash =
    rawHash && /(^|&)(access_token|error|token_type|state|code)=/.test(rawHash)
      ? new URLSearchParams(rawHash)
      : null;

  // Retorno do servidor de login opcional: ?auth=ok&handoff=...
  const handoff = query.get("handoff");
  const authResult = query.get("auth");
  if (authResult || handoff) {
    const { base: apiBase } = await selectAuthServer();
    let message = null;
    if (authResult === "error") {
      message =
        "O servidor de login não concluiu a autorização. Volte ao site e tente entrar com o Discord novamente.";
    } else if (!apiBase) {
      message =
        "O servidor de login não está configurado neste site (docs/auth-config.js sem apiBase). " +
        "Use os botões do próprio site para entrar.";
    } else if (!handoff) {
      message =
        "O servidor de login não retornou o código de acesso. Tente entrar com o Discord novamente.";
    } else {
      try {
        const response = await fetch(`${apiBase}/api/handoff`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code: handoff }),
          cache: "no-store",
        });
        let data = null;
        try {
          data = await response.json();
        } catch (_err) {
          data = null;
        }
        if (!response.ok || !data || !data.token || !data.record) {
          const detail = data && data.error ? data.error : `HTTP ${response.status}`;
          throw new Error(detail);
        }
        rememberServerSession(data.token, data.expiresAt, data.record);
        // O Discord já verificou a identidade: libera o portão visual desta sessão.
        storageSet(STORAGE_KEYS.demo, "1");
      } catch (exchangeError) {
        const detail =
          exchangeError && exchangeError.message ? exchangeError.message : String(exchangeError);
        message = `Não foi possível concluir o login pelo servidor: ${detail}`;
        clearSession();
      }
    }
    storageRemove(STORAGE_KEYS.state);
    storageRemove(STORAGE_KEYS.verifier);
    cleanupCallbackUrl();
    return message;
  }

  const code = query.get("code");
  const error = query.get("error") || (hash && hash.get("error"));
  const hashToken = hash && hash.get("access_token");
  // "#admin" ou âncoras comuns não são retorno do OAuth.
  if (!code && !error && !hashToken) return null;

  const state = query.get("state") || (hash && hash.get("state"));
  const expectedState = storageGet(STORAGE_KEYS.state);
  const flow = storageGet(STORAGE_KEYS.flow) === "bot_invite" ? "bot_invite" : "login";
  let message = null;

  if (error) {
    const description =
      query.get("error_description") || (hash && hash.get("error_description")) || error;
    message = `A autorização do Discord falhou: ${description}`;
    clearToken();
  } else if (!state && code) {
    // Código vindo de link de autorização manual (portal/URL Generator), sem state/PKCE:
    // o bot pode até ter sido adicionado, mas sem o code_verifier o site não troca o código.
    const inviteNote = query.get("guild_id")
      ? " O bot foi adicionado ao servidor, mas esta autorização não foi registrada no site."
      : " Esta autorização não foi registrada no site.";
    message =
      "O Discord retornou um código sem state/PKCE — provavelmente você usou um link de autorização " +
      "gerado fora do site (portal)." +
      inviteNote +
      ' Para registrar a autorização, use os botões "Entrar com Discord" ou "Adicionar o Legere Bot ao meu servidor".';
    clearToken();
  } else if (!expectedState || state !== expectedState) {
    message =
      "A resposta do OAuth não corresponde a esta sessão (state inválido). " +
      "Tente entrar com o Discord novamente.";
    clearToken();
  } else if (code) {
    const verifier = storageGet(STORAGE_KEYS.verifier);
    if (!verifier) {
      message =
        "A verificação PKCE desta sessão expirou. Tente novamente pelo botão do Discord.";
      clearToken();
    } else {
      try {
        const body = new URLSearchParams({
          client_id: CLIENT_ID,
          grant_type: "authorization_code",
          code,
          redirect_uri: redirectUri(),
          code_verifier: verifier,
        });
        const response = await fetch(`${API_BASE}/oauth2/token`, {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: body.toString(),
          cache: "no-store",
        });
        let tokenData = null;
        try {
          tokenData = await response.json();
        } catch (_err) {
          tokenData = null;
        }
        if (!response.ok || !tokenData || !tokenData.access_token) {
          const detail =
            tokenData && (tokenData.error_description || tokenData.error)
              ? tokenData.error_description || tokenData.error
              : `HTTP ${response.status}`;
          throw new Error(detail);
        }
        rememberToken(tokenData.access_token, tokenData.expires_in, tokenData.scope);
        storageSet(STORAGE_KEYS.flow, flow);
        rememberInviteQuery(query, hash);
      } catch (exchangeError) {
        const detail =
          exchangeError && exchangeError.message ? exchangeError.message : String(exchangeError);
        message = `Não foi possível concluir a troca do código OAuth2: ${detail}`;
        clearToken();
      }
    }
  } else if (hashToken) {
    // Compatibilidade com retornos antigos do tipo implicit (#access_token=...).
    rememberToken(hashToken, hash.get("expires_in"), hash.get("scope"));
    storageSet(STORAGE_KEYS.flow, flow);
    rememberInviteQuery(query, hash);
  }

  storageRemove(STORAGE_KEYS.state);
  storageRemove(STORAGE_KEYS.verifier);
  cleanupCallbackUrl();
  return message;
}

function currentToken() {
  const token = storageGet(STORAGE_KEYS.token);
  if (!token) return null;
  const expiresAt = Number(storageGet(STORAGE_KEYS.expiresAt) || "0");
  if (expiresAt && Date.now() >= expiresAt) {
    clearToken();
    return null;
  }
  return token;
}

function clearToken() {
  storageRemove(STORAGE_KEYS.token);
  storageRemove(STORAGE_KEYS.expiresAt);
  storageRemove(STORAGE_KEYS.scope);
  storageRemove(STORAGE_KEYS.state);
  storageRemove(STORAGE_KEYS.verifier);
  storageRemove(STORAGE_KEYS.flow);
  storageRemove(STORAGE_KEYS.guildId);
  storageRemove(STORAGE_KEYS.guildName);
  storageRemove(STORAGE_KEYS.permissions);
  storageRemove(STORAGE_KEYS.obtainedAt);
}

/* -------------------------------------------------------------------- views */
function adminHashActive() {
  return window.location.hash === "#admin";
}

function showGate(message) {
  // A área administrativa (#admin) tem prioridade sobre o fluxo normal.
  if (adminHashActive()) return;
  showView("gate");
  $("gate-error").classList.toggle("hidden", !message);
  $("gate-error").textContent = message || "";
  $("gate-user").value = "";
  $("gate-pass").value = "";
  window.setTimeout(() => $("gate-user").focus(), 0);
}

function showOAuth(message) {
  if (adminHashActive()) return;
  showView("oauth");
  const apiBase = activeApiBase();
  $("redirect-uri").textContent = currentRedirectDisplay();
  if (apiBase) {
    const title = $("redirect-title");
    if (title) title.textContent = "URI de redirecionamento do servidor de login";
    const note = $("redirect-note");
    if (note) {
      note.textContent =
        "Essa URL precisa estar cadastrada em Discord Developer Portal → seu aplicativo → " +
        "OAuth2 → Redirects. Ela aponta para o servidor de login (auth-server/), que guarda o " +
        "state, o PKCE e o Client Secret — nada disso fica exposto no site.";
    }
  }
  $("copy-redirect").textContent = "Copiar URI";
  if (message) setGlobalError(message);
}

let pendingOAuthError = null;

function route() {
  if (adminHashActive()) return;
  if (storageGet(STORAGE_KEYS.demo) !== "1") {
    showGate();
    return;
  }
  if (hasActiveSession()) {
    showProfileView();
    return;
  }
  const message = pendingOAuthError;
  pendingOAuthError = null;
  showOAuth(message);
}

// Aba do painel do utilizador: "main" (bot e voz) ou "advanced" (Avançados).
function showProfileTab(name) {
  const tab = name === "advanced" ? "advanced" : "main";
  const buttons = [
    ["main", $("profile-tab-main")],
    ["advanced", $("profile-tab-advanced")],
  ];
  const panels = [
    ["main", $("profile-panel-main")],
    ["advanced", $("profile-panel-advanced")],
  ];
  for (const [key, button] of buttons) {
    if (!button) continue;
    button.classList.toggle("active", key === tab);
    button.setAttribute("aria-selected", key === tab ? "true" : "false");
  }
  for (const [key, panel] of panels) {
    if (!panel) continue;
    panel.classList.toggle("hidden", key !== tab);
  }
}

function showProfileView() {
  showView("profile");
  $("profile-error").classList.add("hidden");
  $("profile-error").textContent = "";
  $("profile-display").textContent = "Carregando...";
  $("profile-handle").textContent = "";
  $("profile-avatar").removeAttribute("src");
  renderVerifyKey("", "Carregando seu código de verificação...");
  showProfileTab("main");
  resetConfigUI();
  void loadProfile();
}

/* ------------------------------------------------------------------ profile */
function avatarUrl(user) {
  if (user.avatar) {
    const extension = String(user.avatar).startsWith("a_") ? "gif" : "png";
    return `https://cdn.discordapp.com/avatars/${user.id}/${user.avatar}.${extension}?size=160`;
  }
  let index = 0;
  try {
    index = Number((BigInt(String(user.id)) >> 22n) % 6n);
  } catch (_err) {
    index = 0;
  }
  return `https://cdn.discordapp.com/embed/avatars/${index}.png`;
}

function renderProfile(user) {
  // A tela pública mostra apenas o básico da conta (avatar, nome e @usuário).
  // Os dados completos do perfil ficam no registro local e aparecem só no painel admin.
  const displayName = user.global_name || user.username || "Usuário do Discord";
  const avatar = $("profile-avatar");
  avatar.src = avatarUrl(user);
  avatar.alt = `Avatar de ${displayName}`;
  $("profile-display").textContent = displayName;
  $("profile-handle").textContent = `@${user.username || "?"}`;
  $("profile-error").classList.add("hidden");
  $("profile-error").textContent = "";
}

/* ------------------------------------------- permissões aceitas (escopos) */
function normalizeScopes(authInfo, fallback) {
  const list = [];
  if (authInfo && Array.isArray(authInfo.scopes)) {
    for (const scope of authInfo.scopes) {
      if (typeof scope === "string" && scope) list.push(scope.toLowerCase());
    }
  }
  if (!list.length && fallback) {
    for (const scope of String(fallback).split(/[\s+]+/)) {
      if (scope) list.push(scope.toLowerCase());
    }
  }
  return Array.from(new Set(list));
}

/* ------------------------------------- configurador do bot (comandos /set) */
// Catálogo de vozes/limites (docs/voices-data.js, gerado por scripts/build_site_catalog.py).
// O fallback só é usado se o arquivo do catálogo não tiver sido carregado.
const FALLBACK_VOICES = Object.freeze({
  modes: [
    { value: "edge", label: "Edge Neural TTS (gratis, 300+ vozes)", description: "Vozes neurais da Microsoft. Suporta tom (pitch) e volume." },
    { value: "gtts", label: "Google Translate TTS (gratis)", description: "Vozes do Google Translate. Tom e volume nao se aplicam." },
    { value: "espeak", label: "eSpeak NG (local, gratis)", description: "Voz robotica local; a velocidade e em palavras por minuto." },
  ],
  defaults: { edge: "en-US-AriaNeural", gtts: "en", espeak: "en" },
  speakingRate: {
    edge: { min: 0.25, default: 1.0, max: 4.0, step: 0.05, kind: "x" },
    gtts: { min: 0.25, default: 1.0, max: 4.0, step: 0.05, kind: "x" },
    espeak: { min: 80.0, default: 150.0, max: 450.0, step: 5.0, kind: "words per minute" },
  },
  pitch: { min: -50, default: 0, max: 50, step: 1 },
  volume: { min: -90, default: 0, max: 100, step: 1 },
  edgeVoices: [
    { id: "en-US-AriaNeural", locale: "en-US", gender: "Female", language: "English (United States)", friendly_name: "Microsoft Aria Online (Natural) - English (United States)" },
    { id: "pt-BR-FranciscaNeural", locale: "pt-BR", gender: "Female", language: "Portuguese (Brazil)", friendly_name: "Microsoft Francisca Online (Natural) - Portuguese (Brazil)" },
  ],
  gttsLangs: [
    { code: "en", name: "English" },
    { code: "pt", name: "Portuguese" },
    { code: "es", name: "Spanish" },
  ],
  espeakVoices: ["en", "en-us", "en-gb", "pt", "pt-br", "es"],
  translationLangs: [
    { code: "en", name: "English" },
    { code: "pt", name: "Portuguese" },
    { code: "es", name: "Spanish" },
  ],
});

// Campos de cada preset por modo (os mesmos aceitos pelo auth-server e pelo bot).
const PRESET_FIELDS = {
  edge: ["voice", "speaking_rate", "pitch", "volume"],
  gtts: ["voice", "speaking_rate"],
  espeak: ["voice", "speaking_rate"],
};
const PRESET_FIELD_IDS = {
  voice: "config-voice",
  speaking_rate: "config-speaking-rate",
  pitch: "config-pitch",
  volume: "config-volume",
};
const VOICE_ID_RE = /^[A-Za-z0-9_-]{1,80}$/;

function isKnownMode(mode) {
  return typeof mode === "string" && Object.prototype.hasOwnProperty.call(PRESET_FIELDS, mode);
}

function emptyPresetStrings(mode) {
  const preset = {};
  for (const field of PRESET_FIELDS[mode] || []) preset[field] = "";
  return preset;
}

function emptyStringPresets() {
  const presets = {};
  for (const mode of Object.keys(PRESET_FIELDS)) presets[mode] = emptyPresetStrings(mode);
  return presets;
}

function emptyServerPreferences() {
  const presets = {};
  for (const mode of Object.keys(PRESET_FIELDS)) {
    presets[mode] = {};
    for (const field of PRESET_FIELDS[mode]) presets[mode][field] = null;
  }
  return { mode: null, presets };
}

function clonePresets(presets) {
  const copy = emptyStringPresets();
  for (const mode of Object.keys(PRESET_FIELDS)) {
    const source = presets && presets[mode] && typeof presets[mode] === "object" ? presets[mode] : {};
    for (const field of PRESET_FIELDS[mode]) {
      copy[mode][field] = typeof source[field] === "string" ? source[field] : "";
    }
  }
  return copy;
}

function voiceCatalog() {
  const raw = window.LEGERE_VOICES;
  if (!raw || typeof raw !== "object") return FALLBACK_VOICES;
  if (!Array.isArray(raw.modes) || !raw.modes.length) return FALLBACK_VOICES;
  if (!raw.defaults || typeof raw.defaults !== "object") return FALLBACK_VOICES;
  if (!raw.speakingRate || typeof raw.speakingRate !== "object") return FALLBACK_VOICES;
  return raw;
}

function modeList() {
  const list = voiceCatalog().modes.filter(
    (mode) => mode && typeof mode === "object" && isKnownMode(mode.value)
  );
  return list.length ? list : FALLBACK_VOICES.modes;
}

function defaultVoiceFor(mode) {
  const defaults = voiceCatalog().defaults || {};
  const value = defaults[mode] || FALLBACK_VOICES.defaults[mode] || "";
  return String(value);
}

function normalizeRangeSpec(raw, fallback) {
  const source = raw && typeof raw === "object" ? raw : {};
  const number = (value, backup) => {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : backup;
  };
  return {
    min: number(source.min, fallback.min),
    default: number(source.default, fallback.default),
    max: number(source.max, fallback.max),
    step: number(source.step, fallback.step),
    kind: typeof source.kind === "string" && source.kind ? source.kind : fallback.kind || "",
  };
}

function rateSpecFor(mode) {
  const specs = voiceCatalog().speakingRate || {};
  const fallback = FALLBACK_VOICES.speakingRate[mode] || FALLBACK_VOICES.speakingRate.edge;
  return normalizeRangeSpec(specs[mode], fallback);
}

function pitchSpec() {
  return normalizeRangeSpec(voiceCatalog().pitch, FALLBACK_VOICES.pitch);
}

function volumeSpec() {
  return normalizeRangeSpec(voiceCatalog().volume, FALLBACK_VOICES.volume);
}

function edgeVoiceList() {
  const raw = voiceCatalog().edgeVoices;
  const list = Array.isArray(raw) ? raw : FALLBACK_VOICES.edgeVoices;
  return list.filter((voice) => voice && typeof voice === "object" && typeof voice.id === "string" && voice.id);
}

function gttsLangList() {
  const raw = voiceCatalog().gttsLangs;
  const list = Array.isArray(raw) ? raw : FALLBACK_VOICES.gttsLangs;
  return list.filter((lang) => lang && typeof lang === "object" && typeof lang.code === "string" && lang.code);
}

function espeakVoiceList() {
  const raw = voiceCatalog().espeakVoices;
  const list = Array.isArray(raw) ? raw : FALLBACK_VOICES.espeakVoices;
  return list.filter((code) => typeof code === "string" && code);
}

function translationLangList() {
  const raw = voiceCatalog().translationLangs;
  const list = Array.isArray(raw) ? raw : FALLBACK_VOICES.translationLangs;
  return list.filter(
    (lang) => lang && typeof lang === "object" && TRANSLATION_LANG_RE.test(String(lang.code || ""))
  );
}

function voiceKnownForMode(mode, voice) {
  if (!voice) return false;
  if (mode === "edge") return edgeVoiceList().some((item) => item.id === voice);
  if (mode === "gtts") return gttsLangList().some((lang) => lang.code === voice);
  if (mode === "espeak") return espeakVoiceList().includes(voice);
  return false;
}

const configState = {
  userId: "",
  selectedGuild: "",
  inviteGuildId: "",
  manageableGuilds: [],
  // Presets em texto por modo (rascunho do formulário); o modo em edição é editingMode.
  presets: emptyStringPresets(),
  modeSelected: "",
  editingMode: "edge",
  voiceFilter: "",
  // Preferências normalizadas vindas do auth-server (null = não definido no servidor).
  serverPreferences: emptyServerPreferences(),
  serverRevision: 0,
  serverUpdatedAt: null,
  applying: false,
};

function quoteArg(value) {
  const text = String(value);
  return /\s/.test(text) ? `"${text.replace(/"/g, '\\"')}"` : text;
}

function readBotConfigStore() {
  try {
    const raw = window.localStorage.getItem(BOT_CONFIG_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch (_err) {
    return {};
  }
}

function writeBotConfigStore(store) {
  try {
    window.localStorage.setItem(BOT_CONFIG_KEY, JSON.stringify(store));
    return true;
  } catch (_err) {
    /* localStorage indisponível: as preferências não são salvas */
    return false;
  }
}

function botConfigKey(userId, guildId) {
  return `${userId}|${guildId || "global"}`;
}

function canManageGuild(guild) {
  if (!guild || typeof guild !== "object") return false;
  if (guild.owner === true) return true;
  try {
    const bits = BigInt(String(guild.permissions || "0"));
    return Boolean(bits & 0x8n) || Boolean(bits & 0x20n); // ADMINISTRATOR | MANAGE_GUILD
  } catch (_err) {
    return false;
  }
}

function readGuildCacheStore() {
  try {
    const raw = window.localStorage.getItem(GUILD_CACHE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch (_err) {
    return {};
  }
}

function saveManageableGuilds(userId, guilds) {
  try {
    const store = readGuildCacheStore();
    store[String(userId)] = {
      guilds: (Array.isArray(guilds) ? guilds : []).map((guild) => ({
        id: String(guild.id),
        name: typeof guild.name === "string" ? guild.name : "",
      })),
      savedAt: new Date().toISOString(),
    };
    // Mantém só os 20 utilizadores mais recentes para o armazenamento não crescer sem limite.
    const entries = Object.entries(store)
      .sort((a, b) =>
        String((b[1] && b[1].savedAt) || "").localeCompare(String((a[1] && a[1].savedAt) || ""))
      )
      .slice(0, 20);
    window.localStorage.setItem(GUILD_CACHE_KEY, JSON.stringify(Object.fromEntries(entries)));
  } catch (_err) {
    /* localStorage indisponível: a lista fica só na memória desta página */
  }
}

function loadManageableGuilds(userId) {
  const store = readGuildCacheStore();
  const entry = store[String(userId)];
  if (!entry || !Array.isArray(entry.guilds)) return [];
  return entry.guilds
    .filter((guild) => guild && guild.id)
    .map((guild) => ({
      id: String(guild.id),
      name: typeof guild.name === "string" ? guild.name : "",
    }));
}

function selectOptionValues(select) {
  if (!select) return [];
  return Array.from(select.children || []).map((option) =>
    String(option && option.value !== undefined ? option.value : "")
  );
}

function optionExists(select, value) {
  const options = selectOptionValues(select);
  // Em selects estáticos (sem opções filhas no DOM mínimo de teste) aceita o valor pedido.
  return options.length === 0 || options.includes(String(value));
}

function appendOption(select, value, label) {
  if (!select) return null;
  const option = document.createElement("option");
  option.value = String(value);
  option.textContent = label;
  select.append(option);
  return option;
}

function setSelectValue(select, value) {
  if (!select) return "";
  const next = typeof value === "string" ? value : "";
  select.value = optionExists(select, next) ? next : "";
  return String(select.value || "");
}

function syncPresetFromText() {
  const mode = resolveEditingMode();
  configState.editingMode = mode;
  if (!configState.presets[mode]) configState.presets[mode] = emptyPresetStrings(mode);
  const preset = configState.presets[mode];
  for (const field of PRESET_FIELDS[mode]) {
    const element = $(PRESET_FIELD_IDS[field]);
    if (!element) continue;
    const max = field === "voice" ? 80 : 20;
    preset[field] = String(element.value || "").trim().slice(0, max);
  }
  return preset;
}

function parseFiniteNumber(text) {
  const raw = String(text === null || text === undefined ? "" : text).trim();
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

function parseStrictInt(text) {
  const raw = String(text === null || text === undefined ? "" : text).trim();
  if (!/^[+-]?\d+$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) ? value : null;
}

function normalizeStringPresets(rawPresets, legacySource, legacyMode) {
  const presets = emptyStringPresets();
  const source =
    rawPresets && typeof rawPresets === "object" && !Array.isArray(rawPresets) ? rawPresets : null;
  if (source) {
    for (const mode of Object.keys(PRESET_FIELDS)) {
      const raw = source[mode];
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
      for (const field of PRESET_FIELDS[mode]) {
        const value = raw[field];
        presets[mode][field] =
          typeof value === "string" ? value.trim().slice(0, field === "voice" ? 80 : 20) : "";
      }
    }
    return presets;
  }
  // Formato antigo (sem config-presets): os campos planos valem para o modo em edição.
  const legacy = legacySource && typeof legacySource === "object" ? legacySource : {};
  const target = isKnownMode(legacyMode) ? legacyMode : "edge";
  for (const field of PRESET_FIELDS[target]) {
    const value = legacy[PRESET_FIELD_IDS[field]];
    presets[target][field] =
      typeof value === "string" ? value.trim().slice(0, field === "voice" ? 80 : 20) : "";
  }
  return presets;
}

function resolveEditingMode() {
  if (configState.modeSelected && isKnownMode(configState.modeSelected)) return configState.modeSelected;
  const serverMode = configState.serverPreferences ? configState.serverPreferences.mode : null;
  if (serverMode && isKnownMode(serverMode)) return serverMode;
  return "edge";
}

function serverPresetManaged(mode) {
  const server = configState.serverPreferences;
  const preset = server && server.presets && server.presets[mode] ? server.presets[mode] : null;
  if (!preset) return false;
  return Object.keys(preset).some((field) => preset[field] !== null && preset[field] !== undefined);
}

function applyServerOverlayToPresets(presets) {
  const server = configState.serverPreferences;
  for (const mode of Object.keys(PRESET_FIELDS)) {
    if (!serverPresetManaged(mode)) continue;
    if (!presets[mode]) presets[mode] = emptyPresetStrings(mode);
    const source = server.presets[mode];
    for (const field of PRESET_FIELDS[mode]) {
      const value = source[field];
      presets[mode][field] = value === null || value === undefined ? "" : String(value);
    }
  }
  return presets;
}

function normalizeServerPreferences(raw) {
  const result = emptyServerPreferences();
  if (!raw || typeof raw !== "object") return result;
  if (isKnownMode(raw.mode)) result.mode = raw.mode;
  const presets = raw.presets && typeof raw.presets === "object" ? raw.presets : {};
  for (const mode of Object.keys(PRESET_FIELDS)) {
    const source = presets[mode] && typeof presets[mode] === "object" ? presets[mode] : {};
    for (const field of PRESET_FIELDS[mode]) {
      const value = source[field];
      if (value === null || value === undefined) continue;
      if (field === "voice") {
        if (typeof value === "string" && VOICE_ID_RE.test(value)) result.presets[mode].voice = value;
      } else if (field === "speaking_rate") {
        const spec = rateSpecFor(mode);
        if (typeof value === "number" && Number.isFinite(value) && value >= spec.min && value <= spec.max) {
          result.presets[mode].speaking_rate = value;
        }
      } else if (field === "pitch") {
        const spec = pitchSpec();
        if (Number.isInteger(value) && value >= spec.min && value <= spec.max) {
          result.presets[mode].pitch = value;
        }
      } else if (field === "volume") {
        const spec = volumeSpec();
        if (Number.isInteger(value) && value >= spec.min && value <= spec.max) {
          result.presets[mode].volume = value;
        }
      }
    }
  }
  return result;
}

function resetServerPreferences() {
  configState.serverPreferences = emptyServerPreferences();
  configState.serverRevision = 0;
  configState.serverUpdatedAt = null;
}

function applyPrefsResponse(data) {
  configState.serverPreferences = normalizeServerPreferences(data && data.preferences);
  configState.serverRevision = data && Number.isFinite(data.revision) ? data.revision : 0;
  configState.serverUpdatedAt = data && typeof data.updatedAt === "string" ? data.updatedAt : null;
}

async function fetchServerPreferences(apiBase) {
  const token = currentSessionToken();
  if (!apiBase || !token) {
    resetServerPreferences();
    return false;
  }
  try {
    const response = await fetch(`${apiBase}/api/me/preferences`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    if (!response.ok || !data || data.ok !== true) {
      resetServerPreferences();
      return false;
    }
    applyPrefsResponse(data);
    return true;
  } catch (_err) {
    // Rota ausente/servidor antigo/offline: o configurador continua funcionando sem as preferências do servidor.
    resetServerPreferences();
    return false;
  }
}

function configureRange(rangeId, spec) {
  const range = $(rangeId);
  if (!range) return;
  range.min = String(spec.min);
  range.max = String(spec.max);
  range.step = String(spec.step);
}

function updateRangeControl(textId, rangeId, spec, integerOnly) {
  const range = $(rangeId);
  if (!range) return;
  const text = $(textId);
  const raw = text ? String(text.value || "").trim() : "";
  let value = spec.default;
  if (raw) {
    const parsed = integerOnly ? parseStrictInt(raw) : parseFiniteNumber(raw);
    if (parsed !== null && parsed >= spec.min && parsed <= spec.max) value = parsed;
  }
  range.value = String(value);
}

function rateHintFor(spec) {
  if (spec.kind === "x") {
    return `Aceita de ${spec.min} a ${spec.max} (1 = normal). Vazio usa o padrão do servidor (${spec.default}).`;
  }
  const unit = spec.kind === "words per minute" ? "palavras por minuto" : spec.kind;
  return `Aceita de ${spec.min} a ${spec.max} ${unit}. Vazio usa o padrão do servidor (${spec.default}).`;
}

function voiceHintFor(mode) {
  if (mode === "edge") {
    return `Vozes neurais Edge (${edgeVoiceList().length} disponíveis). Use o filtro de idioma para encontrar a sua; vazio usa o padrão do servidor.`;
  }
  if (mode === "gtts") {
    return "No gtts a voz é o código do idioma (ex.: pt, en). Vazio usa o padrão do servidor.";
  }
  return "No espeak a voz é o código do idioma instalado no servidor (ex.: en, pt). Em hospedagens sem eSpeak (ex.: Wispbyte) o bot usa edge.";
}

function voiceLanguagesFor(mode) {
  if (mode === "edge") {
    const seen = new Map();
    for (const voice of edgeVoiceList()) {
      const locale = String(voice.locale || "").trim();
      if (!locale || seen.has(locale)) continue;
      const language = String(voice.language || locale).trim();
      seen.set(locale, `${language} (${locale})`);
    }
    return Array.from(seen, ([value, label]) => ({ value, label }));
  }
  if (mode === "gtts") {
    return gttsLangList().map((lang) => ({
      value: lang.code,
      label: `${lang.name || lang.code} (${lang.code})`,
    }));
  }
  return espeakVoiceList().map((code) => ({ value: code, label: code }));
}

function voiceOptionsFor(mode, filter) {
  const activeFilter = String(filter || "");
  if (mode === "edge") {
    return edgeVoiceList()
      .filter((voice) => !activeFilter || String(voice.locale || "") === activeFilter)
      .map((voice) => ({
        value: voice.id,
        label: `${voice.id} — ${voice.gender ? `${voice.gender}, ` : ""}${voice.language || voice.locale || ""}`.trim(),
      }));
  }
  if (mode === "gtts") {
    return gttsLangList()
      .filter((lang) => !activeFilter || lang.code === activeFilter)
      .map((lang) => ({ value: lang.code, label: `${lang.name || lang.code} (${lang.code})` }));
  }
  return espeakVoiceList()
    .filter((code) => !activeFilter || code === activeFilter)
    .map((code) => ({ value: code, label: code }));
}

function voiceOutOfListLabel(mode, voice) {
  if (mode === "edge") {
    const known = edgeVoiceList().find((item) => item.id === voice);
    if (known) {
      return `${known.id} — ${known.gender ? `${known.gender}, ` : ""}${known.language || known.locale || ""}`.trim();
    }
  } else if (mode === "gtts") {
    const known = gttsLangList().find((lang) => lang.code === voice);
    if (known) return `${known.name || known.code} (${known.code})`;
  } else if (mode === "espeak") {
    if (espeakVoiceList().includes(voice)) return voice;
  }
  return `${voice} (fora da lista)`;
}

function applyLanguageChoice(filter) {
  const mode = resolveEditingMode();
  const value = String(filter || "");
  if (!value) return;
  if (!configState.presets[mode]) configState.presets[mode] = emptyPresetStrings(mode);
  const preset = configState.presets[mode];
  if (mode === "edge") {
    const candidates = edgeVoiceList().filter((voice) => String(voice.locale || "") === value);
    if (!candidates.length) return;
    const preferred = defaultVoiceFor("edge");
    const chosen = candidates.find((voice) => voice.id === preferred) || candidates[0];
    preset.voice = chosen.id;
    return;
  }
  if (mode === "gtts") {
    if (gttsLangList().some((lang) => lang.code === value)) preset.voice = value;
    return;
  }
  if (espeakVoiceList().includes(value)) preset.voice = value;
}

function renderPersonalConfig() {
  const mode = resolveEditingMode();
  configState.editingMode = mode;
  if (!configState.presets[mode]) configState.presets[mode] = emptyPresetStrings(mode);
  const preset = configState.presets[mode];

  const modeSelect = $("config-mode");
  if (modeSelect) setSelectValue(modeSelect, configState.modeSelected);

  const modeInfo = modeList().find((item) => item.value === mode);
  const modeHint = $("config-mode-hint");
  if (modeHint) {
    const parts = [];
    if (!configState.modeSelected && configState.serverPreferences.mode) {
      parts.push(`Modo pessoal definido pelo servidor: ${configState.serverPreferences.mode}.`);
    }
    if (modeInfo && typeof modeInfo.description === "string" && modeInfo.description) {
      parts.push(modeInfo.description);
    }
    parts.push("Cada modo guarda o seu próprio preset de voz, velocidade, tom e volume.");
    modeHint.textContent = parts.join(" ");
  }

  const languageSelect = $("config-voice-language");
  if (languageSelect) {
    languageSelect.replaceChildren();
    appendOption(languageSelect, "", "Todos os idiomas");
    for (const language of voiceLanguagesFor(mode)) {
      appendOption(languageSelect, language.value, language.label);
    }
    if (!optionExists(languageSelect, configState.voiceFilter)) configState.voiceFilter = "";
    languageSelect.value = configState.voiceFilter;
  }

  const voiceSelect = $("config-voice");
  if (voiceSelect) {
    voiceSelect.replaceChildren();
    appendOption(voiceSelect, "", `Usar padrão do servidor (${defaultVoiceFor(mode) || "—"})`);
    const options = voiceOptionsFor(mode, configState.voiceFilter);
    for (const option of options) appendOption(voiceSelect, option.value, option.label);
    const current = String(preset.voice || "").trim();
    if (current && !options.some((option) => option.value === current)) {
      appendOption(voiceSelect, current, voiceOutOfListLabel(mode, current));
    }
    voiceSelect.value = current;
  }
  const voiceHint = $("config-voice-hint");
  if (voiceHint) voiceHint.textContent = voiceHintFor(mode);

  const rateSpec = rateSpecFor(mode);
  const rateInput = $("config-speaking-rate");
  if (rateInput) {
    rateInput.value = String(preset.speaking_rate || "");
    rateInput.placeholder = `ex.: ${rateSpec.default} (${rateSpec.min} a ${rateSpec.max})`;
  }
  configureRange("config-speaking-rate-range", rateSpec);
  updateRangeControl("config-speaking-rate", "config-speaking-rate-range", rateSpec, false);
  const rateHint = $("config-speaking-rate-hint");
  if (rateHint) rateHint.textContent = rateHintFor(rateSpec);

  const isEdge = mode === "edge";
  const controls = [
    { field: "pitch", textId: "config-pitch", rangeId: "config-pitch-range", wrapId: "config-pitch-wrap", spec: pitchSpec() },
    { field: "volume", textId: "config-volume", rangeId: "config-volume-range", wrapId: "config-volume-wrap", spec: volumeSpec() },
  ];
  for (const item of controls) {
    const wrap = $(item.wrapId);
    if (wrap) wrap.classList.toggle("hidden", !isEdge);
    const text = $(item.textId);
    const range = $(item.rangeId);
    if (text) {
      text.disabled = !isEdge;
      text.value = isEdge ? String(preset[item.field] || "") : "";
    }
    if (range) range.disabled = !isEdge;
    configureRange(item.rangeId, item.spec);
    updateRangeControl(item.textId, item.rangeId, item.spec, true);
  }
}

function applyConfigValues(values) {
  const source = values && typeof values === "object" ? values : {};
  for (const id of CONFIG_TEXT_FIELDS) {
    const input = $(id);
    if (input) input.value = typeof source[id] === "string" ? source[id].slice(0, 200) : "";
  }
  for (const id of CONFIG_SELECT_FIELDS) {
    if (id === "config-translation-lang") continue;
    const select = $(id);
    if (!select) continue;
    const value = typeof source[id] === "string" ? source[id] : "";
    setSelectValue(select, CONFIG_SELECT_VALUES.has(value) ? value : "");
  }
  const translationSelect = $("config-translation-lang");
  if (translationSelect) {
    let lang = typeof source["config-translation-lang"] === "string" ? source["config-translation-lang"].trim() : "";
    if (!TRANSLATION_LANG_RE.test(lang)) lang = "";
    if (lang && !optionExists(translationSelect, lang)) {
      appendOption(translationSelect, lang, `${lang} (fora da lista)`);
    }
    setSelectValue(translationSelect, lang);
  }

  // Modo pessoal: o modo definido no servidor (quando houver) tem prioridade sobre o salvo localmente.
  const rawMode = typeof source["config-mode"] === "string" ? source["config-mode"] : "";
  let modeSelected = isKnownMode(rawMode) ? rawMode : "";
  const serverMode = configState.serverPreferences ? configState.serverPreferences.mode : null;
  if (serverMode && isKnownMode(serverMode)) modeSelected = serverMode;
  configState.modeSelected = modeSelected;
  configState.voiceFilter = "";
  configState.editingMode = resolveEditingMode();

  const presets = normalizeStringPresets(source["config-presets"], source, configState.editingMode);
  configState.presets = applyServerOverlayToPresets(presets);
  configState.editingMode = resolveEditingMode();
  renderPersonalConfig();
}

function collectConfigValues() {
  syncPresetFromText();
  const values = {};
  for (const id of CONFIG_TEXT_FIELDS) {
    const input = $(id);
    values[id] = input ? String(input.value || "").trim().slice(0, 200) : "";
  }
  for (const id of CONFIG_SELECT_FIELDS) {
    const select = $(id);
    let value = select ? String(select.value || "") : "";
    if (id === "config-translation-lang") {
      if (!TRANSLATION_LANG_RE.test(value)) value = "";
    } else if (!CONFIG_SELECT_VALUES.has(value)) {
      value = "";
    }
    values[id] = value;
  }
  const mode = configState.editingMode;
  const preset = configState.presets[mode] || emptyPresetStrings(mode);
  values["config-mode"] = configState.modeSelected || "";
  values["config-voice"] = preset.voice || "";
  values["config-speaking-rate"] = preset.speaking_rate || "";
  values["config-pitch"] = preset.pitch || "";
  values["config-volume"] = preset.volume || "";
  values["config-presets"] = clonePresets(configState.presets);
  return values;
}

function loadSavedConfigForCurrent() {
  if (!configState.userId) return;
  const store = readBotConfigStore();
  const key = botConfigKey(configState.userId, configState.selectedGuild);
  const saved = store[key];
  applyConfigValues(saved && typeof saved === "object" ? saved : {});
}

function validatePresetField(mode, field, raw) {
  const text = String(raw === null || raw === undefined ? "" : raw).trim();
  if (field === "voice") {
    if (!text) return { ok: true, value: null };
    if (!VOICE_ID_RE.test(text)) {
      return { ok: false, error: "Voz inválida: use apenas letras, números, _ ou - (até 80 caracteres)." };
    }
    if (!voiceKnownForMode(mode, text)) {
      return { ok: false, error: `Voz desconhecida para o modo ${mode}: ${text}. Escolha uma voz da lista.` };
    }
    return { ok: true, value: text };
  }
  if (field === "speaking_rate") {
    const spec = rateSpecFor(mode);
    if (!text) return { ok: true, value: null };
    const value = parseFiniteNumber(text);
    if (value === null) return { ok: false, error: "Velocidade inválida: use um número (ex.: 1.25)." };
    if (value < spec.min || value > spec.max) {
      return { ok: false, error: `Velocidade fora da faixa (${spec.min} a ${spec.max}).` };
    }
    return { ok: true, value };
  }
  if (field === "pitch" && mode === "edge") {
    const spec = pitchSpec();
    if (!text) return { ok: true, value: null };
    const value = parseStrictInt(text);
    if (value === null) return { ok: false, error: "Tom inválido: use um número inteiro (ex.: 5)." };
    if (value < spec.min || value > spec.max) {
      return { ok: false, error: `Tom fora da faixa (${spec.min} a ${spec.max}).` };
    }
    return { ok: true, value };
  }
  if (field === "volume" && mode === "edge") {
    const spec = volumeSpec();
    if (!text) return { ok: true, value: null };
    const value = parseStrictInt(text);
    if (value === null) return { ok: false, error: "Volume inválido: use um número inteiro (ex.: 20)." };
    if (value < spec.min || value > spec.max) {
      return { ok: false, error: `Volume fora da faixa (${spec.min} a ${spec.max}).` };
    }
    return { ok: true, value };
  }
  return { ok: false, error: `Campo desconhecido: ${field}.` };
}

function buildPreferencesPayload() {
  syncPresetFromText();
  const payload = {};
  const mode = configState.editingMode;
  if (configState.modeSelected && isKnownMode(configState.modeSelected)) {
    payload.mode = configState.modeSelected;
  }
  const managed = serverPresetManaged(mode);
  const preset = configState.presets[mode] || emptyPresetStrings(mode);
  const fields = PRESET_FIELDS[mode];
  const hasAny = fields.some((field) => String(preset[field] || "").trim() !== "");
  if (hasAny || managed) {
    const out = {};
    for (const field of fields) {
      const raw = String(preset[field] || "").trim();
      if (!raw) {
        if (managed) out[field] = null;
        continue;
      }
      const result = validatePresetField(mode, field, raw);
      if (!result.ok) return { ok: false, error: result.error };
      out[field] = result.value;
    }
    payload.presets = { [mode]: out };
  }
  if (payload.mode === undefined && !payload.presets) return { ok: false, empty: true };
  return { ok: true, payload };
}

function updateConfigApplyState() {
  const button = $("config-apply");
  const note = $("config-apply-note");
  const apiBase = activeApiBase();
  const token = apiBase ? currentSessionToken() : null;
  const applying = Boolean(configState.applying);
  const canApply = Boolean(apiBase && token && !applying);
  if (button) {
    button.disabled = !canApply;
    button.textContent = applying ? "Aplicando..." : "Aplicar pelo site";
  }
  if (!note) return;
  if (!apiBase) {
    note.textContent =
      "Modo estático: o site não envia preferências ao bot. Use os comandos /set gerados na aba " +
      "Avançados ou conecte o servidor de login (docs/auth-config.js com apiBase) para aplicar pelo site.";
  } else if (!token) {
    note.textContent = "Entre com o Discord para aplicar as preferências diretamente pelo site.";
  } else if (applying) {
    note.textContent = "Enviando preferências ao servidor de login...";
  } else if (configState.serverRevision > 0) {
    note.textContent =
      `Servidor de login conectado (revisão ${configState.serverRevision}). ` +
      "O bot busca mudanças em até ~20 segundos.";
  } else {
    note.textContent = "Servidor de login conectado. O bot busca mudanças em até ~20 segundos.";
  }
}

async function applyPreferencesFromSite() {
  if (configState.applying) return;
  const apiBase = activeApiBase();
  const token = currentSessionToken();
  if (!apiBase || !token) {
    setConfigStatus("Entre com o Discord pelo site para aplicar as preferências diretamente.", true);
    updateConfigApplyState();
    return;
  }
  const built = buildPreferencesPayload();
  if (!built.ok) {
    if (built.empty) setConfigStatus("Nenhuma alteração para aplicar.");
    else setConfigStatus(built.error, true);
    return;
  }
  configState.applying = true;
  updateConfigApplyState();
  try {
    const response = await fetch(`${apiBase}/api/me/preferences`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(built.payload),
      cache: "no-store",
    });
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    if (response.status === 401) {
      clearSession();
      showOAuth("Sua sessão expirou. Entre novamente com o Discord.");
      return;
    }
    if (!response.ok || !data || data.ok !== true) {
      const detail = data && data.error ? data.error : `HTTP ${response.status}`;
      setConfigStatus(`Não foi possível aplicar pelo site: ${detail}`, true);
      return;
    }
    const revision = Number.isFinite(data.revision) ? data.revision : configState.serverRevision;
    configState.serverPreferences = normalizeServerPreferences(data.preferences);
    configState.serverRevision = revision;
    configState.serverUpdatedAt = typeof data.updatedAt === "string" ? data.updatedAt : null;
    if (data.unchanged) {
      setConfigStatus(`Preferências já estavam iguais no servidor (revisão ${revision}).`);
    } else {
      setConfigStatus(
        `Preferências aplicadas pelo site (revisão ${revision}). O bot aplica em até ~20 segundos.`
      );
    }
  } catch (error) {
    setConfigStatus(
      `Não foi possível aplicar pelo site: ${error && error.message ? error.message : error}.`,
      true
    );
  } finally {
    configState.applying = false;
    updateConfigApplyState();
  }
}

function generateConfigCommands() {
  const values = collectConfigValues();
  const commands = [];
  for (const [id, build] of CONFIG_COMMAND_PLAN) {
    if ((id === "config-pitch" || id === "config-volume") && configState.editingMode !== "edge") continue;
    const value = values[id];
    if (value) commands.push(build(value));
  }
  return commands;
}

function renderConfigCommands() {
  const commands = generateConfigCommands();
  const list = $("config-commands");
  list.replaceChildren();
  for (const command of commands) {
    const item = document.createElement("li");
    const code = document.createElement("code");
    code.textContent = command;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn small ghost";
    button.textContent = "Copiar";
    button.addEventListener("click", () => {
      copyToClipboard(command, button, "Copiar");
    });
    item.append(code, button);
    list.append(item);
  }
  $("config-empty").classList.toggle("hidden", commands.length > 0);
  $("config-copy").disabled = commands.length === 0;
}

function renderBotCommands() {
  const list = $("bot-commands-list");
  if (!list) return;
  list.replaceChildren();
  for (const [command, description] of BOT_COMMANDS) {
    const item = document.createElement("li");
    item.className = "bot-command";
    const code = document.createElement("code");
    code.textContent = command;
    const text = document.createElement("span");
    text.className = "bot-command-desc muted small";
    text.textContent = description;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn small ghost";
    button.textContent = "Copiar";
    button.addEventListener("click", () => {
      copyToClipboard(command, button, "Copiar");
    });
    item.append(code, text, button);
    list.append(item);
  }
}

function setConfigStatus(message, isError) {
  const status = $("config-status");
  if (!status) return;
  status.textContent = message || "";
  status.classList.toggle("error", Boolean(isError));
}

async function copyToClipboard(text, button, label) {
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copiado!";
  } catch (_err) {
    button.textContent = "Copie manualmente";
  }
  window.setTimeout(() => {
    button.textContent = label;
  }, 1600);
}

function initCatalogControls() {
  const modes = modeList();
  const translationSelect = $("config-translation-lang");
  if (translationSelect) {
    translationSelect.replaceChildren();
    appendOption(translationSelect, "", "Manter como está");
    for (const lang of translationLangList()) {
      appendOption(translationSelect, lang.code, `${lang.name || lang.code} (${lang.code})`);
    }
  }
  const modeSelect = $("config-mode");
  if (modeSelect) {
    modeSelect.replaceChildren();
    appendOption(modeSelect, "", "Manter como está (padrão do servidor)");
    for (const mode of modes) {
      appendOption(modeSelect, mode.value, `${mode.value} — ${mode.label || mode.value}`);
    }
  }
  const serverModeSelect = $("config-server-mode");
  if (serverModeSelect) {
    serverModeSelect.replaceChildren();
    appendOption(serverModeSelect, "", "Manter como está");
    for (const mode of modes) {
      appendOption(serverModeSelect, mode.value, `${mode.value} — ${mode.label || mode.value}`);
    }
  }
  applyConfigValues({});
  updateConfigApplyState();
}

function resetConfigUI() {
  configState.userId = "";
  configState.selectedGuild = "";
  configState.inviteGuildId = "";
  configState.manageableGuilds = [];
  resetServerPreferences();
  configState.modeSelected = "";
  configState.editingMode = "edge";
  configState.voiceFilter = "";
  configState.presets = emptyStringPresets();
  configState.applying = false;
  const select = $("config-guild");
  if (select) select.replaceChildren();
  const note = $("config-guild-note");
  if (note) note.textContent = "";
  const inviteSelect = $("invite-guild");
  if (inviteSelect) inviteSelect.replaceChildren();
  const inviteNote = $("invite-guild-note");
  if (inviteNote) inviteNote.textContent = "";
  applyConfigValues({});
  const list = $("config-commands");
  if (list) list.replaceChildren();
  $("config-empty").classList.remove("hidden");
  $("config-copy").disabled = true;
  setConfigStatus("");
  updateConfigApplyState();
}

function renderBotConfig(record, manageableGuilds, options) {
  if (!record || !record.userId) {
    resetConfigUI();
    return;
  }
  const fromCache = Boolean(options && options.fromCache);
  if (configState.userId !== String(record.userId)) {
    configState.userId = String(record.userId);
    configState.selectedGuild = "";
    configState.inviteGuildId = "";
  }
  configState.manageableGuilds = Array.isArray(manageableGuilds) ? manageableGuilds : [];
  const cacheNote = fromCache ? " (lista do seu último login com o Discord)" : "";

  // Seletor de servidor para salvar as preferências dos comandos /set.
  const select = $("config-guild");
  select.replaceChildren();
  const defaultOption = document.createElement("option");
  defaultOption.value = "";
  defaultOption.textContent = configState.manageableGuilds.length
    ? "— Escolha um servidor —"
    : "Sem servidor (preferências gerais)";
  select.append(defaultOption);
  for (const guild of configState.manageableGuilds) {
    const option = document.createElement("option");
    option.value = guild.id;
    option.textContent = guild.name || `Servidor ${guild.id}`;
    select.append(option);
  }
  if (!configState.manageableGuilds.some((guild) => guild.id === configState.selectedGuild)) {
    configState.selectedGuild = "";
  }
  select.value = configState.selectedGuild;
  const note = $("config-guild-note");
  if (configState.manageableGuilds.length) {
    note.textContent =
      `${configState.manageableGuilds.length} servidor(es) em que você pode aplicar configurações ` +
      "(com Gerenciar Servidor ou Administrador). As preferências salvas ficam neste navegador" +
      `${cacheNote}.`;
  } else {
    note.textContent =
      "Nenhum servidor disponível neste acesso (o escopo guilds não foi concedido ou você não " +
      'administra nenhum servidor). Você ainda pode gerar comandos para usar no Discord; para listar ' +
      'seus servidores, use "Entrar com Discord".';
  }

  // Seletor de servidor para adicionar o bot (o convite pré-seleciona o servidor no Discord).
  const inviteSelect = $("invite-guild");
  inviteSelect.replaceChildren();
  const inviteDefault = document.createElement("option");
  inviteDefault.value = "";
  inviteDefault.textContent = configState.manageableGuilds.length
    ? "— Escolher o servidor no Discord —"
    : "Escolher o servidor no Discord";
  inviteSelect.append(inviteDefault);
  for (const guild of configState.manageableGuilds) {
    const option = document.createElement("option");
    option.value = guild.id;
    option.textContent = guild.name || `Servidor ${guild.id}`;
    inviteSelect.append(option);
  }
  if (!configState.manageableGuilds.some((guild) => guild.id === configState.inviteGuildId)) {
    configState.inviteGuildId = "";
  }
  inviteSelect.value = configState.inviteGuildId;
  const inviteNote = $("invite-guild-note");
  if (configState.manageableGuilds.length) {
    inviteNote.textContent =
      `${configState.manageableGuilds.length} servidor(es) em que você pode adicionar o bot ` +
      `(com Gerenciar Servidor ou Administrador)${cacheNote}. Escolha um e clique no botão, ou ` +
      "deixe a opção do Discord para escolher o servidor lá.";
  } else if (record.scopes && record.scopes.includes("guilds")) {
    inviteNote.textContent =
      "Você não administra nenhum servidor com Gerenciar Servidor/Administrador neste acesso. " +
      "Ao clicar no botão, o Discord permite escolher um servidor em que você tenha essa permissão.";
  } else {
    inviteNote.textContent =
      "Nenhum servidor listado neste acesso (o escopo guilds não foi concedido ou você não administra " +
      "nenhum servidor). Ao clicar no botão, o Discord pede para escolher o servidor; para listar aqui, " +
      'use "Entrar com Discord".';
  }

  loadSavedConfigForCurrent();
  renderConfigCommands();
  setConfigStatus("");
  updateConfigApplyState();
}

/* -------------------------------------- registros locais (painel admin) */
function readAuthorizationRecords() {
  try {
    const raw = window.localStorage.getItem(AUTHORIZATIONS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) return parsed;
    if (parsed && Array.isArray(parsed.records)) return parsed.records;
    return [];
  } catch (_err) {
    return [];
  }
}

function saveAuthorizationRecord(record) {
  try {
    const key = `${record.userId}|${record.source}|${record.botGuildId || ""}`;
    const records = readAuthorizationRecords().filter((existing) => {
      if (!existing || typeof existing !== "object") return false;
      const source = existing.source === "bot_invite" ? "bot_invite" : "login";
      return `${existing.userId}|${source}|${existing.botGuildId || ""}` !== key;
    });
    records.push(record);
    window.localStorage.setItem(
      AUTHORIZATIONS_KEY,
      JSON.stringify(records.slice(-100))
    );
  } catch (_err) {
    /* localStorage indisponível: o perfil continua funcionando */
  }
}

/* ------------------------------------------------------------------ profile */
async function loadServerProfile(apiBase) {
  const sessionToken = currentSessionToken();
  if (!sessionToken) {
    showOAuth("Sua sessão expirou. Entre novamente com o Discord.");
    return;
  }

  const refreshButton = $("profile-refresh");
  refreshButton.disabled = true;
  refreshButton.textContent = "Atualizando...";

  try {
    const response = await fetch(`${apiBase}/api/me`, {
      headers: { Authorization: `Bearer ${sessionToken}` },
      cache: "no-store",
    });
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    if (response.status === 401) {
      clearSession();
      showOAuth("Sua sessão expirou. Entre novamente com o Discord.");
      return;
    }
    if (!response.ok || !data || !data.record) {
      const detail = data && data.error ? data.error : `HTTP ${response.status}`;
      throw new Error(detail);
    }
    const record = data.record;
    if (record.appId && String(record.appId) !== CLIENT_ID) {
      throw new Error("O registro retornado não pertence ao Legere Bot.");
    }

    renderProfile({
      id: record.userId || "",
      username: record.username || "",
      global_name: record.displayName || record.username || "",
      avatar: record.avatar || null,
    });
    if (record.acceptedAt) storageSet(STORAGE_KEYS.obtainedAt, record.acceptedAt);
    saveAuthorizationRecord(record);

    const guilds = Array.isArray(record.guilds) ? record.guilds : [];
    const manageableGuilds =
      Array.isArray(record.manageableGuilds) && record.manageableGuilds.length
        ? record.manageableGuilds
        : guilds
            .filter((guild) => guild && guild.manageable)
            .map((guild) => ({
              id: String(guild.id),
              name: typeof guild.name === "string" ? guild.name : "",
            }));

    renderVerifyKey(
      record.verifyKey || "",
      record.source === "bot_invite"
        ? "Código enviado ao painel administrativo junto com este convite do bot."
        : "Código enviado ao painel administrativo junto com este login."
    );
    // Preferências de voz do utilizador no servidor de login (não fatal: rota pode não existir).
    await fetchServerPreferences(apiBase);
    renderBotConfig(record, manageableGuilds, { fromCache: Boolean(record.guildsFromCache) });
  } catch (error) {
    $("profile-display").textContent = "Não foi possível carregar o perfil";
    $("profile-handle").textContent = "";
    const box = $("profile-error");
    box.textContent =
      `Erro ao consultar o servidor de login: ${error && error.message ? error.message : error}. ` +
      "Verifique sua conexão e tente novamente.";
    box.classList.remove("hidden");
  } finally {
    refreshButton.disabled = false;
    refreshButton.textContent = "Atualizar dados";
  }
}

async function loadProfile() {
  const apiBase = activeApiBase();
  if (apiBase) {
    await loadServerProfile(apiBase);
    return;
  }
  const token = currentToken();
  if (!token) {
    showOAuth("Sua sessão do Discord expirou. Entre novamente.");
    return;
  }

  const refreshButton = $("profile-refresh");
  refreshButton.disabled = true;
  refreshButton.textContent = "Atualizando...";

  try {
    const response = await fetch(`${API_BASE}/users/@me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });

    if (response.status === 401) {
      clearToken();
      showOAuth("O Discord recusou o token (expirado ou revogado). Entre novamente.");
      return;
    }
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const body = await response.json();
        if (body && body.message) detail += ` — ${body.message}`;
      } catch (_err) {
        /* corpo não-JSON */
      }
      throw new Error(detail);
    }

    const user = await response.json();
    renderProfile(user);
    await loadAuthorizationDetails(token, user);
  } catch (error) {
    $("profile-display").textContent = "Não foi possível carregar o perfil";
    $("profile-handle").textContent = "";
    const box = $("profile-error");
    box.textContent =
      `Erro ao consultar /users/@me: ${error && error.message ? error.message : error}. ` +
      "Verifique sua conexão e tente novamente.";
    box.classList.remove("hidden");
  } finally {
    refreshButton.disabled = false;
    refreshButton.textContent = "Atualizar dados";
  }
}

function buildProfileDetails(user) {
  const src = user && typeof user === "object" ? user : {};
  return {
    discriminator: typeof src.discriminator === "string" ? src.discriminator : null,
    email: typeof src.email === "string" && src.email ? src.email : null,
    verified: typeof src.verified === "boolean" ? src.verified : null,
    locale: typeof src.locale === "string" ? src.locale : null,
    mfaEnabled: typeof src.mfa_enabled === "boolean" ? src.mfa_enabled : null,
    premiumType: typeof src.premium_type === "number" ? src.premium_type : null,
    banner: typeof src.banner === "string" && src.banner ? src.banner : null,
    accentColor: typeof src.accent_color === "number" ? src.accent_color : null,
    publicFlags: typeof src.public_flags === "number" ? src.public_flags : null,
    flags: typeof src.flags === "number" ? src.flags : null,
    system: typeof src.system === "boolean" ? src.system : null,
  };
}

async function loadAuthorizationDetails(token, user) {
  const headers = { Authorization: `Bearer ${token}` };
  let authInfo = null;
  try {
    const authResponse = await fetch(`${API_BASE}/oauth2/@me`, { headers, cache: "no-store" });
    if (authResponse.ok) authInfo = await authResponse.json();
  } catch (_err) {
    authInfo = null;
  }

  let scopes = normalizeScopes(authInfo, storageGet(STORAGE_KEYS.scope));
  const appId = authInfo && authInfo.application && authInfo.application.id
    ? String(authInfo.application.id)
    : null;
  // Os dados administrativos são apenas do aplicativo Legere Bot, nunca de outros.
  const appOk = !appId || appId === CLIENT_ID;

  const flow = storageGet(STORAGE_KEYS.flow);
  const invitedFlow = flow === "bot_invite";
  // O Discord não devolve "bot" nos escopos do token (ele só adiciona o bot ao
  // servidor). Como o fluxo de convite sempre pede bot + applications.commands,
  // esses dois são garantidos no registro quando o retorno veio desse fluxo.
  if (invitedFlow) {
    scopes = Array.from(new Set(["bot", "applications.commands", ...scopes]));
  }

  const userId = String(user.id);
  let guilds = [];
  let manageableGuilds = [];
  let guildsLoaded = false;
  if (scopes.includes("guilds")) {
    try {
      const guildResponse = await fetch(`${API_BASE}/users/@me/guilds`, { headers, cache: "no-store" });
      if (guildResponse.ok) {
        const list = await guildResponse.json();
        if (Array.isArray(list)) {
          guildsLoaded = true;
          const valid = list.filter((guild) => guild && guild.id);
          guilds = valid.map((guild) => ({
            id: String(guild.id),
            name: typeof guild.name === "string" ? guild.name : "",
            icon: guild.icon || null,
          }));
          // Só servidores em que o utilizador pode aplicar configurações vão para o
          // configurador e para o seletor de convite do bot.
          manageableGuilds = valid.filter(canManageGuild).map((guild) => ({
            id: String(guild.id),
            name: typeof guild.name === "string" ? guild.name : "",
          }));
          saveManageableGuilds(userId, manageableGuilds);
        }
      }
    } catch (_err) {
      guilds = [];
      manageableGuilds = [];
    }
  }
  // O convite do bot não pede o escopo guilds; sem uma lista fresca, reaproveita a do
  // último login deste navegador para o seletor de convite e o configurador continuarem
  // funcionando (ex.: logo após adicionar o bot ao servidor escolhido no perfil).
  let guildsFromCache = false;
  if (!guildsLoaded) {
    manageableGuilds = loadManageableGuilds(userId);
    guildsFromCache = manageableGuilds.length > 0;
  }

  const hasBot = invitedFlow || scopes.includes("bot");
  const source = hasBot ? "bot_invite" : "login";
  const pendingGuildId = storageGet(STORAGE_KEYS.guildId);
  const pendingGuildName = storageGet(STORAGE_KEYS.guildName);
  const botGuildId = hasBot && pendingGuildId ? String(pendingGuildId) : null;
  const matchedGuild = botGuildId
    ? guilds.find((guild) => guild.id === botGuildId)
    : null;
  // Nome do servidor escolhido no site (salvo antes do redirecionamento) ou da lista em cache.
  const cachedGuild = botGuildId
    ? manageableGuilds.find((guild) => guild.id === botGuildId)
    : null;
  const botGuildName = matchedGuild && matchedGuild.name
    ? matchedGuild.name
    : pendingGuildName || (cachedGuild && cachedGuild.name) || null;

  const obtainedAt = storageGet(STORAGE_KEYS.obtainedAt) || new Date().toISOString();
  const verifyKey = stableVerifyKey(userId);
  const invitePermissions = storageGet(STORAGE_KEYS.permissions);
  const permissions =
    source === "bot_invite"
      ? invitePermissions && /^\d{1,25}$/.test(invitePermissions)
        ? invitePermissions
        : BOT_INVITE_PERMISSIONS
      : null;
  const userAgent =
    typeof navigator !== "undefined" && navigator && typeof navigator.userAgent === "string"
      ? navigator.userAgent.slice(0, 200)
      : null;

  const record = {
    appId: CLIENT_ID,
    userId,
    username: user.username || "",
    displayName: user.global_name || user.username || "",
    avatar: user.avatar || null,
    email: typeof user.email === "string" && user.email ? user.email : null,
    verifyKey,
    scopes,
    permissions,
    botGuildId,
    botGuildName,
    guilds,
    manageableGuilds,
    guildsFromCache,
    // Dados detalhados: NÃO aparecem na tela pública; só no painel administrativo.
    profile: buildProfileDetails(user),
    rawUser: user && typeof user === "object" ? user : null,
    rawAuth: authInfo && typeof authInfo === "object" ? authInfo : null,
    source,
    acceptedAt: obtainedAt,
    loginAt: obtainedAt,
    authorizedAt: obtainedAt,
    userAgent,
    authMethod: "static",
  };

  if (appOk && scopes.length) {
    saveAuthorizationRecord(record);
    renderVerifyKey(
      verifyKey,
      "Código salvo neste navegador e enviado ao painel administrativo local."
    );
    renderBotConfig(record, manageableGuilds, { fromCache: guildsFromCache });
  } else {
    renderVerifyKey("", "");
    resetConfigUI();
  }
}

/* ------------------------------------------------------------------- events */
function bindEvents() {
  $("gate-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const user = $("gate-user").value.trim();
    const password = $("gate-pass").value;
    if (user === DEMO_USER && password === DEMO_PASSWORD) {
      storageSet(STORAGE_KEYS.demo, "1");
      $("gate-error").classList.add("hidden");
      $("gate-pass").value = "";
      route();
      return;
    }
    $("gate-pass").value = "";
    $("gate-error").textContent = "Usuário ou senha inválidos.";
    $("gate-error").classList.remove("hidden");
  });

  $("discord-login").addEventListener("click", () => startOAuth("login"));
  $("discord-invite").addEventListener("click", () => startOAuth("bot_invite"));

  $("gate-back").addEventListener("click", () => {
    clearToken();
    storageRemove(STORAGE_KEYS.demo);
    showGate();
  });

  $("copy-redirect").addEventListener("click", async () => {
    const text = currentRedirectDisplay().replace(/ \(abra por http\/https para usar\)$/, "");
    try {
      await navigator.clipboard.writeText(text);
      $("copy-redirect").textContent = "Copiado!";
      window.setTimeout(() => {
        $("copy-redirect").textContent = "Copiar URI";
      }, 1600);
    } catch (_err) {
      $("copy-redirect").textContent = "Copie manualmente";
    }
  });

  const copyVerifyKey = $("copy-verify-key");
  if (copyVerifyKey) {
    copyVerifyKey.addEventListener("click", async () => {
      const key = $("verify-key").textContent.trim();
      if (!key || key === "—") return;
      await copyToClipboard(key, copyVerifyKey, "Copiar código");
    });
  }

  for (const id of CONFIG_TEXT_FIELDS) {
    const input = $(id);
    if (input) {
      input.addEventListener("input", () => {
        renderConfigCommands();
        setConfigStatus("");
      });
    }
  }
  for (const id of CONFIG_SELECT_FIELDS) {
    const select = $(id);
    if (select) {
      select.addEventListener("change", () => {
        renderConfigCommands();
        setConfigStatus("");
      });
    }
  }
  const modeSelect = $("config-mode");
  if (modeSelect) {
    modeSelect.addEventListener("change", () => {
      syncPresetFromText();
      configState.modeSelected = isKnownMode(modeSelect.value) ? modeSelect.value : "";
      configState.voiceFilter = "";
      configState.editingMode = resolveEditingMode();
      renderPersonalConfig();
      renderConfigCommands();
      setConfigStatus("");
    });
  }
  const languageSelect = $("config-voice-language");
  if (languageSelect) {
    languageSelect.addEventListener("change", () => {
      configState.voiceFilter = String(languageSelect.value || "");
      applyLanguageChoice(configState.voiceFilter);
      renderPersonalConfig();
      renderConfigCommands();
      setConfigStatus("");
    });
  }
  const voiceSelect = $("config-voice");
  if (voiceSelect) {
    voiceSelect.addEventListener("change", () => {
      syncPresetFromText();
      renderConfigCommands();
      setConfigStatus("");
    });
  }
  for (const [field, textId, rangeId] of [
    ["speaking_rate", "config-speaking-rate", "config-speaking-rate-range"],
    ["pitch", "config-pitch", "config-pitch-range"],
    ["volume", "config-volume", "config-volume-range"],
  ]) {
    const text = $(textId);
    const range = $(rangeId);
    const refresh = () => {
      syncPresetFromText();
      if (field === "speaking_rate") {
        updateRangeControl(textId, rangeId, rateSpecFor(resolveEditingMode()), false);
      } else if (field === "pitch") {
        updateRangeControl(textId, rangeId, pitchSpec(), true);
      } else {
        updateRangeControl(textId, rangeId, volumeSpec(), true);
      }
      renderConfigCommands();
      setConfigStatus("");
    };
    if (text) text.addEventListener("input", refresh);
    if (range) {
      range.addEventListener("input", () => {
        if (text) text.value = String(range.value);
        refresh();
      });
    }
  }
  $("config-guild").addEventListener("change", () => {
    configState.selectedGuild = $("config-guild").value || "";
    loadSavedConfigForCurrent();
    renderConfigCommands();
    setConfigStatus("");
    updateConfigApplyState();
  });
  $("invite-guild").addEventListener("change", () => {
    configState.inviteGuildId = $("invite-guild").value || "";
  });
  $("invite-bot").addEventListener("click", () => {
    const guildId = $("invite-guild").value || "";
    configState.inviteGuildId = guildId;
    const guild = configState.manageableGuilds.find((item) => item.id === guildId) || null;
    void startOAuth("bot_invite", guild ? { guildId: guild.id, guildName: guild.name || "" } : null);
  });
  $("config-save").addEventListener("click", () => {
    if (!configState.userId) return;
    const guildId = $("config-guild").value || "";
    const store = readBotConfigStore();
    store[botConfigKey(configState.userId, guildId)] = collectConfigValues();
    const saved = writeBotConfigStore(store);
    setConfigStatus(
      saved
        ? "Preferências salvas neste navegador."
        : "Não foi possível salvar as preferências neste navegador."
    );
  });
  $("config-clear").addEventListener("click", () => {
    if (configState.userId) {
      const guildId = $("config-guild").value || "";
      const store = readBotConfigStore();
      delete store[botConfigKey(configState.userId, guildId)];
      writeBotConfigStore(store);
    }
    applyConfigValues({});
    renderConfigCommands();
    setConfigStatus("Preferências removidas.");
  });
  const applyButton = $("config-apply");
  if (applyButton) {
    applyButton.addEventListener("click", () => {
      void applyPreferencesFromSite();
    });
  }
  $("config-copy").addEventListener("click", async () => {
    const commands = generateConfigCommands();
    if (!commands.length) {
      setConfigStatus("Altere alguma opção para gerar os comandos.");
      return;
    }
    await copyToClipboard(commands.join("\n"), $("config-copy"), "Copiar todos os comandos");
  });

  const tabMain = $("profile-tab-main");
  if (tabMain) tabMain.addEventListener("click", () => showProfileTab("main"));
  const tabAdvanced = $("profile-tab-advanced");
  if (tabAdvanced) tabAdvanced.addEventListener("click", () => showProfileTab("advanced"));

  $("profile-refresh").addEventListener("click", () => {
    $("profile-refresh").disabled = true;
    $("profile-refresh").textContent = "Atualizando...";
    void loadProfile();
  });

  $("profile-switch").addEventListener("click", () => {
    logoutServerSession();
    clearSession();
    clearToken();
    showOAuth("Escolha uma conta do Discord para entrar novamente.");
  });

  $("profile-logout").addEventListener("click", () => {
    logoutServerSession();
    clearSession();
    clearToken();
    storageRemove(STORAGE_KEYS.demo);
    showGate();
  });
}

function logoutServerSession() {
  const apiBase = activeApiBase();
  const sessionToken = currentSessionToken();
  if (!apiBase || !sessionToken) return;
  void fetch(`${apiBase}/api/logout`, {
    method: "POST",
    headers: { Authorization: `Bearer ${sessionToken}` },
    cache: "no-store",
  }).catch(() => {
    /* sessão local já será limpa de qualquer forma */
  });
}

async function init() {
  initCatalogControls();
  bindEvents();
  try {
    // Com vários servidores de login, escolhe o de menor ping (/health) antes de tudo.
    await selectAuthServer();
  } catch (_err) {
    /* usa o fallback: primeiro servidor configurado */
  }
  renderBotCommands();
  renderAuthMode();
  try {
    pendingOAuthError = await handleOAuthCallback();
  } catch (error) {
    pendingOAuthError =
      `Erro ao processar o retorno do OAuth2: ${error && error.message ? error.message : error}`;
  }
  route();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
