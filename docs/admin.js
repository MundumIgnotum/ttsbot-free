/* Legere Bot — área administrativa criptografada (100% estático, GitHub Pages).
 *
 * Como a proteção funciona:
 *  - O usuário e a senha administrativos NUNCA ficam em texto claro neste código.
 *    A partir de "usuario\0senha" o navegador deriva 64 bytes com PBKDF2-HMAC-SHA256
 *    (sal aleatório em admin-config.js): 32 bytes viram verificador e 32 bytes viram
 *    a chave AES-256-GCM que descriptografa admin-data.enc.json.
 *  - Sem a senha correta, o conteúdo do blob criptografado é ilegível.
 *  - O blob e o verificador são públicos (GitHub Pages); por isso use uma senha
 *    administrativa forte e exclusiva. Isto protege contra visitantes casuais, mas
 *    não substitui um servidor de autenticação.
 *  - Só são aceitos registros do aplicativo Legere Bot (APP_CLIENT_ID); dados de
 *    outros aplicativos são ignorados.
 *  - Além do blob, o painel combina os registros locais deste navegador
 *    (localStorage "legere.authorizations.v1"), gravados pelo app.js quando um
 *    utilizador entra com o Discord ou adiciona o bot pelo site, e os registros
 *    do servidor de login opcional (auth-server/), buscados em /api/admin/records
 *    com as mesmas credenciais administrativas.
 *  - Cada registro guarda login, servidores, autorizações (escopos), perfil e o
 *    verify_key do utilizador; a aba "logins" mostra o histórico completo.
 */
