/* Legere Bot — painel OAuth2 do Discord (GitHub Pages, 100% estático).
 *
 * Segurança:
 *  - O fluxo usa o "authorization code grant" com PKCE (S256): o Discord devolve
 *    um código de uso único na query string, trocado no próprio navegador por um
 *    token de acesso usando apenas client_id + code_verifier. Nenhum Client
 *    Secret é necessário (e ele NUNCA deve ser colocado neste site público).
 *  - O login de demonstração (usuário/senha abaixo) roda só no navegador e
 *    serve apenas como portão visual; qualquer pessoa pode ler o app.js.
 *    A identidade real é verificada pelo próprio Discord no OAuth2.
 *  - As permissões (scopes) aceitas são consultadas em GET /oauth2/@me e
 *    guardadas apenas no localStorage deste navegador para o painel admin.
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
  permissions: "ttsbot.oauth_permissions",
  obtainedAt: "ttsbot.token_obtained_at",
};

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

async function startOAuth(flow) {
  if (!oauthUsable()) {
    setGlobalError(
      "O OAuth do Discord só funciona com a página servida por http(s) — publique no GitHub Pages " +
        "ou rode um servidor local (ex.: python -m http.server 8000 --directory docs)."
    );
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
  $("redirect-uri").textContent = oauthUsable()
    ? redirectUri()
    : `${redirectUri()} (abra por http/https para usar)`;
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
  if (currentToken()) {
    showProfileView();
    return;
  }
  const message = pendingOAuthError;
  pendingOAuthError = null;
  showOAuth(message);
}

function showProfileView() {
  showView("profile");
  $("profile-error").classList.add("hidden");
  $("profile-error").textContent = "";
  $("profile-fields").replaceChildren();
  $("profile-raw").textContent = "";
  $("profile-auth-raw").textContent = "";
  $("profile-display").textContent = "Carregando...";
  $("profile-handle").textContent = "";
  $("profile-badge").classList.add("hidden");
  $("profile-avatar").removeAttribute("src");
  resetPermissions();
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

function yesNo(value) {
  if (value === true) return "Sim";
  if (value === false) return "Não";
  return "—";
}

function premiumLabel(value) {
  const names = { 0: "Nenhum", 1: "Nitro Classic", 2: "Nitro", 3: "Nitro Basic" };
  return names[value] ?? `Desconhecido (${value ?? "—"})`;
}

function addField(list, label, value) {
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
  list.append(dt, dd);
}

function renderProfile(user) {
  const displayName = user.global_name || user.username || "Usuário do Discord";
  const avatar = $("profile-avatar");
  avatar.src = avatarUrl(user);
  avatar.alt = `Avatar de ${displayName}`;

  $("profile-display").textContent = displayName;
  const handle = user.discriminator && user.discriminator !== "0"
    ? `@${user.username}#${user.discriminator}`
    : `@${user.username}`;
  $("profile-handle").textContent = handle;

  const badge = $("profile-badge");
  if (user.verified === true) {
    badge.textContent = "E-mail verificado";
    badge.className = "badge";
  } else if (user.verified === false) {
    badge.textContent = "E-mail não verificado";
    badge.className = "badge unverified";
  } else {
    badge.className = "badge hidden";
  }

  const fields = $("profile-fields");
  fields.replaceChildren();
  addField(fields, "ID", user.id);
  addField(fields, "Nome de usuário", user.username);
  addField(fields, "Nome de exibição", user.global_name);
  addField(fields, "Discriminador", user.discriminator);
  addField(
    fields,
    "E-mail",
    user.email ?? "não fornecido (escopo de e-mail não autorizado)"
  );
  addField(fields, "E-mail verificado", yesNo(user.verified));
  addField(fields, "Idioma (locale)", user.locale);
  addField(fields, "MFA ativo", yesNo(user.mfa_enabled));
  addField(fields, "Assinatura", premiumLabel(user.premium_type));
  addField(fields, "Avatar (hash)", user.avatar ?? "avatar padrão");
  addField(fields, "Banner (hash)", user.banner ?? "nenhum");
  addField(
    fields,
    "Cor de destaque",
    user.accent_color === null || user.accent_color === undefined
      ? null
      : `#${Number(user.accent_color).toString(16).padStart(6, "0")}`
  );
  addField(fields, "Flags públicas", user.public_flags);
  addField(fields, "Flags", user.flags);
  addField(fields, "Conta do sistema", yesNo(user.system));

  $("profile-raw").textContent = JSON.stringify(user, null, 2);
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

function scopeChip(scope) {
  const chip = document.createElement("span");
  const mandatory = scope === "bot";
  chip.className = mandatory ? "chip scope-chip mandatory" : "chip scope-chip";
  chip.textContent = mandatory ? `${scope} (obrigatório)` : scope;
  if (mandatory) {
    chip.title = `Permissão obrigatória para usar o ${BOT_NAME}`;
  }
  return chip;
}

function resetPermissions() {
  $("profile-scopes").replaceChildren();
  $("profile-guilds").replaceChildren();
  $("profile-bot-note").classList.add("hidden");
  $("profile-bot-note").textContent = "";
  $("profile-scopes-note").textContent = "Consultando permissões...";
  $("profile-guilds-box").classList.add("hidden");
  $("profile-guilds-count").textContent = "";
}

function renderPermissions(scopes, record, options) {
  const appOk = !options || options.appOk !== false;
  const scopesBox = $("profile-scopes");
  scopesBox.replaceChildren();
  if (!scopes.length) {
    const empty = document.createElement("span");
    empty.className = "muted small";
    empty.textContent = "O Discord não retornou permissões para este acesso.";
    scopesBox.append(empty);
  } else {
    for (const scope of scopes) scopesBox.append(scopeChip(scope));
  }

  const note = $("profile-scopes-note");
  if (!appOk) {
    note.textContent =
      "Este token não pertence ao aplicativo Legere Bot; os dados não foram registrados.";
  } else if (!scopes.length) {
    note.textContent = "Não foi possível consultar GET /oauth2/@me; tente atualizar os dados.";
  } else {
    note.textContent =
      "Permissões retornadas pelo Discord para este acesso. Elas ficam salvas apenas neste " +
      "navegador (localStorage) para o painel administrativo.";
  }

  const botNote = $("profile-bot-note");
  if (appOk && record && record.scopes.includes("bot")) {
    if (record.botGuildId) {
      const serverName = record.botGuildName || `Servidor ${record.botGuildId}`;
      botNote.textContent = `${BOT_NAME} adicionado ao servidor ${serverName} com as permissões acima.`;
    } else {
      botNote.textContent = `${BOT_NAME} adicionado com as permissões acima.`;
    }
    botNote.classList.remove("hidden");
  } else {
    botNote.classList.add("hidden");
    botNote.textContent = "";
  }

  const guildsBox = $("profile-guilds-box");
  const guilds = record && Array.isArray(record.guilds) ? record.guilds : [];
  if (guilds.length) {
    guildsBox.classList.remove("hidden");
    $("profile-guilds-count").textContent =
      `${guilds.length} servidor(es) visível(is) pelo escopo guilds:`;
    const chips = $("profile-guilds");
    chips.replaceChildren();
    const shown = guilds.slice(0, 15);
    for (const guild of shown) {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = guild.name || `Servidor ${guild.id}`;
      chip.title = `ID ${guild.id}`;
      chips.append(chip);
    }
    if (guilds.length > shown.length) {
      const more = document.createElement("span");
      more.className = "chip";
      more.textContent = `+${guilds.length - shown.length} outro(s)`;
      chips.append(more);
    }
  } else {
    guildsBox.classList.add("hidden");
    $("profile-guilds").replaceChildren();
  }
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
async function loadProfile() {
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

async function loadAuthorizationDetails(token, user) {
  const headers = { Authorization: `Bearer ${token}` };
  let authInfo = null;
  let authError = null;
  try {
    const authResponse = await fetch(`${API_BASE}/oauth2/@me`, { headers, cache: "no-store" });
    if (authResponse.ok) authInfo = await authResponse.json();
    else authError = `HTTP ${authResponse.status}`;
  } catch (error) {
    authError = error && error.message ? error.message : String(error);
  }

  $("profile-auth-raw").textContent = authInfo
    ? JSON.stringify(authInfo, null, 2)
    : `Não foi possível consultar /oauth2/@me (${authError || "sem resposta"}).`;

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

  let guilds = [];
  if (scopes.includes("guilds")) {
    try {
      const guildResponse = await fetch(`${API_BASE}/users/@me/guilds`, { headers, cache: "no-store" });
      if (guildResponse.ok) {
        const list = await guildResponse.json();
        if (Array.isArray(list)) {
          guilds = list
            .filter((guild) => guild && guild.id)
            .map((guild) => ({
              id: String(guild.id),
              name: typeof guild.name === "string" ? guild.name : "",
              icon: guild.icon || null,
            }));
        }
      }
    } catch (_err) {
      guilds = [];
    }
  }

  const hasBot = invitedFlow || scopes.includes("bot");
  const source = hasBot ? "bot_invite" : "login";
  const pendingGuildId = storageGet(STORAGE_KEYS.guildId);
  const botGuildId = hasBot && pendingGuildId ? String(pendingGuildId) : null;
  const matchedGuild = botGuildId
    ? guilds.find((guild) => guild.id === botGuildId)
    : null;

  const record = {
    appId: CLIENT_ID,
    userId: String(user.id),
    username: user.username || "",
    displayName: user.global_name || user.username || "",
    avatar: user.avatar || null,
    scopes,
    botGuildId,
    botGuildName: matchedGuild ? matchedGuild.name : null,
    guilds,
    source,
    acceptedAt: storageGet(STORAGE_KEYS.obtainedAt) || new Date().toISOString(),
  };

  if (appOk && scopes.length) saveAuthorizationRecord(record);
  renderPermissions(scopes, record, { appOk });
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
    const text = redirectUri();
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

  $("profile-refresh").addEventListener("click", () => {
    $("profile-refresh").disabled = true;
    $("profile-refresh").textContent = "Atualizando...";
    void loadProfile();
  });

  $("profile-switch").addEventListener("click", () => {
    clearToken();
    showOAuth("Escolha uma conta do Discord para entrar novamente.");
  });

  $("profile-logout").addEventListener("click", () => {
    clearToken();
    storageRemove(STORAGE_KEYS.demo);
    showGate();
  });
}

async function init() {
  bindEvents();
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
