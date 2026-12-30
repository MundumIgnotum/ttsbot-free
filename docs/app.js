/* TTS Bot Free — painel OAuth2 do Discord (GitHub Pages, 100% estático).
 *
 * Segurança:
 *  - O fluxo usa o "implicit grant" (response_type=token): o Discord devolve o
 *    token no fragmento da URL (#access_token=...), que nunca é enviado a um
 *    servidor. Nenhum Client Secret é necessário (e ele NUNCA deve ser colocado
 *    neste site público).
 *  - O login de demonstração (usuário/senha abaixo) roda só no navegador e
 *    serve apenas como portão visual; qualquer pessoa pode ler o app.js.
 *    A identidade real é verificada pelo próprio Discord no OAuth2.
 */
"use strict";

const CLIENT_ID = "1587907732684410983";
const OAUTH_AUTHORIZE_URL = "https://discord.com/oauth2/authorize";
const API_BASE = "https://discord.com/api/v10";
const SCOPES = "identify email";

// Portão de demonstração (visível no código-fonte de propósito; não é segurança real).
const DEMO_USER = "Utilizauser";
const DEMO_PASSWORD = "PassFuckingHard123";

const STORAGE_KEYS = {
  demo: "ttsbot.demo_ok",
  state: "ttsbot.oauth_state",
  token: "ttsbot.access_token",
  expiresAt: "ttsbot.access_token_expires_at",
  scope: "ttsbot.scope",
};

const $ = (id) => document.getElementById(id);

const views = {
  gate: $("view-gate"),
  oauth: $("view-oauth"),
  profile: $("view-profile"),
};

function showView(name) {
  for (const [key, element] of Object.entries(views)) {
    element.classList.toggle("hidden", key !== name);
  }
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

function startOAuth() {
  if (!oauthUsable()) {
    setGlobalError(
      "O OAuth do Discord só funciona com a página servida por http(s) — publique no GitHub Pages " +
        "ou rode um servidor local (ex.: python -m http.server 8000 --directory docs)."
    );
    return;
  }
  const state = randomState();
  storageSet(STORAGE_KEYS.state, state);

  const params = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: "token",
    redirect_uri: redirectUri(),
    scope: SCOPES,
    state,
  });
  window.location.assign(`${OAUTH_AUTHORIZE_URL}?${params.toString()}`);
}

function handleOAuthCallback() {
  const rawHash = window.location.hash.startsWith("#")
    ? window.location.hash.slice(1)
    : window.location.hash;
  if (!rawHash) return null;

  const params = new URLSearchParams(rawHash);
  const error = params.get("error");
  const accessToken = params.get("access_token");
  const state = params.get("state");
  const expectedState = storageGet(STORAGE_KEYS.state);

  let message = null;

  if (error) {
    const description = params.get("error_description") || error;
    message = `A autorização do Discord falhou: ${description}`;
    clearToken();
  } else if (accessToken) {
    if (!expectedState || state !== expectedState) {
      message =
        "A resposta do OAuth não corresponde a esta sessão (state inválido). " +
        "Tente entrar com o Discord novamente.";
      clearToken();
    } else {
      const expiresIn = Number.parseInt(params.get("expires_in") || "0", 10);
      const lifetimeMs = (Number.isFinite(expiresIn) && expiresIn > 0 ? expiresIn : 3600) * 1000;
      storageSet(STORAGE_KEYS.token, accessToken);
      storageSet(STORAGE_KEYS.expiresAt, String(Date.now() + lifetimeMs));
      storageSet(STORAGE_KEYS.scope, params.get("scope") || SCOPES);
    }
  }

  storageRemove(STORAGE_KEYS.state);
  // Remove o token do fragmento da URL/histórico.
  try {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch (_err) {
    window.location.hash = "";
  }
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
}

/* -------------------------------------------------------------------- views */
function showGate(message) {
  showView("gate");
  $("gate-error").classList.toggle("hidden", !message);
  $("gate-error").textContent = message || "";
  $("gate-user").value = "";
  $("gate-pass").value = "";
  window.setTimeout(() => $("gate-user").focus(), 0);
}

function showOAuth(message) {
  showView("oauth");
  $("redirect-uri").textContent = oauthUsable()
    ? redirectUri()
    : `${redirectUri()} (abra por http/https para usar)`;
  $("copy-redirect").textContent = "Copiar URI";
  if (message) setGlobalError(message);
}

let pendingOAuthError = null;

function route() {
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
  $("profile-display").textContent = "Carregando...";
  $("profile-handle").textContent = "";
  $("profile-badge").classList.add("hidden");
  $("profile-avatar").removeAttribute("src");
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

  $("discord-login").addEventListener("click", startOAuth);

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

function init() {
  bindEvents();
  pendingOAuthError = handleOAuthCallback();
  route();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