(function () {
  "use strict";

  const APP_CLIENT_ID = "1587907732684410983";
  const APP_NAME = "Legere Bot";
  const LOCAL_RECORDS_KEY = "legere.authorizations.v1";
  const AAD_PREFIX = "legere-admin-v1:";

  // Ordem das abas; "bot" é sempre a primeira porque é obrigatório para usar o bot.
  const ADMIN_SCOPE_ORDER = [
    "bot",
    "applications.commands",
    "identify",
    "email",
    "connections",
    "guilds",
    "guilds.join",
    "guilds.members.read",
    "gdm.join",
    "rpc",
    "rpc.notifications.read",
    "rpc.voice.read",
    "rpc.voice.write",
    "rpc.video.read",
    "rpc.video.write",
    "rpc.screenshare.read",
    "rpc.screenshare.write",
    "rpc.activities.write",
    "webhook.incoming",
    "messages.read",
    "applications.builds.read",
    "applications.store.update",
    "applications.entitlements",
    "role_connections.write",
    "openid",
    "applications.commands.permissions.update",
  ];

  const SCOPE_INFO = {
    bot: "Adiciona o Legere Bot ao servidor. É obrigatório para usar o bot — não existe bot sem esta permissão.",
    "applications.commands": "Permite que o Legere Bot registre e use comandos de barra (/) no servidor.",
    identify: "Acesso ao nome de usuário, avatar e dados básicos do perfil.",
    email: "Acesso ao endereço de e-mail da conta do Discord.",
    connections: "Acesso às contas externas conectadas (Steam, YouTube, GitHub, etc.).",
    guilds: "Acesso à lista de servidores em que o utilizador está.",
    "guilds.join": "Permite adicionar o utilizador a um servidor.",
    "guilds.members.read": "Acesso aos dados de membro do utilizador nos servidores.",
    "gdm.join": "Permite entrar em mensagens diretas de grupo.",
    rpc: "Acesso ao Rich Presence via RPC local.",
    "rpc.notifications.read": "Leitura de notificações via RPC.",
    "rpc.voice.read": "Leitura do estado de voz via RPC.",
    "rpc.voice.write": "Controle do estado de voz via RPC.",
    "rpc.video.read": "Leitura do estado de vídeo via RPC.",
    "rpc.video.write": "Controle do estado de vídeo via RPC.",
    "rpc.screenshare.read": "Leitura do compartilhamento de tela via RPC.",
    "rpc.screenshare.write": "Controle do compartilhamento de tela via RPC.",
    "rpc.activities.write": "Controle de atividades via RPC.",
    "webhook.incoming": "Criação de webhook de entrada.",
    "messages.read": "Leitura de mensagens (escopo restrito).",
    "applications.builds.read": "Leitura de builds de aplicativos.",
    "applications.store.update": "Atualização de anúncios da loja de aplicativos.",
    "applications.entitlements": "Leitura de benefícios (entitlements) da aplicação.",
    "role_connections.write": "Conexão de cargos (Linked Roles).",
    openid: "OpenID Connect.",
    "applications.commands.permissions.update": "Atualização de permissões dos comandos de barra.",
  };

  const $ = (id) => document.getElementById(id);

  const state = {
    unlocked: false,
    blobRecords: [],
    localRecords: [],
    serverRecords: [],
    combined: [],
    blobCount: 0,
    localCount: 0,
    serverCount: 0,
    serverConfigured: false,
    serverLoaded: false,
    serverError: "",
    serverSkipped: 0,
    adminCreds: null,
    adminToken: "",
    adminTokenExpiresAt: 0,
    blobMissing: false,
    skipped: 0,
    activeScope: "bot",
    busy: false,
    github: null,
    githubSyncing: false,
  };

  /* ------------------------------------------------------------- utilidades */
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function b64ToBytes(value) {
    const binary = window.atob(String(value));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }

  function timingSafeEqual(a, b) {
    if (!a || !b || a.length !== b.length) return false;
    let diff = 0;
    for (let i = 0; i < a.length; i += 1) diff |= a[i] ^ b[i];
    return diff === 0;
  }

  function toIdString(value) {
    if (typeof value === "string") return value.trim();
    if (typeof value === "number" && Number.isFinite(value)) return String(Math.trunc(value));
    return "";
  }

  function scopeInfo(scope) {
    return {
      label: scope,
      description: SCOPE_INFO[scope] || "Permissão OAuth2 concedida pelo utilizador.",
    };
  }

  function orderedScopes(scopes, includeBot) {
    const set = new Set(Array.from(scopes || []));
    if (includeBot) set.add("bot");
    const known = ADMIN_SCOPE_ORDER.filter((scope) => set.has(scope));
    const extra = Array.from(set)
      .filter((scope) => !ADMIN_SCOPE_ORDER.includes(scope))
      .sort();
    return known.concat(extra);
  }

  function formatDate(value) {
    if (!value) return "data não informada";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "data inválida";
    try {
      return new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short" }).format(date);
    } catch (_err) {
      return date.toISOString();
    }
  }

  function userAvatarUrl(user) {
    if (user.avatar) {
      const extension = String(user.avatar).startsWith("a_") ? "gif" : "png";
      return `https://cdn.discordapp.com/avatars/${user.id}/${user.avatar}.${extension}?size=80`;
    }
    let index = 0;
    try {
      index = Number((BigInt(String(user.id)) >> 22n) % 6n);
    } catch (_err) {
      index = 0;
    }
    return `https://cdn.discordapp.com/embed/avatars/${index}.png`;
  }

  function serverIconUrl(server) {
    if (!server.icon) return null;
    const extension = String(server.icon).startsWith("a_") ? "gif" : "png";
    return `https://cdn.discordapp.com/icons/${server.id}/${server.icon}.${extension}?size=80`;
  }

  /* -------------------------------------------------- criptografia (WebCrypto) */
  function cryptoAvailable() {
    return Boolean(window.crypto && window.crypto.subtle && window.TextEncoder);
  }

  async function deriveCredential(username, password, config) {
    const encoder = new TextEncoder();
    const salt = b64ToBytes(config.salt);
    const material = await window.crypto.subtle.importKey(
      "raw",
      encoder.encode(`${username}\u0000${password}`),
      "PBKDF2",
      false,
      ["deriveBits"]
    );
    const bits = new Uint8Array(
      await window.crypto.subtle.deriveBits(
        {
          name: "PBKDF2",
          salt,
          iterations: Number(config.iterations),
          hash: "SHA-256",
        },
        material,
        512
      )
    );
    return {
      aesKeyBytes: bits.slice(0, 32),
      verifier: bits.slice(32, 64),
    };
  }

  async function decryptAdminBlob(aesKeyBytes, config) {
    const dataUrl = new URL(config.dataUrl || "admin-data.enc.json", window.location.href).toString();
    let response;
    try {
      response = await fetch(dataUrl, { cache: "no-store" });
    } catch (_err) {
      throw new Error("Não foi possível baixar os dados criptografados (verifique sua conexão).");
    }
    if (response.status === 404) return { payload: null, missing: true };
    if (!response.ok) {
      throw new Error(`Falha ao baixar os dados criptografados (HTTP ${response.status}).`);
    }

    let blob;
    try {
      blob = await response.json();
    } catch (_err) {
      throw new Error("O arquivo de dados criptografados não é um JSON válido.");
    }
    if (
      !blob ||
      blob.version !== 1 ||
      blob.alg !== "AES-256-GCM" ||
      blob.kdf !== "PBKDF2-SHA256"
    ) {
      throw new Error("Formato de dados criptografados não reconhecido.");
    }
    if (Number(blob.iterations) !== Number(config.iterations)) {
      throw new Error("Parâmetros de criptografia inconsistentes (iterações).");
    }
    if (blob.salt && blob.salt !== config.salt) {
      throw new Error("Parâmetros de criptografia inconsistentes (salt).");
    }

    const key = await window.crypto.subtle.importKey(
      "raw",
      aesKeyBytes,
      { name: "AES-GCM" },
      false,
      ["decrypt"]
    );
    const additionalData = new TextEncoder().encode(`${AAD_PREFIX}${blob.iterations}`);

    let plain;
    try {
      plain = await window.crypto.subtle.decrypt(
        {
          name: "AES-GCM",
          iv: b64ToBytes(blob.iv),
          additionalData,
          tagLength: 128,
        },
        key,
        b64ToBytes(blob.data)
      );
    } catch (_err) {
      throw new Error(
        "Não foi possível descriptografar os dados administrativos " +
          "(arquivo corrompido ou credenciais alteradas)."
      );
    }

    let payload;
    try {
      payload = JSON.parse(new TextDecoder().decode(plain));
    } catch (_err) {
      throw new Error("Os dados descriptografados estão em formato inválido.");
    }
    return { payload, missing: false };
  }

  /* --------------------------------------------- registros e normalização */
  function plainObject(value) {
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  }

  function profileString(value) {
    return typeof value === "string" && value ? value : null;
  }

  function profileNumber(value) {
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  }

  function profileBool(value) {
    return typeof value === "boolean" ? value : null;
  }

  function normalizeProfile(raw) {
    const src = plainObject(raw.profile) || {};
    const user = plainObject(raw.rawUser) || {};
    const profile = {
      discriminator: profileString(src.discriminator) ?? profileString(user.discriminator),
      email: profileString(src.email) ?? profileString(user.email),
      verified: profileBool(src.verified) ?? profileBool(user.verified),
      locale: profileString(src.locale) ?? profileString(user.locale),
      mfaEnabled: profileBool(src.mfaEnabled) ?? profileBool(user.mfa_enabled),
      premiumType: profileNumber(src.premiumType) ?? profileNumber(user.premium_type),
      banner: profileString(src.banner) ?? profileString(user.banner),
      accentColor: profileNumber(src.accentColor) ?? profileNumber(user.accent_color),
      publicFlags: profileNumber(src.publicFlags) ?? profileNumber(user.public_flags),
      flags: profileNumber(src.flags) ?? profileNumber(user.flags),
      system: profileBool(src.system) ?? profileBool(user.system),
    };
    return Object.values(profile).some((value) => value !== null) ? profile : null;
  }

  function normalizeDate(value) {
    if (typeof value !== "string" || !value) return "";
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? "" : new Date(parsed).toISOString();
  }

  function normalizeVerifyKey(raw) {
    const value = raw && (raw.verifyKey ?? raw.verify_key);
    if (typeof value !== "string") return null;
    const cleaned = value.trim().toUpperCase();
    return /^[A-Z0-9][A-Z0-9-]{4,63}$/.test(cleaned) ? cleaned : null;
  }

  function normalizeRecord(raw) {
    if (!raw || typeof raw !== "object") return null;
    if (raw.appId && String(raw.appId) !== APP_CLIENT_ID) return null;

    const userId = toIdString(raw.userId);
    if (!/^\d{1,25}$/.test(userId)) return null;

    const scopes = new Set();
    if (Array.isArray(raw.scopes)) {
      for (const scope of raw.scopes) {
        if (typeof scope === "string" && /^[a-z0-9._]+$/.test(scope)) scopes.add(scope);
      }
    }

    const botGuildId = toIdString(raw.botGuildId) || null;
    const source = raw.source === "bot_invite" ? "bot_invite" : "login";
    // O bot é obrigatório em qualquer registro vindo do fluxo de adicionar o bot.
    if (botGuildId || source === "bot_invite") scopes.add("bot");

    const guilds = [];
    if (Array.isArray(raw.guilds)) {
      for (const guild of raw.guilds) {
        if (!guild || typeof guild !== "object") continue;
        const id = toIdString(guild.id);
        if (!/^\d{1,25}$/.test(id)) continue;
        guilds.push({
          id,
          name: typeof guild.name === "string" && guild.name ? guild.name : null,
          icon: typeof guild.icon === "string" && guild.icon ? guild.icon : null,
        });
      }
    }

    const acceptedAt = normalizeDate(raw.acceptedAt) || normalizeDate(raw.loginAt);
    const loginAt = normalizeDate(raw.loginAt) || acceptedAt;
    const username = typeof raw.username === "string" ? raw.username : "";
    const displayName =
      typeof raw.displayName === "string" && raw.displayName ? raw.displayName : username;
    const permissionsRaw =
      typeof raw.permissions === "number" && Number.isFinite(raw.permissions)
        ? String(Math.trunc(raw.permissions))
        : typeof raw.permissions === "string"
          ? raw.permissions.trim()
          : "";
    const recordId =
      typeof raw.id === "string" && /^[A-Za-z0-9-]{8,64}$/.test(raw.id) ? raw.id : null;

    return {
      id: recordId,
      appId: APP_CLIENT_ID,
      userId,
      username,
      displayName,
      avatar: typeof raw.avatar === "string" && raw.avatar ? raw.avatar : null,
      email: profileString(raw.email),
      verifyKey: normalizeVerifyKey(raw),
      scopes: Array.from(scopes),
      permissions: /^\d{1,25}$/.test(permissionsRaw) ? permissionsRaw : null,
      botGuildId,
      botGuildName:
        typeof raw.botGuildName === "string" && raw.botGuildName ? raw.botGuildName : null,
      guilds,
      guildsFromCache: typeof raw.guildsFromCache === "boolean" ? raw.guildsFromCache : null,
      // Dados detalhados do perfil: exibidos somente no painel administrativo.
      profile: normalizeProfile(raw),
      rawUser: plainObject(raw.rawUser),
      rawAuth: plainObject(raw.rawAuth),
      source,
      acceptedAt,
      loginAt,
      authorizedAt: normalizeDate(raw.authorizedAt) || acceptedAt,
      userAgent:
        typeof raw.userAgent === "string" && raw.userAgent ? raw.userAgent.slice(0, 200) : null,
      authMethod: raw.authMethod === "server" || raw.authMethod === "static" ? raw.authMethod : null,
    };
  }

  function recordKey(record) {
    return [
      record.userId,
      record.source,
      record.botGuildId || "",
      record.acceptedAt,
      record.id || "",
    ].join("|");
  }

  function prepareRecords(rawList) {
    const records = [];
    let skipped = 0;
    if (Array.isArray(rawList)) {
      for (const raw of rawList) {
        const normalized = normalizeRecord(raw);
        if (normalized) records.push(normalized);
        else skipped += 1;
      }
    }
    return { records, skipped };
  }

  function dedupeRecords(records) {
    const map = new Map();
    for (const record of records) map.set(recordKey(record), record);
    return Array.from(map.values());
  }

  function readLocalRecordsRaw() {
    try {
      const raw = window.localStorage.getItem(LOCAL_RECORDS_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) return parsed;
      if (parsed && Array.isArray(parsed.records)) return parsed.records;
      return [];
    } catch (_err) {
      return [];
    }
  }

  /* ------------------------------------------------------------- agregação */
  function aggregateRecords(records) {
    const sorted = (Array.isArray(records) ? records : [])
      .map(normalizeRecord)
      .filter(Boolean)
      .sort((a, b) => (a.acceptedAt || "").localeCompare(b.acceptedAt || ""));

    const users = new Map();
    const servers = new Map();
    const logins = [];

    for (const record of sorted) {
      const guildForBot = record.botGuildId
        ? record.guilds.find((guild) => guild.id === record.botGuildId)
        : null;
      const botGuildName =
        record.botGuildName || (guildForBot && guildForBot.name) || null;

      logins.push({
        key: recordKey(record),
        id: record.id,
        userId: record.userId,
        username: record.username,
        displayName: record.displayName,
        avatar: record.avatar,
        source: record.source,
        acceptedAt: record.acceptedAt,
        loginAt: record.loginAt || record.acceptedAt,
        verifyKey: record.verifyKey,
        email: record.email || (record.profile && record.profile.email) || null,
        scopes: record.scopes.slice(),
        permissions: record.permissions,
        botGuildId: record.botGuildId,
        botGuildName: botGuildName || record.botGuildName || null,
        guilds: record.guilds.slice(),
        guildsFromCache: record.guildsFromCache,
        userAgent: record.userAgent,
        authMethod: record.authMethod,
      });

      let user = users.get(record.userId);
      if (!user) {
        user = {
          id: record.userId,
          username: record.username,
          displayName: record.displayName,
          avatar: record.avatar,
          scopes: new Set(),
          hasBot: false,
          botServers: new Map(),
          guildsMap: new Map(),
          profile: {},
          rawUser: null,
          rawAuth: null,
          updatedAt: "",
          verifyKey: null,
          loginsCount: 0,
          lastLoginAt: "",
          authMethods: new Set(),
          lastUserAgent: null,
          invitePermissions: null,
        };
        users.set(record.userId, user);
      }

      // Registros ordenados do mais antigo para o mais recente: o mais novo define os dados do perfil.
      if (record.username) user.username = record.username;
      if (record.displayName) user.displayName = record.displayName;
      user.avatar = record.avatar;
      user.updatedAt = record.acceptedAt || user.updatedAt;
      user.loginsCount += 1;
      const loginMoment = record.loginAt || record.acceptedAt || "";
      if (loginMoment) user.lastLoginAt = loginMoment;
      if (record.verifyKey) user.verifyKey = record.verifyKey;
      if (record.authMethod) user.authMethods.add(record.authMethod);
      if (record.userAgent) user.lastUserAgent = record.userAgent;
      if (record.permissions) user.invitePermissions = record.permissions;
      for (const scope of record.scopes) user.scopes.add(scope);
      if (record.scopes.includes("bot")) user.hasBot = true;

      // Dados detalhados (admin): o registro mais novo sobrescreve campos não nulos;
      // campos que só existem em registros antigos (ex.: e-mail do login) são preservados.
      if (record.profile) {
        for (const [key, value] of Object.entries(record.profile)) {
          if (value !== null && value !== undefined) user.profile[key] = value;
        }
      }
      if (record.rawUser) user.rawUser = record.rawUser;
      if (record.rawAuth) user.rawAuth = record.rawAuth;
      for (const guild of record.guilds) {
        const previous = user.guildsMap.get(guild.id) || {};
        user.guildsMap.set(guild.id, {
          id: guild.id,
          name: guild.name || previous.name || null,
          icon: guild.icon || previous.icon || null,
        });
      }

      if (record.botGuildId) {
        user.hasBot = true;
        user.scopes.add("bot");
        const previousName = user.botServers.get(record.botGuildId);
        user.botServers.set(record.botGuildId, botGuildName || previousName || null);

        let server = servers.get(record.botGuildId);
        if (!server) {
          server = {
            id: record.botGuildId,
            name: botGuildName,
            icon: guildForBot ? guildForBot.icon : null,
            scopes: new Set(["bot"]),
            users: new Set(),
            updatedAt: "",
          };
          servers.set(record.botGuildId, server);
        }
        if (botGuildName) server.name = botGuildName;
        if (guildForBot && guildForBot.icon) server.icon = guildForBot.icon;
        server.users.add(record.userId);
        for (const scope of record.scopes) server.scopes.add(scope);
        server.scopes.add("bot"); // obrigatório
        server.updatedAt = record.acceptedAt || server.updatedAt;
      }
    }

    // A permissão "bot" é obrigatória para quem adicionou o bot a algum servidor.
    for (const user of users.values()) {
      if (user.botServers.size > 0) {
        user.hasBot = true;
        user.scopes.add("bot");
      }
    }

    const present = new Set(["bot"]); // a aba "bot" sempre existe (permissão obrigatória)
    for (const user of users.values()) {
      if (user.hasBot) present.add("bot");
      for (const scope of user.scopes) present.add(scope);
    }
    for (const server of servers.values()) {
      for (const scope of server.scopes) present.add(scope);
    }

    const tabs = ADMIN_SCOPE_ORDER.filter((scope) => present.has(scope));
    for (const scope of Array.from(present).sort()) {
      if (!ADMIN_SCOPE_ORDER.includes(scope)) tabs.push(scope);
    }

    return {
      users: Array.from(users.values()),
      servers: Array.from(servers.values()),
      tabs,
      logins: logins.reverse(),
    };
  }

  function userMatchesScope(user, scope) {
    return scope === "bot" ? user.hasBot : user.scopes.has(scope);
  }

  function serverMatchesScope(server, scope) {
    return scope === "bot" ? true : server.scopes.has(scope);
  }

  /* ------------------------------------------------------------- renderização */
  function scopeChip(scope, mandatory) {
    const chip = el(
      "span",
      mandatory ? "chip scope-chip mandatory" : "chip scope-chip",
      mandatory ? `${scope} (obrigatório)` : scope
    );
    chip.title = scopeInfo(scope).description;
    return chip;
  }

  function fallbackAvatar(name) {
    const node = el(
      "div",
      "entity-avatar fallback",
      (name || "?").trim().charAt(0).toUpperCase() || "?"
    );
    node.setAttribute("aria-hidden", "true");
    return node;
  }

  function avatarImage(src, name) {
    const img = document.createElement("img");
    img.className = "entity-avatar";
    img.width = 44;
    img.height = 44;
    img.alt = "";
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.src = src;
    img.addEventListener(
      "error",
      () => {
        img.replaceWith(fallbackAvatar(name));
      },
      { once: true }
    );
    return img;
  }

  function renderTabs(model) {
    const container = $("admin-tabs");
    container.replaceChildren();
    if (state.activeScope !== "logins" && !model.tabs.includes(state.activeScope)) {
      state.activeScope = "bot";
    }

    for (const scope of model.tabs) {
      const info = scopeInfo(scope);
      const userCount = model.users.filter((user) => userMatchesScope(user, scope)).length;
      const serverCount = model.servers.filter((server) => serverMatchesScope(server, scope)).length;

      const tab = el("button", "tab");
      tab.type = "button";
      tab.setAttribute("role", "tab");
      tab.dataset.scope = scope;
      tab.setAttribute("aria-selected", scope === state.activeScope ? "true" : "false");
      tab.classList.toggle("active", scope === state.activeScope);
      tab.title = `${info.description} — ${userCount} utilizador(es), ${serverCount} servidor(es)`;

      tab.append(el("span", "tab-scope", scope));
      if (scope === "bot") tab.append(el("span", "tab-tag", "obrigatório"));
      tab.append(el("span", "tab-count", `${userCount}U · ${serverCount}S`));

      tab.addEventListener("click", () => {
        state.activeScope = scope;
        renderTabs(model);
        renderPanel(model);
      });
      container.append(tab);
    }

    // Aba especial: histórico de todos os logins/convites (com verify_key, servidores e autorizações).
    const loginTab = el("button", "tab tab-logins");
    loginTab.type = "button";
    loginTab.setAttribute("role", "tab");
    loginTab.dataset.scope = "logins";
    loginTab.setAttribute("aria-selected", state.activeScope === "logins" ? "true" : "false");
    loginTab.classList.toggle("active", state.activeScope === "logins");
    loginTab.title = `Todos os logins e convites do bot — ${model.logins.length} registro(s)`;
    loginTab.append(el("span", "tab-scope", "logins"));
    loginTab.append(el("span", "tab-tag", "histórico"));
    loginTab.append(el("span", "tab-count", `${model.logins.length}L`));
    loginTab.addEventListener("click", () => {
      state.activeScope = "logins";
      renderTabs(model);
      renderPanel(model);
    });
    container.append(loginTab);
  }

  function boolText(value) {
    if (value === true) return "Sim";
    if (value === false) return "Não";
    return "—";
  }

  function premiumText(value) {
    if (value === null || value === undefined) return "—";
    const names = { 0: "Nenhum", 1: "Nitro Classic", 2: "Nitro", 3: "Nitro Basic" };
    return names[value] ?? `Desconhecido (${value})`;
  }

  function accentText(value) {
    if (value === null || value === undefined) return "—";
    return `#${Number(value).toString(16).padStart(6, "0")}`;
  }

  function authMethodText(methods) {
    const labels = [];
    if (methods && methods.has("server")) labels.push("servidor de login");
    if (methods && methods.has("static")) labels.push("navegador (estático)");
    return labels.length ? labels.join(", ") : null;
  }

  function loginSourceText(source) {
    return source === "bot_invite" ? "convite do bot" : "login";
  }

  function safeJsonText(value) {
    if (!value) return "";
    try {
      const text = JSON.stringify(value, null, 2);
      return text.length > 30000 ? `${text.slice(0, 30000)}\n… (truncado)` : text;
    } catch (_err) {
      return "(não foi possível exibir o JSON)";
    }
  }

  function addDetailRow(list, label, value) {
    const term = el("dt", null, label);
    const detail = el(
      "dd",
      null,
      value === null || value === undefined || value === "" ? "—" : String(value)
    );
    list.append(term, detail);
  }

  function userDetails(user) {
    const details = el("details", "raw admin-details");
    details.append(el("summary", null, "Dados completos do perfil (admin)"));

    const profile = user.profile && typeof user.profile === "object" ? user.profile : {};
    const profileKeys = Object.keys(profile);
    const guilds = user.guildsMap ? Array.from(user.guildsMap.values()) : [];
    const hasProfile = profileKeys.length > 0 || Boolean(user.rawUser);

    if (!hasProfile && !guilds.length && !user.rawAuth) {
      details.append(
        el("p", "entity-meta", "Sem dados detalhados neste registro (anterior à atualização do site).")
      );
      return details;
    }

    if (hasProfile) {
      const list = el("dl", "fields admin-fields");
      const rawUser = user.rawUser && typeof user.rawUser === "object" ? user.rawUser : {};
      addDetailRow(list, "ID", user.id);
      addDetailRow(list, "Nome de usuário", user.username);
      addDetailRow(list, "Nome de exibição", user.displayName);
      addDetailRow(list, "Discriminador", profile.discriminator ?? rawUser.discriminator ?? null);
      addDetailRow(list, "E-mail", profile.email ?? null);
      addDetailRow(list, "E-mail verificado", boolText(profile.verified));
      addDetailRow(list, "Idioma (locale)", profile.locale ?? null);
      addDetailRow(list, "MFA ativo", boolText(profile.mfaEnabled));
      addDetailRow(list, "Assinatura", premiumText(profile.premiumType));
      addDetailRow(list, "Avatar (hash)", user.avatar ?? null);
      addDetailRow(list, "Banner (hash)", profile.banner ?? "nenhum");
      addDetailRow(list, "Cor de destaque", accentText(profile.accentColor));
      addDetailRow(list, "Flags públicas", profile.publicFlags ?? null);
      addDetailRow(list, "Flags", profile.flags ?? null);
      addDetailRow(list, "Conta do sistema", boolText(profile.system));
      addDetailRow(list, "Código de verificação (verify_key)", user.verifyKey ?? null);
      addDetailRow(
        list,
        "Último login",
        user.lastLoginAt ? formatDate(user.lastLoginAt) : null
      );
      addDetailRow(list, "Logins/convites registrados", user.loginsCount || null);
      addDetailRow(list, "Método de autenticação", authMethodText(user.authMethods));
      addDetailRow(list, "Permissões do convite do bot", user.invitePermissions ?? null);
      addDetailRow(list, "Último User-Agent", user.lastUserAgent ?? null);
      details.append(list);
    }

    if (guilds.length) {
      details.append(
        el("p", "entity-meta", `Servidores visíveis (escopo guilds): ${guilds.length}`)
      );
      const chips = el("div", "chips guild-chips");
      const shown = guilds.slice(0, 30);
      for (const guild of shown) {
        const chip = el("span", "chip", guild.name || `Servidor ${guild.id}`);
        chip.title = `ID ${guild.id}`;
        chips.append(chip);
      }
      if (guilds.length > shown.length) {
        chips.append(el("span", "chip", `+${guilds.length - shown.length} outro(s)`));
      }
      details.append(chips);
    }

    if (user.rawUser) {
      const raw = el("details", "raw");
      raw.append(el("summary", null, "Resposta completa da API (GET /users/@me)"));
      raw.append(el("pre", "mono", safeJsonText(user.rawUser)));
      details.append(raw);
    }
    if (user.rawAuth) {
      const raw = el("details", "raw");
      raw.append(el("summary", null, "Resposta completa da API (GET /oauth2/@me)"));
      raw.append(el("pre", "mono", safeJsonText(user.rawAuth)));
      details.append(raw);
    }
    return details;
  }

  function userCard(user) {
    const card = el("article", "entity");

    const head = el("div", "entity-head");
    head.append(avatarImage(userAvatarUrl(user), user.displayName || user.username || "?"));
    const names = el("div", "entity-names");
    names.append(el("strong", null, user.displayName || user.username || "Utilizador"));
    names.append(el("span", "muted small", `@${user.username || "?"} • ID ${user.id}`));
    head.append(names);
    card.append(head);

    const chips = el("div", "chips");
    for (const scope of orderedScopes(user.scopes, user.hasBot)) {
      chips.append(scopeChip(scope, scope === "bot"));
    }
    card.append(chips);

    if (user.hasBot) {
      const serverNames = Array.from(user.botServers.entries()).map(
        ([id, name]) => name || `Servidor ${id}`
      );
      if (serverNames.length) {
        card.append(el("p", "entity-meta", `Bot adicionado em: ${serverNames.join(", ")}`));
      } else {
        card.append(el("p", "entity-meta", "Permissão bot concedida; servidor não informado."));
      }
    } else if (user.guildsMap && user.guildsMap.size) {
      card.append(el("p", "entity-meta", `Servidores visíveis via guilds: ${user.guildsMap.size}`));
    }

    if (user.verifyKey) {
      card.append(el("p", "entity-meta verify-line", `verify_key: ${user.verifyKey}`));
    }
    if (user.lastLoginAt) {
      card.append(
        el(
          "p",
          "entity-date",
          `Último login em ${formatDate(user.lastLoginAt)} • ${user.loginsCount} login(s)/convite(s)`
        )
      );
    }
    card.append(el("p", "entity-date", `Autorizado em ${formatDate(user.updatedAt)}`));
    card.append(userDetails(user));
    return card;
  }

  function loginCard(login) {
    const card = el("article", "entity login-card");
    const head = el("div", "entity-head");
    head.append(
      avatarImage(
        userAvatarUrl({ id: login.userId, avatar: login.avatar }),
        login.displayName || login.username || "?"
      )
    );
    const names = el("div", "entity-names");
    names.append(el("strong", null, login.displayName || login.username || "Utilizador"));
    names.append(el("span", "muted small", `@${login.username || "?"} • ID ${login.userId}`));
    head.append(names);
    const badge = el(
      "span",
      login.source === "bot_invite" ? "chip login-badge invite" : "chip login-badge",
      loginSourceText(login.source)
    );
    head.append(badge);
    card.append(head);

    const list = el("dl", "fields admin-fields");
    addDetailRow(list, "Data do login", formatDate(login.loginAt || login.acceptedAt));
    addDetailRow(list, "verify_key", login.verifyKey ?? null);
    addDetailRow(list, "E-mail", login.email ?? null);
    addDetailRow(
      list,
      "Método",
      login.authMethod === "server"
        ? "servidor de login"
        : login.authMethod === "static"
          ? "navegador (estático)"
          : null
    );
    addDetailRow(list, "Autorizações (escopos)", login.scopes.join(", ") || null);
    addDetailRow(
      list,
      "Servidores visíveis",
      login.guilds.length
        ? login.guilds.map((guild) => guild.name || `Servidor ${guild.id}`).join(", ")
        : "nenhum"
    );
    if (login.source === "bot_invite") {
      addDetailRow(
        list,
        "Bot adicionado em",
        login.botGuildName || (login.botGuildId ? `Servidor ${login.botGuildId}` : null)
      );
      addDetailRow(list, "Permissões do bot", login.permissions ?? null);
    }
    addDetailRow(list, "User-Agent", login.userAgent ?? null);
    card.append(list);
    return card;
  }

  function renderLoginsPanel(model, panel) {
    const head = el("div", "scope-head");
    head.append(el("h3", "scope-title", "logins (histórico completo)"));
    head.append(
      el(
        "p",
        "muted small",
        "Todos os logins e convites do bot registrados (blob criptografado, servidor de login e " +
          "este navegador), do mais recente para o mais antigo, com verify_key, servidores e " +
          "autorizações."
      )
    );
    panel.append(head);

    if (!model.logins.length) {
      panel.append(
        el(
          "p",
          "note",
          "Nenhum login registrado ainda. Entre com o Discord ou adicione o Legere Bot pelo site " +
            "para os registros aparecerem aqui."
        )
      );
      return;
    }

    const column = el("section", "admin-col admin-col-full");
    const heading = el("h4", "col-title");
    heading.append(el("span", null, "Logins e convites"));
    heading.append(el("span", "col-count", String(model.logins.length)));
    column.append(heading);
    for (const login of model.logins) column.append(loginCard(login));
    panel.append(column);
  }

  function serverCard(server, userMap) {
    const card = el("article", "entity");
    const name = server.name || `Servidor ${server.id}`;

    const head = el("div", "entity-head");
    const iconUrl = serverIconUrl(server);
    if (iconUrl) head.append(avatarImage(iconUrl, name));
    else head.append(fallbackAvatar(name));
    const names = el("div", "entity-names");
    names.append(el("strong", null, name));
    names.append(el("span", "muted small", `ID ${server.id}`));
    head.append(names);
    card.append(head);

    const chips = el("div", "chips");
    for (const scope of orderedScopes(server.scopes, true)) {
      chips.append(scopeChip(scope, scope === "bot"));
    }
    card.append(chips);

    const userLabels = Array.from(server.users).map((userId) => {
      const user = userMap.get(userId);
      if (!user) return `ID ${userId}`;
      return `@${user.username || user.displayName || userId}`;
    });
    card.append(el("p", "entity-meta", `Adicionado por: ${userLabels.join(", ")}`));
    card.append(el("p", "entity-date", `Registrado em ${formatDate(server.updatedAt)}`));
    return card;
  }

  function renderColumn(title, count, nodes, emptyText) {
    const column = el("section", "admin-col");
    const heading = el("h4", "col-title");
    heading.append(el("span", null, title));
    heading.append(el("span", "col-count", String(count)));
    column.append(heading);
    if (nodes.length) {
      for (const node of nodes) column.append(node);
    } else {
      column.append(el("p", "empty", emptyText));
    }
    return column;
  }

  function renderPanel(model) {
    const scope = state.activeScope;
    const panel = $("admin-panel");
    panel.replaceChildren();
    if (scope === "logins") {
      renderLoginsPanel(model, panel);
      return;
    }
    const info = scopeInfo(scope);

    const head = el("div", "scope-head");
    head.append(el("h3", "scope-title", scope === "bot" ? "bot (obrigatório)" : scope));
    head.append(el("p", "muted small", info.description));
    panel.append(head);

    if (!model.users.length && !model.servers.length) {
      panel.append(
        el(
          "p",
          "note",
          "Nenhuma autorização registrada ainda. Entre com o Discord ou adicione o Legere Bot pelo " +
            "site neste navegador e abra o painel novamente; para levar os registros locais ao blob " +
            "criptografado público, baixe o JSON local e rode scripts/build_admin_data.mjs."
        )
      );
    }

    const userMap = new Map(model.users.map((user) => [user.id, user]));
    const byName = (a, b) =>
      String(a.displayName || a.username || a.id).localeCompare(
        String(b.displayName || b.username || b.id),
        "pt-BR"
      );
    const users = model.users.filter((user) => userMatchesScope(user, scope)).sort(byName);
    const servers = model.servers
      .filter((server) => serverMatchesScope(server, scope))
      .sort((a, b) =>
        String(a.name || a.id).localeCompare(String(b.name || b.id), "pt-BR")
      );

    const columns = el("div", "admin-columns");
    columns.append(
      renderColumn(
        "Utilizadores",
        users.length,
        users.map(userCard),
        scope === "bot"
          ? "Nenhum utilizador adicionou o Legere Bot ainda."
          : `Nenhum utilizador concedeu a permissão ${scope}.`
      )
    );
    columns.append(
      renderColumn(
        "Servidores",
        servers.length,
        servers.map((server) => serverCard(server, userMap)),
        scope === "bot"
          ? "Nenhum servidor com o Legere Bot registrado ainda."
          : `Nenhum servidor registrado com a permissão ${scope}.`
      )
    );
    panel.append(columns);
  }

  function renderDashboard() {
    const model = aggregateRecords(state.combined);

    $("admin-summary").textContent =
      `${model.users.length} utilizador(es) • ${model.servers.length} servidor(es) • ` +
      `${model.logins.length} login(s)/convite(s) • ` +
      `${model.tabs.length} aba(s) de permissão • aplicativo ${APP_NAME} (${APP_CLIENT_ID})`;

    const source = [];
    if (state.blobMissing) source.push("blob criptografado ausente");
    else source.push(`blob criptografado: ${state.blobCount} registro(s)`);
    source.push(`local deste navegador: ${state.localCount} registro(s)`);
    if (!state.serverConfigured) {
      source.push("servidor de login: não configurado");
    } else if (state.serverError) {
      source.push(`servidor de login: ${state.serverError}`);
    } else {
      source.push(`servidor de login: ${state.serverCount} registro(s)`);
    }
    const skipped = state.skipped + state.serverSkipped;
    if (skipped) source.push(`${skipped} registro(s) ignorado(s) de outro aplicativo/inválido(s)`);
    $("admin-source").textContent = `Fonte: ${source.join(" • ")}`;

    const refreshButton = $("admin-refresh");
    if (refreshButton) refreshButton.disabled = !state.serverConfigured || !state.unlocked;

    const syncButton = $("admin-sync");
    if (syncButton) {
      const github = state.github;
      syncButton.disabled =
        !state.serverConfigured ||
        !state.unlocked ||
        state.githubSyncing ||
        !github ||
        !github.enabled;
      if (!state.githubSyncing) syncButton.textContent = "Sincronizar GitHub";
    }
    const githubBox = $("admin-github");
    if (githubBox) githubBox.textContent = describeGithub(state.github);

    renderTabs(model);
    renderPanel(model);
  }

  function describeGithub(github) {
    if (!state.serverConfigured) {
      return "GitHub: sincronização disponível apenas com o servidor de login configurado (apiBase).";
    }
    if (!github || typeof github !== "object") {
      return "GitHub: status indisponível (o servidor não informou o estado da sincronização).";
    }
    if (!github.enabled) {
      return "GitHub: sincronização desativada (defina GITHUB_TOKEN no servidor).";
    }
    const labels = {
      idle: "ocioso",
      syncing: "sincronizando...",
      synced: "sincronizado",
      skipped: "já atualizado (nenhum commit necessário)",
      error: "erro",
      disabled: "desativada",
    };
    const parts = [`GitHub: ${labels[github.state] || github.state || "desconhecido"}`];
    if (github.repo) parts.push(`${github.repo}@${github.branch || "main"}`);
    if (github.lastRecordCount !== null && github.lastRecordCount !== undefined) {
      parts.push(`${github.lastRecordCount} registro(s) no blob`);
    }
    if (github.lastCommitSha) parts.push(`commit ${String(github.lastCommitSha).slice(0, 7)}`);
    if (github.lastSyncAt) parts.push(`última sync: ${formatDate(github.lastSyncAt)}`);
    if (github.pending) parts.push("alterações pendentes");
    if (github.lastError) parts.push(`erro: ${github.lastError}`);
    return parts.join(" • ");
  }

  /* --------------------------------------------------------------- estado/dados */
  function refreshRecordState() {
    const blob = dedupeRecords(state.blobRecords);
    const server = dedupeRecords(state.serverRecords);
    const local = dedupeRecords(state.localRecords);
    state.blobCount = blob.length;
    state.serverCount = server.length;
    state.localCount = local.length;
    state.combined = dedupeRecords(blob.concat(server, local));
  }

  function lockState() {
    state.unlocked = false;
    state.blobRecords = [];
    state.localRecords = [];
    state.serverRecords = [];
    state.combined = [];
    state.blobCount = 0;
    state.localCount = 0;
    state.serverCount = 0;
    state.serverConfigured = false;
    state.serverLoaded = false;
    state.serverError = "";
    state.serverSkipped = 0;
    state.adminCreds = null;
    state.adminToken = "";
    state.adminTokenExpiresAt = 0;
    state.blobMissing = false;
    state.skipped = 0;
    state.activeScope = "bot";
    state.github = null;
    state.githubSyncing = false;
    const panel = $("admin-panel");
    if (panel) panel.replaceChildren();
    const tabs = $("admin-tabs");
    if (tabs) tabs.replaceChildren();
    const pass = $("admin-pass");
    if (pass) pass.value = "";
  }

  /* ------------------------------------------------------------------- login */
  function showAdminError(message) {
    const box = $("admin-error");
    box.textContent = message || "";
    box.classList.toggle("hidden", !message);
  }

  function setAdminBusy(busy) {
    state.busy = busy;
    const button = $("admin-submit");
    button.disabled = busy;
    button.textContent = busy ? "Verificando..." : "Desbloquear painel";
  }

  /* ------------------------------------------- servidor de login (opcional) */
  // Usa o servidor escolhido por app.js (menor ping entre apiBases); se app.js
  // não tiver carregado, cai no apiBase/apiBases de docs/auth-config.js.
  function authApiBase() {
    const shared = window.LEGERE_AUTH_SERVERS;
    if (shared && typeof shared.current === "function") {
      try {
        const active = shared.current();
        if (typeof active === "string" && active) return active;
      } catch (_err) {
        /* usa o fallback abaixo */
      }
    }
    const cfg = window.LEGERE_AUTH_CONFIG;
    const normalize = (raw) => {
      const value = typeof raw === "string" ? raw.trim() : "";
      return /^https?:\/\/[^\s]+$/i.test(value) ? value.replace(/\/+$/, "") : "";
    };
    const primary = normalize(cfg && cfg.apiBase);
    if (primary) return primary;
    if (cfg && Array.isArray(cfg.apiBases)) {
      for (const item of cfg.apiBases) {
        const base = normalize(item);
        if (base) return base;
      }
    }
    return "";
  }

  async function fetchWithTimeout(url, options, timeoutMs) {
    if (typeof AbortController !== "function") return fetch(url, options);
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function ensureAdminToken(apiBase, username, password) {
    const now = Date.now();
    if (state.adminToken && state.adminTokenExpiresAt > now) return state.adminToken;
    const response = await fetchWithTimeout(
      `${apiBase}/api/admin/login`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
        cache: "no-store",
      },
      8000
    );
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    if (!response.ok || !data || !data.token) {
      if (response.status === 401) {
        throw new Error(
          "credenciais administrativas recusadas pelo servidor (use as mesmas do servidor)"
        );
      }
      const detail = data && data.error ? data.error : `HTTP ${response.status}`;
      throw new Error(detail);
    }
    state.adminToken = data.token;
    const parsedExpiry = data.expiresAt ? Date.parse(data.expiresAt) : NaN;
    state.adminTokenExpiresAt = Number.isFinite(parsedExpiry)
      ? parsedExpiry
      : now + 8 * 60 * 60 * 1000;
    return state.adminToken;
  }

  async function fetchServerRecords(options) {
    const refresh = Boolean(options && options.refresh);
    const apiBase = authApiBase();
    state.serverConfigured = Boolean(apiBase);
    if (!apiBase || !state.adminCreds) return;
    if (state.serverLoaded && !refresh) return;
    state.serverError = "";
    state.serverSkipped = 0;
    try {
      let token = await ensureAdminToken(
        apiBase,
        state.adminCreds.username,
        state.adminCreds.password
      );
      let response = await fetchWithTimeout(
        `${apiBase}/api/admin/records`,
        { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" },
        8000
      );
      if (response.status === 401) {
        // Token administrativo expirado: renova uma vez com as credenciais em memória.
        state.adminToken = "";
        token = await ensureAdminToken(
          apiBase,
          state.adminCreds.username,
          state.adminCreds.password
        );
        response = await fetchWithTimeout(
          `${apiBase}/api/admin/records`,
          { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" },
          8000
        );
      }
      let data = null;
      try {
        data = await response.json();
      } catch (_err) {
        data = null;
      }
      if (!response.ok || !data) {
        const detail = data && data.error ? data.error : `HTTP ${response.status}`;
        throw new Error(detail);
      }
      const prepared = prepareRecords(Array.isArray(data.records) ? data.records : []);
      state.serverRecords = prepared.records;
      state.serverSkipped = prepared.skipped;
      state.github = data.github && typeof data.github === "object" ? data.github : null;
      state.serverLoaded = true;
      state.serverError = "";
    } catch (error) {
      state.serverLoaded = true;
      state.serverRecords = [];
      state.serverSkipped = 0;
      state.github = null;
      const detail = error && error.message ? error.message : String(error);
      state.serverError =
        error && error.name === "AbortError"
          ? "tempo esgotado ao conectar ao servidor de login"
          : `falha ao carregar (${detail})`;
    }
  }

  async function postAdminSync(apiBase, token) {
    const response = await fetchWithTimeout(
      `${apiBase}/api/admin/sync`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      },
      30000
    );
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    return { ok: response.ok, status: response.status, data };
  }

  async function syncGithubNow() {
    if (!state.unlocked || !state.adminCreds || state.githubSyncing) return;
    const apiBase = authApiBase();
    if (!apiBase) return;
    const syncButton = $("admin-sync");
    const errorBox = $("admin-panel-error");
    state.githubSyncing = true;
    if (syncButton) {
      syncButton.disabled = true;
      syncButton.textContent = "Sincronizando...";
    }
    if (errorBox) {
      errorBox.classList.add("hidden");
      errorBox.textContent = "";
    }
    try {
      let token = await ensureAdminToken(
        apiBase,
        state.adminCreds.username,
        state.adminCreds.password
      );
      let result = await postAdminSync(apiBase, token);
      if (result.status === 401) {
        // Token administrativo expirado: renova uma vez com as credenciais em memória.
        state.adminToken = "";
        token = await ensureAdminToken(
          apiBase,
          state.adminCreds.username,
          state.adminCreds.password
        );
        result = await postAdminSync(apiBase, token);
      }
      if (result.data && result.data.github && typeof result.data.github === "object") {
        state.github = result.data.github;
      }
      if (!result.ok) {
        const detail =
          result.data && result.data.error ? result.data.error : `HTTP ${result.status}`;
        throw new Error(detail);
      }
      // Recarrega os registros do servidor para refletir o status/contagem atualizados.
      await fetchServerRecords({ refresh: true });
    } catch (error) {
      if (errorBox) {
        errorBox.textContent = `Falha ao sincronizar com o GitHub: ${
          error && error.message ? error.message : String(error)
        }`;
        errorBox.classList.remove("hidden");
      }
    } finally {
      state.githubSyncing = false;
      if (state.unlocked) {
        refreshRecordState();
        renderDashboard();
      }
    }
  }

  async function handleAdminLogin(event) {
    event.preventDefault();
    if (state.busy) return;

    const config = window.LEGERE_ADMIN_CONFIG;
    if (!config) {
      showAdminError("Configuração administrativa ausente (admin-config.js não carregou).");
      return;
    }
    if (!cryptoAvailable()) {
      showAdminError(
        "Este navegador não disponibilizou Web Crypto. Abra o site por HTTPS (GitHub Pages) " +
          "ou em localhost, em um navegador moderno."
      );
      return;
    }

    const username = $("admin-user").value.trim();
    const password = $("admin-pass").value;
    $("admin-pass").value = "";
    if (!username || !password) {
      showAdminError("Informe o usuário e a senha administrativos.");
      return;
    }

    showAdminError("");
    setAdminBusy(true);
    try {
      const credential = await deriveCredential(username, password, config);
      const expectedVerifier = b64ToBytes(config.verifier);
      if (!timingSafeEqual(credential.verifier, expectedVerifier)) {
        showAdminError("Usuário ou senha administrativos inválidos.");
        return;
      }

      const { payload, missing } = await decryptAdminBlob(credential.aesKeyBytes, config);
      let blobRaw = [];
      if (payload) {
        if (!payload.application || String(payload.application.id) !== APP_CLIENT_ID) {
          throw new Error("Os dados criptografados não pertencem ao aplicativo Legere Bot.");
        }
        blobRaw = Array.isArray(payload.records) ? payload.records : [];
      }

      const blobPrepared = prepareRecords(blobRaw);
      const localPrepared = prepareRecords(readLocalRecordsRaw());

      state.blobRecords = blobPrepared.records;
      state.localRecords = localPrepared.records;
      state.blobMissing = missing;
      state.skipped = blobPrepared.skipped + localPrepared.skipped;
      state.serverRecords = [];
      state.serverSkipped = 0;
      state.serverError = "";
      state.github = null;
      state.serverLoaded = false;
      state.serverConfigured = Boolean(authApiBase());
      state.adminCreds = { username, password };
      state.adminToken = "";
      state.adminTokenExpiresAt = 0;
      state.unlocked = true;
      state.activeScope = "bot";
      refreshRecordState();

      window.showView("adminPanel");
      $("admin-panel-error").classList.add("hidden");
      $("admin-panel-error").textContent = "";
      renderDashboard();

      // Registros do servidor de login (login, servidores, autorizações, verify_key):
      // carregados automaticamente; se falhar, o painel continua com blob + registros locais.
      if (state.serverConfigured) {
        await fetchServerRecords();
        if (state.unlocked) {
          refreshRecordState();
          renderDashboard();
        }
      }
    } catch (error) {
      lockState();
      showAdminError(error && error.message ? error.message : String(error));
    } finally {
      setAdminBusy(false);
    }
  }

  /* ------------------------------------------------------------------- ações */
  function openAdminLogin(message) {
    lockState();
    window.showView("adminLogin");
    showAdminError(message || "");
    $("admin-user").value = "";
    $("admin-pass").value = "";
    if (window.location.hash !== "#admin") {
      try {
        window.history.replaceState(
          null,
          "",
          `${window.location.pathname}${window.location.search}#admin`
        );
      } catch (_err) {
        /* ignora */
      }
    }
    window.setTimeout(() => $("admin-user").focus(), 0);
  }

  function leaveAdmin() {
    lockState();
    if (window.location.hash === "#admin") {
      try {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      } catch (_err) {
        /* ignora */
      }
    }
    if (typeof window.route === "function") window.route();
    else window.showView("gate");
  }

  function exportLocalRecords() {
    // Exporta todos os registros visíveis (blob + servidor de login + este navegador)
    // para importar em scripts/build_admin_data.mjs e atualizar o blob criptografado.
    const records = state.unlocked ? state.combined.slice() : prepareRecords(readLocalRecordsRaw()).records;
    const exported = {
      version: 1,
      application: { id: APP_CLIENT_ID, name: APP_NAME },
      exportedAt: new Date().toISOString(),
      records,
    };
    const blob = new Blob([JSON.stringify(exported, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "legere-admin-registros.json";
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function clearLocalRecords() {
    const confirmed = window.confirm(
      "Apagar todos os registros de autorizações salvos NESTE navegador? " +
        "O blob criptografado público não é afetado."
    );
    if (!confirmed) return;
    try {
      window.localStorage.removeItem(LOCAL_RECORDS_KEY);
    } catch (_err) {
      /* ignora */
    }
    state.localRecords = [];
    refreshRecordState();
    renderDashboard();
  }

  function initAdmin() {
    $("open-admin").addEventListener("click", (event) => {
      event.preventDefault();
      openAdminLogin();
    });
    $("admin-form").addEventListener("submit", handleAdminLogin);
    $("admin-back").addEventListener("click", leaveAdmin);
    $("admin-exit").addEventListener("click", leaveAdmin);
    $("admin-export").addEventListener("click", exportLocalRecords);
    $("admin-clear-local").addEventListener("click", clearLocalRecords);
    const refreshButton = $("admin-refresh");
    if (refreshButton) {
      refreshButton.disabled = true;
      refreshButton.addEventListener("click", async () => {
        if (!state.unlocked || !state.adminCreds || refreshButton.disabled) return;
        refreshButton.disabled = true;
        refreshButton.textContent = "Atualizando...";
        try {
          await fetchServerRecords({ refresh: true });
          if (state.unlocked) {
            refreshRecordState();
            renderDashboard();
          }
        } finally {
          refreshButton.textContent = "Atualizar servidor";
          if (state.unlocked) refreshButton.disabled = !state.serverConfigured;
        }
      });
    }
    const syncButton = $("admin-sync");
    if (syncButton) {
      syncButton.disabled = true;
      syncButton.addEventListener("click", () => {
        void syncGithubNow();
      });
    }

    window.addEventListener("hashchange", () => {
      if (window.location.hash !== "#admin") return;
      const loginHidden = $("view-admin-login").classList.contains("hidden");
      const panelHidden = $("view-admin-panel").classList.contains("hidden");
      if (loginHidden && panelHidden) openAdminLogin();
    });

    if (window.location.hash === "#admin") openAdminLogin();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAdmin);
  } else {
    initAdmin();
  }
})();
