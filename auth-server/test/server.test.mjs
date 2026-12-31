import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import {
  DEFAULT_CLIENT_ID,
  DISCORD_ISSUER,
  SCOPES_BOT_INVITE,
  SCOPES_LOGIN,
  createAuthServer,
  generateVerifyKey,
  loadConfig,
  parseDotEnv,
} from "../server.mjs";
import {
  ADMIN_CONFIG_PATH,
  ADMIN_DATA_PATH,
  decryptAdminBlob,
  deriveAdminKeys,
  digestRecords,
  encryptAdminPayload,
  normalizeRecordsForBlob,
  parseAdminConfig,
  syncEncryptedBlobToGithub,
} from "../github-sync.mjs";
import { JsonAuthDb } from "../db.mjs";

const SITE = "https://mundumignotum.github.io/ttsbot-free/";
const REDIRECT_URI = "https://auth.example.test/oauth/callback";
const ADMIN_USER = "admin-test";
const ADMIN_PASS = "admin-pass-test";
const VERIFY_KEY_RE = /^LGRE(?:-[0-9A-F]{4}){6}$/;

function baseEnv(overrides = {}) {
  return {
    DISCORD_CLIENT_ID: DEFAULT_CLIENT_ID,
    DISCORD_CLIENT_SECRET: "discord-secret-test",
    DISCORD_REDIRECT_URI: REDIRECT_URI,
    ADMIN_USERNAME: ADMIN_USER,
    ADMIN_PASSWORD: ADMIN_PASS,
    PUBLIC_SITE_URL: SITE,
    ALLOWED_ORIGINS: "https://mundumignotum.github.io,http://localhost:8000",
    ...overrides,
  };
}

function makeDiscordFetch(options = {}) {
  const calls = [];
  const state = {
    user: options.user || {
      id: "1001",
      username: "alice",
      global_name: "Alice",
      discriminator: "0",
      avatar: "a_123",
      email: "alice@example.com",
      verified: true,
      locale: "pt-BR",
      mfa_enabled: false,
      premium_type: 0,
      public_flags: 64,
      flags: 64,
      accent_color: 1146986,
    },
    guilds: options.guilds || [
      { id: "900", name: "Server A", icon: "icon-a", owner: true, permissions: "2147483647" },
      { id: "901", name: "Server B", icon: null, owner: false, permissions: "0" },
      { id: "902", name: "Server C", icon: null, owner: false, permissions: "32" },
    ],
    scopes: options.scopes || ["identify", "email", "guilds", "messages.read"],
    tokenStatus: options.tokenStatus || 200,
  };

  async function fakeFetch(url, init = {}) {
    const target = String(url);
    const method = init.method || "GET";
    calls.push({
      url: target,
      method,
      headers: init.headers || {},
      body: init.body ? String(init.body) : null,
    });
    if (target === "https://discord.com/api/oauth2/token") {
      if (state.tokenStatus !== 200) {
        return {
          ok: false,
          status: state.tokenStatus,
          async json() {
            return { error: "invalid_grant", error_description: "code expirado" };
          },
        };
      }
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            access_token: "discord-access-token",
            token_type: "Bearer",
            expires_in: 3600,
            scope: state.scopes.join(" "),
          };
        },
      };
    }
    if (target === "https://discord.com/api/v10/users/@me") {
      return { ok: true, status: 200, async json() { return state.user; } };
    }
    if (target === "https://discord.com/api/v10/oauth2/@me") {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            application: { id: DEFAULT_CLIENT_ID, name: "Legere Bot" },
            scopes: state.scopes,
            user: state.user,
          };
        },
      };
    }
    if (target === "https://discord.com/api/v10/users/@me/guilds") {
      return { ok: true, status: 200, async json() { return state.guilds; } };
    }
    throw new Error(`URL inesperada no fetch falso: ${target}`);
  }

  return { fakeFetch, calls, state };
}

async function startServer(t, { env, fetchImpl } = {}) {
  const dir = mkdtempSync(join(tmpdir(), "legere-auth-test-"));
  const dbPath = join(dir, "store.json");
  const discord = fetchImpl || makeDiscordFetch();
  const { server, config, db, githubSync } = createAuthServer({
    env: baseEnv(env),
    fetchImpl: discord.fakeFetch || discord,
    dbPath,
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    githubSync.stop();
    await new Promise((resolve) => server.close(resolve));
    rmSync(dir, { recursive: true, force: true });
  });
  return { base, server, config, db, githubSync, dir, dbPath, discord };
}

async function startOAuth(base, params) {
  const query = new URLSearchParams(params).toString();
  const response = await fetch(`${base}/oauth/login?${query}`, { redirect: "manual" });
  const location = response.headers.get("location") || "";
  return { response, location, url: location ? new URL(location) : null };
}

async function finishOAuth(base, state, { iss = DISCORD_ISSUER, code = "code-123", extra = {} } = {}) {
  const params = new URLSearchParams({ code, state, iss, ...extra });
  const response = await fetch(`${base}/oauth/callback?${params.toString()}`, { redirect: "manual" });
  return { response, location: response.headers.get("location") || "" };
}

test("health responde ok sem exigir autenticacao", async (t) => {
  const { base } = await startServer(t);
  const response = await fetch(`${base}/health`);
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.ok, true);
  assert.equal(body.service, "legere-auth");
});

test("generateVerifyKey gera codigo legivel LGRE-XXXX-...", () => {
  const key = generateVerifyKey();
  assert.match(key, VERIFY_KEY_RE);
  assert.notEqual(key, generateVerifyKey());
});

test("fluxo completo de login: state/PKCE/client_secret, registro no banco, handoff e /api/me", async (t) => {
  const { base, discord, dbPath, db } = await startServer(t);

  const start = await startOAuth(base, { flow: "login", return_to: SITE });
  assert.equal(start.response.status, 302);
  assert.equal(`${start.url.origin}${start.url.pathname}`, "https://discord.com/oauth2/authorize");
  const authorize = start.url.searchParams;
  assert.equal(authorize.get("client_id"), DEFAULT_CLIENT_ID);
  assert.equal(authorize.get("response_type"), "code");
  assert.equal(authorize.get("redirect_uri"), REDIRECT_URI);
  assert.equal(authorize.get("scope"), SCOPES_LOGIN);
  assert.equal(authorize.get("code_challenge_method"), "S256");
  assert.match(authorize.get("state"), /^[a-f0-9]{64}$/);
  assert.equal(authorize.get("code_challenge").length, 43);
  assert.equal(authorize.has("client_secret"), false);

  const state = authorize.get("state");
  const pending = db.state.pendingOAuth[state];
  assert.ok(pending && pending.verifier);
  assert.equal(pending.returnTo, SITE);

  const callback = await finishOAuth(base, state, {
    extra: { locale: "pt-BR" },
  });
  assert.equal(callback.response.status, 302);
  const back = new URL(callback.location);
  assert.equal(`${back.origin}${back.pathname}`, SITE);
  assert.equal(back.searchParams.get("auth"), "ok");
  const handoff = back.searchParams.get("handoff");
  assert.ok(handoff && handoff.length >= 40);

  // O token foi trocado no servidor com client_secret + code_verifier (PKCE).
  const tokenCall = discord.calls.find((call) => call.url === "https://discord.com/api/oauth2/token");
  assert.ok(tokenCall);
  const tokenBody = new URLSearchParams(tokenCall.body);
  assert.equal(tokenBody.get("client_id"), DEFAULT_CLIENT_ID);
  assert.equal(tokenBody.get("client_secret"), "discord-secret-test");
  assert.equal(tokenBody.get("grant_type"), "authorization_code");
  assert.equal(tokenBody.get("code"), "code-123");
  assert.equal(tokenBody.get("redirect_uri"), REDIRECT_URI);
  assert.equal(tokenBody.get("code_verifier"), pending.verifier);
  // O state foi consumido e nao pode ser reutilizado.
  assert.equal(db.state.pendingOAuth[state], undefined);

  // Troca do handoff por sessao.
  const exchange = await fetch(`${base}/api/handoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: handoff }),
  });
  assert.equal(exchange.status, 200);
  const session = await exchange.json();
  assert.equal(session.ok, true);
  assert.ok(session.token && session.token.length >= 40);
  assert.equal(session.record.userId, "1001");
  assert.equal(session.record.username, "alice");
  assert.equal(session.record.displayName, "Alice");
  assert.equal(session.record.email, "alice@example.com");
  assert.equal(session.record.source, "login");
  assert.equal(session.record.authMethod, "server");
  assert.equal(session.record.appId, DEFAULT_CLIENT_ID);
  assert.match(session.record.verifyKey, VERIFY_KEY_RE);
  assert.deepEqual(
    [...session.record.scopes].sort(),
    ["email", "guilds", "identify", "messages.read"]
  );
  assert.equal(session.record.guilds.length, 3);
  assert.deepEqual(session.record.guilds.find((g) => g.id === "900"), {
    id: "900",
    name: "Server A",
    icon: "icon-a",
    owner: true,
    permissions: "2147483647",
    manageable: true,
  });
  assert.equal(session.record.guilds.find((g) => g.id === "901").manageable, false);
  assert.deepEqual(
    session.record.manageableGuilds.map((g) => g.id).sort(),
    ["900", "902"]
  );
  assert.equal(session.record.profile.email, "alice@example.com");
  assert.equal(session.record.profile.locale, "pt-BR");
  assert.equal(session.record.rawUser.username, "alice");
  assert.equal(session.record.rawAuth.application.id, DEFAULT_CLIENT_ID);
  assert.ok(session.record.loginAt);
  assert.equal(session.record.acceptedAt, session.record.loginAt);
  assert.equal(typeof session.record.userAgent, "string");
  assert.ok(session.record.userAgent.length <= 200);
  // Nunca grava o token do Discord nem o Client Secret no registro/banco.
  const storedText = readFileSync(dbPath, "utf8");
  assert.equal(storedText.includes("discord-access-token"), false);
  assert.equal(storedText.includes("discord-secret-test"), false);

  // /api/me com a sessao emitida.
  const me = await fetch(`${base}/api/me`, {
    headers: { Authorization: `Bearer ${session.token}` },
  });
  assert.equal(me.status, 200);
  const meBody = await me.json();
  assert.equal(meBody.ok, true);
  assert.equal(meBody.record.id, session.record.id);
  assert.equal(meBody.record.verifyKey, session.record.verifyKey);

  const unauthorized = await fetch(`${base}/api/me`);
  assert.equal(unauthorized.status, 401);

  // Handoff e de uso unico.
  const replay = await fetch(`${base}/api/handoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: handoff }),
  });
  assert.equal(replay.status, 400);

  // Logout invalida a sessao.
  const logout = await fetch(`${base}/api/logout`, {
    method: "POST",
    headers: { Authorization: `Bearer ${session.token}` },
  });
  assert.equal(logout.status, 200);
  const afterLogout = await fetch(`${base}/api/me`, {
    headers: { Authorization: `Bearer ${session.token}` },
  });
  assert.equal(afterLogout.status, 401);

  // Usuario e verify_key ficaram salvos no banco.
  const savedUser = db.getUser("1001");
  assert.equal(savedUser.verifyKey, session.record.verifyKey);
  assert.equal(savedUser.loginCount, 1);
  assert.equal(db.listAuthorizations().length, 1);
});

test("state invalido e reutilizado sao rejeitados sem chamar o Discord", async (t) => {
  const { base, discord, db } = await startServer(t);

  const bad = await finishOAuth(base, "0".repeat(64));
  assert.equal(bad.response.status, 400);
  assert.match(await bad.response.text(), /state inválido/);
  assert.equal(discord.calls.length, 0);

  const start = await startOAuth(base, { flow: "login" });
  const state = start.url.searchParams.get("state");
  const first = await finishOAuth(base, state);
  assert.equal(first.response.status, 302);
  const tokenCallsAfterFirst = discord.calls.filter((c) => c.url.includes("/oauth2/token")).length;
  assert.equal(tokenCallsAfterFirst, 1);

  const replay = await finishOAuth(base, state);
  assert.equal(replay.response.status, 400);
  assert.match(await replay.response.text(), /state inválido/);
  assert.equal(discord.calls.filter((c) => c.url.includes("/oauth2/token")).length, 1);
  assert.equal(db.listAuthorizations().length, 1);
});

test("issuer diferente de https://discord.com e recusado", async (t) => {
  const { base, discord, db } = await startServer(t);
  const start = await startOAuth(base, { flow: "login" });
  const state = start.url.searchParams.get("state");

  const bad = await finishOAuth(base, state, { iss: "https://evil.example" });
  assert.equal(bad.response.status, 400);
  assert.match(await bad.response.text(), /issuer inválido/);
  assert.equal(discord.calls.length, 0);
  // O state foi consumido mesmo com issuer invalido.
  assert.equal(db.state.pendingOAuth[state], undefined);
  assert.equal(db.listAuthorizations().length, 0);
});

test("return_to de outra origem e rejeitado no inicio do login", async (t) => {
  const { base, db } = await startServer(t);
  const start = await startOAuth(base, { flow: "login", return_to: "https://evil.example/phish" });
  assert.equal(start.response.status, 400);
  assert.match(await start.response.text(), /inválido/);
  assert.equal(Object.keys(db.state.pendingOAuth).length, 0);

  const js = await startOAuth(base, { flow: "login", return_to: "javascript:alert(1)" });
  assert.equal(js.response.status, 400);
});

test("falha na troca do code retorna 502 e nao grava autorizacao", async (t) => {
  const discord = makeDiscordFetch({ tokenStatus: 400 });
  const { base, db } = await startServer(t, { fetchImpl: discord });
  const start = await startOAuth(base, { flow: "login" });
  const callback = await finishOAuth(base, start.url.searchParams.get("state"));
  assert.equal(callback.response.status, 502);
  assert.match(await callback.response.text(), /falha ao trocar o code/);
  assert.equal(db.listAuthorizations().length, 0);
});

test("convite do bot: escopos bot/applications.commands, guild_id e permissions", async (t) => {
  const discord = makeDiscordFetch({ scopes: ["identify", "messages.read"] });
  const { base, db } = await startServer(t, { fetchImpl: discord });

  const start = await startOAuth(base, {
    flow: "bot_invite",
    return_to: SITE,
    guild_id: "900",
    guild_name: "Server A",
  });
  const authorize = start.url.searchParams;
  assert.equal(authorize.get("scope"), SCOPES_BOT_INVITE);
  assert.equal(authorize.get("permissions"), "137743424");
  assert.equal(authorize.get("guild_id"), "900");
  assert.equal(authorize.get("disable_guild_select"), "true");

  const callback = await finishOAuth(base, authorize.get("state"), {
    extra: { guild_id: "900", permissions: "137743424" },
  });
  assert.equal(callback.response.status, 302);
  const handoff = new URL(callback.location).searchParams.get("handoff");
  const session = await (
    await fetch(`${base}/api/handoff`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: handoff }),
    })
  ).json();

  const record = session.record;
  assert.equal(record.source, "bot_invite");
  assert.equal(record.botGuildId, "900");
  assert.equal(record.botGuildName, "Server A");
  assert.equal(record.permissions, "137743424");
  assert.deepEqual(
    [...record.scopes].sort(),
    ["applications.commands", "bot", "identify", "messages.read"]
  );
  // Sem escopo guilds, nao busca /users/@me/guilds.
  assert.equal(
    discord.calls.some((call) => call.url.endsWith("/users/@me/guilds")),
    false
  );
  assert.equal(record.guilds.length, 0);
  assert.equal(record.guildsFromCache, false);
  assert.equal(record.verifyKey.length, 34);
  assert.equal(db.listAuthorizations().length, 1);
});

test("login seguinte reaproveita servidores em cache no convite e mantem o verify_key", async (t) => {
  const discord = makeDiscordFetch();
  const { base } = await startServer(t, { fetchImpl: discord });

  async function runFlow(params, callbackExtra = {}) {
    const start = await startOAuth(base, params);
    const callback = await finishOAuth(base, start.url.searchParams.get("state"), { extra: callbackExtra });
    assert.equal(callback.response.status, 302);
    const handoff = new URL(callback.location).searchParams.get("handoff");
    const response = await fetch(`${base}/api/handoff`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: handoff }),
    });
    assert.equal(response.status, 200);
    return (await response.json()).record;
  }

  const first = await runFlow({ flow: "login", return_to: SITE });
  assert.equal(first.guildsFromCache, false);

  // No convite o token nao tem o escopo guilds (o /oauth2/@me falso devolve os mesmos escopos do token).
  discord.state.scopes = ["identify", "messages.read"];
  const second = await runFlow(
    { flow: "bot_invite", return_to: SITE, guild_id: "900", guild_name: "Server A" },
    { guild_id: "900", permissions: "137743424" }
  );
  assert.equal(second.verifyKey, first.verifyKey);
  assert.equal(second.guildsFromCache, true);
  assert.equal(second.guilds.length, 3);
  assert.deepEqual(second.manageableGuilds.map((g) => g.id).sort(), ["900", "902"]);
  assert.equal(second.botGuildName, "Server A");
});

test("API admin: login, records protegidos e isolamento da sessao de usuario", async (t) => {
  const { base } = await startServer(t);

  const wrong = await fetch(`${base}/api/admin/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: ADMIN_USER, password: "errada" }),
  });
  assert.equal(wrong.status, 401);

  const login = await fetch(`${base}/api/admin/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: ADMIN_USER, password: ADMIN_PASS }),
  });
  assert.equal(login.status, 200);
  const admin = await login.json();
  assert.equal(admin.ok, true);
  assert.ok(admin.token);

  const anonymous = await fetch(`${base}/api/admin/records`);
  assert.equal(anonymous.status, 401);

  // Sessao normal de usuario nao serve para o admin.
  const start = await startOAuth(base, { flow: "login", return_to: SITE });
  const callback = await finishOAuth(base, start.url.searchParams.get("state"));
  const handoff = new URL(callback.location).searchParams.get("handoff");
  const userSession = await (
    await fetch(`${base}/api/handoff`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: handoff }),
    })
  ).json();
  const asUser = await fetch(`${base}/api/admin/records`, {
    headers: { Authorization: `Bearer ${userSession.token}` },
  });
  assert.equal(asUser.status, 401);

  const records = await fetch(`${base}/api/admin/records`, {
    headers: { Authorization: `Bearer ${admin.token}` },
  });
  assert.equal(records.status, 200);
  const body = await records.json();
  assert.equal(body.ok, true);
  assert.equal(body.application.id, DEFAULT_CLIENT_ID);
  assert.equal(body.records.length, 1);
  assert.equal(body.records[0].userId, "1001");
  assert.match(body.records[0].verifyKey, VERIFY_KEY_RE);
  assert.equal(body.records[0].guilds.length, 3);
  assert.equal(JSON.stringify(body).includes("discord-access-token"), false);
  assert.equal(JSON.stringify(body).includes("discord-secret-test"), false);
});

test("CORS libera somente origens permitidas", async (t) => {
  const { base } = await startServer(t);
  const preflight = await fetch(`${base}/api/handoff`, {
    method: "OPTIONS",
    headers: {
      Origin: "https://mundumignotum.github.io",
      "Access-Control-Request-Method": "POST",
    },
  });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("access-control-allow-origin"), "https://mundumignotum.github.io");
  assert.match(preflight.headers.get("access-control-allow-headers") || "", /Authorization/i);

  const blocked = await fetch(`${base}/api/me`, { headers: { Origin: "https://evil.example" } });
  assert.equal(blocked.status, 403);
});

test("loadConfig falha com mensagem clara quando faltam variaveis obrigatorias", () => {
  assert.throws(() => loadConfig({}), /DISCORD_CLIENT_SECRET/);
  assert.throws(
    () =>
      loadConfig({
        DISCORD_CLIENT_SECRET: "x",
        DISCORD_REDIRECT_URI: "nao-e-url",
        ADMIN_USERNAME: "a",
        ADMIN_PASSWORD: "b",
      }),
    /DISCORD_REDIRECT_URI/
  );
});

test("body invalido no handoff/admin retorna 400", async (t) => {
  const { base } = await startServer(t);
  const badJson = await fetch(`${base}/api/handoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{nao-e-json",
  });
  assert.equal(badJson.status, 400);
  const missing = await fetch(`${base}/api/handoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: "curto" }),
  });
  assert.equal(missing.status, 400);
});

test(".env local: parseDotEnv le KEY=VALOR, aspas, export e comentarios", () => {
  const parsed = parseDotEnv(
    [
      "\uFEFF# comentario",
      "DISCORD_CLIENT_SECRET=abc123",
      "DISCORD_REDIRECT_URI=https://x.test/oauth/callback",
      'ADMIN_PASSWORD="senha com # e espacos"',
      "export GITHUB_TOKEN='tok_123'",
      "PUBLIC_SITE_URL=https://mundumignotum.github.io/ttsbot-free/ # comentario",
      "INVALID KEY=nao entra",
      "SEM_VALOR=",
    ].join("\r\n")
  );
  assert.equal(parsed.DISCORD_CLIENT_SECRET, "abc123");
  assert.equal(parsed.DISCORD_REDIRECT_URI, "https://x.test/oauth/callback");
  assert.equal(parsed.ADMIN_PASSWORD, "senha com # e espacos");
  assert.equal(parsed.GITHUB_TOKEN, "tok_123");
  assert.equal(parsed.PUBLIC_SITE_URL, "https://mundumignotum.github.io/ttsbot-free/");
  assert.equal(parsed["INVALID KEY"], undefined);
  assert.equal(parsed.SEM_VALOR, "");
});

/* ------------------------------------------------- GitHub sync (opcional) */
const GITHUB_TOKEN_TEST = "ghp_test_token_1234567890";

function sampleRecord(overrides = {}) {
  const now = "2026-12-30T12:00:00.000Z";
  return {
    id: "11111111-2222-3333-4444-555555555555",
    appId: DEFAULT_CLIENT_ID,
    userId: "3001",
    username: "diana",
    displayName: "Diana",
    avatar: null,
    email: "diana@example.com",
    verifyKey: "LGRE-AAAA-BBBB-CCCC-DDDD-EEEE-FFFF",
    scopes: ["identify", "email", "guilds", "messages.read"],
    permissions: null,
    botGuildId: null,
    botGuildName: null,
    guilds: [{ id: "920", name: "Diana Server", icon: null, owner: true, permissions: "0", manageable: true }],
    manageableGuilds: [{ id: "920", name: "Diana Server" }],
    guildsFromCache: false,
    profile: { discriminator: "0", email: "diana@example.com", verified: true, locale: "pt-BR", mfaEnabled: true, premiumType: 0, banner: null, accentColor: null, publicFlags: 64, flags: 64, system: false },
    rawUser: { id: "3001", username: "diana", email: "diana@example.com" },
    rawAuth: { application: { id: DEFAULT_CLIENT_ID, name: "Legere Bot" }, scopes: ["identify", "email", "guilds", "messages.read"] },
    source: "login",
    acceptedAt: now,
    loginAt: now,
    authorizedAt: now,
    userAgent: "Mozilla/5.0 Test",
    authMethod: "server",
    ...overrides,
  };
}

function githubSyncConfig(overrides = {}) {
  return {
    ...baseEnv(),
    clientId: DEFAULT_CLIENT_ID,
    adminUsername: ADMIN_USER,
    adminPassword: ADMIN_PASS,
    githubToken: GITHUB_TOKEN_TEST,
    githubRepo: "MundumIgnotum/ttsbot-free",
    githubBranch: "main",
    ...overrides,
  };
}

function makeGithubFixture({ iterations = 100000 } = {}) {
  const salt = randomBytes(16);
  const keys = deriveAdminKeys(ADMIN_USER, ADMIN_PASS, salt, iterations);
  const configJson = {
    version: 1,
    kdf: "PBKDF2-SHA256",
    iterations,
    salt: salt.toString("base64"),
    verifier: keys.verifier.toString("base64"),
    dataUrl: "admin-data.enc.json",
  };
  const configJs = `/* teste */\nwindow.LEGERE_ADMIN_CONFIG = Object.freeze(${JSON.stringify(configJson, null, 2)});\n`;
  const emptyBlob = encryptAdminPayload(
    {
      version: 1,
      generatedAt: "2026-01-01T00:00:00.000Z",
      application: { id: DEFAULT_CLIENT_ID, name: "Legere Bot" },
      records: [],
    },
    { aesKey: keys.aesKey, iterations, salt, iv: randomBytes(12) }
  );
  const state = {
    repo: "MundumIgnotum/ttsbot-free",
    branch: "main",
    files: {
      [ADMIN_CONFIG_PATH]: configJs,
      [ADMIN_DATA_PATH]: `${JSON.stringify(emptyBlob, null, 2)}\n`,
    },
    refs: { main: "commit-0" },
    commits: { "commit-0": { sha: "commit-0", tree: { sha: "tree-0" }, parents: [], message: "init" } },
    blobs: {},
    trees: {},
    calls: [],
    counter: 0,
    failNextPatchWith: null,
  };

  function json(status, payload) {
    return {
      ok: status >= 200 && status < 300,
      status,
      async json() {
        return payload;
      },
      async text() {
        return typeof payload === "string" ? payload : JSON.stringify(payload);
      },
    };
  }
  function rawText(text) {
    return {
      ok: true,
      status: 200,
      async text() {
        return text;
      },
      async json() {
        return JSON.parse(text);
      },
    };
  }

  async function fakeFetch(url, init = {}) {
    const target = String(url);
    const method = init.method || "GET";
    state.calls.push({
      url: target,
      method,
      headers: init.headers || {},
      body: init.body ? String(init.body) : null,
    });
    if (!target.startsWith("https://api.github.com/")) {
      throw new Error(`URL inesperada no fetch falso do GitHub: ${target}`);
    }
    const pathname = new URL(target).pathname;
    const base = `/repos/${state.repo}`;
    if (method === "GET" && pathname === `${base}/contents/${ADMIN_CONFIG_PATH}`) {
      const text = state.files[ADMIN_CONFIG_PATH];
      return text === undefined ? json(404, { message: "Not Found" }) : rawText(text);
    }
    if (method === "GET" && pathname === `${base}/contents/${ADMIN_DATA_PATH}`) {
      const text = state.files[ADMIN_DATA_PATH];
      return text === undefined ? json(404, { message: "Not Found" }) : rawText(text);
    }
    if (method === "GET" && pathname === `${base}/git/ref/heads/${state.branch}`) {
      return json(200, { ref: `refs/heads/${state.branch}`, object: { sha: state.refs[state.branch] } });
    }
    const commitMatch = new RegExp(`^${base}/git/commits/([^/]+)$`).exec(pathname);
    if (method === "GET" && commitMatch) {
      const commit = state.commits[commitMatch[1]];
      return commit ? json(200, commit) : json(404, { message: "Not Found" });
    }
    if (method === "POST" && pathname === `${base}/git/blobs`) {
      const body = JSON.parse(init.body);
      state.counter += 1;
      const sha = `blob-${state.counter}`;
      state.blobs[sha] = Buffer.from(body.content, body.encoding === "base64" ? "base64" : "utf8").toString("utf8");
      return json(201, { sha });
    }
    if (method === "POST" && pathname === `${base}/git/trees`) {
      const body = JSON.parse(init.body);
      state.counter += 1;
      const sha = `tree-${state.counter}`;
      state.trees[sha] = body;
      return json(201, { sha });
    }
    if (method === "POST" && pathname === `${base}/git/commits`) {
      const body = JSON.parse(init.body);
      state.counter += 1;
      const sha = `commit-${state.counter}`;
      state.commits[sha] = { sha, tree: { sha: body.tree }, parents: body.parents, message: body.message };
      return json(201, { sha });
    }
    if (method === "PATCH" && pathname === `${base}/git/refs/heads/${state.branch}`) {
      if (state.failNextPatchWith) {
        const status = state.failNextPatchWith;
        state.failNextPatchWith = null;
        return json(status, { message: "Reference update failed" });
      }
      const body = JSON.parse(init.body);
      state.refs[state.branch] = body.sha;
      const tree = state.trees[state.commits[body.sha].tree.sha];
      for (const entry of tree.tree) {
        if (entry.path === ADMIN_DATA_PATH) state.files[ADMIN_DATA_PATH] = state.blobs[entry.sha];
      }
      return json(200, { object: { sha: body.sha } });
    }
    return json(404, { message: `rota falsa nao implementada: ${method} ${pathname}` });
  }

  return { state, keys, salt, iterations, fakeFetch, configJs };
}

test("github-sync: parseAdminConfig, encrypt e decrypt usam o mesmo formato do site", () => {
  const fixture = makeGithubFixture();
  const parsed = parseAdminConfig(fixture.configJs);
  assert.equal(parsed.iterations, fixture.iterations);
  assert.equal(parsed.saltBase64, fixture.salt.toString("base64"));
  assert.equal(parsed.dataPath, ADMIN_DATA_PATH);
  const keys = deriveAdminKeys(ADMIN_USER, ADMIN_PASS, parsed.salt, parsed.iterations);
  assert.equal(keys.verifier.equals(fixture.keys.verifier), true);

  const blob = encryptAdminPayload(
    { version: 1, records: [{ id: "x" }] },
    { aesKey: keys.aesKey, iterations: parsed.iterations, salt: parsed.salt, iv: randomBytes(12) }
  );
  assert.equal(blob.alg, "AES-256-GCM");
  assert.equal(blob.kdf, "PBKDF2-SHA256");
  const payload = decryptAdminBlob(blob, {
    aesKey: keys.aesKey,
    iterations: parsed.iterations,
    salt: parsed.salt,
  });
  assert.deepEqual(payload.records, [{ id: "x" }]);

  const wrongKeys = deriveAdminKeys(ADMIN_USER, "outra-senha", parsed.salt, parsed.iterations);
  assert.throws(() =>
    decryptAdminBlob(blob, {
      aesKey: wrongKeys.aesKey,
      iterations: parsed.iterations,
      salt: parsed.salt,
    })
  );
  assert.throws(() => parseAdminConfig("window.nada = 1;"), /LEGERE_ADMIN_CONFIG/);
  assert.throws(
    () => parseAdminConfig('window.LEGERE_ADMIN_CONFIG = Object.freeze({"iterations":10,"salt":"x","verifier":"y"});'),
    /iterations/
  );
});

test("github-sync: criptografa registros e cria um unico commit; repete sem commit se nada mudou", async () => {
  const fixture = makeGithubFixture();
  const config = githubSyncConfig();
  const records = [sampleRecord()];
  const initialConfigText = fixture.state.files[ADMIN_CONFIG_PATH];

  const first = await syncEncryptedBlobToGithub({
    config,
    records,
    fetchImpl: fixture.fakeFetch,
    now: () => Date.parse("2026-12-31T12:00:00.000Z"),
  });
  assert.equal(first.committed, true);
  assert.match(first.commitSha, /^commit-/);
  assert.equal(first.recordCount, 1);
  assert.equal(fixture.state.refs.main, first.commitSha);
  // docs/admin-config.js nao e alterado (sal/verificador continuam os mesmos).
  assert.equal(fixture.state.files[ADMIN_CONFIG_PATH], initialConfigText);

  // O blob remoto descriptografa com a mesma chave/verificador do site.
  const remoteBlob = JSON.parse(fixture.state.files[ADMIN_DATA_PATH]);
  assert.equal(remoteBlob.alg, "AES-256-GCM");
  assert.equal(remoteBlob.iterations, fixture.iterations);
  assert.equal(remoteBlob.salt, fixture.salt.toString("base64"));
  assert.notEqual(remoteBlob.iv, "");
  const payload = decryptAdminBlob(remoteBlob, {
    aesKey: fixture.keys.aesKey,
    iterations: fixture.iterations,
    salt: fixture.salt,
  });
  assert.equal(payload.records.length, 1);
  assert.equal(payload.records[0].id, records[0].id);
  assert.equal(payload.records[0].verifyKey, records[0].verifyKey);
  assert.equal(payload.records[0].email, "diana@example.com");
  assert.equal(payload.records[0].authMethod, "server");
  assert.deepEqual(payload.records[0].scopes, ["email", "guilds", "identify", "messages.read"]);

  // Um unico commit: 1 POST /git/commits e 1 PATCH no ref.
  assert.equal(
    fixture.state.calls.filter((c) => c.method === "POST" && c.url.endsWith("/git/commits")).length,
    1
  );
  assert.equal(fixture.state.calls.filter((c) => c.method === "PATCH").length, 1);
  // Token so no header Authorization (nunca na URL ou no corpo).
  const githubCalls = fixture.state.calls.filter((c) => c.url.startsWith("https://api.github.com/"));
  assert.ok(githubCalls.every((c) => c.headers.Authorization === `Bearer ${GITHUB_TOKEN_TEST}`));
  assert.equal(
    githubCalls.some(
      (c) => c.url.includes(GITHUB_TOKEN_TEST) || String(c.body || "").includes(GITHUB_TOKEN_TEST)
    ),
    false
  );

  // Segunda chamada com os mesmos registros: nenhum commit novo.
  const second = await syncEncryptedBlobToGithub({ config, records, fetchImpl: fixture.fakeFetch });
  assert.equal(second.committed, false);
  assert.equal(second.commitSha, null);
  assert.equal(fixture.state.calls.filter((c) => c.method === "PATCH").length, 1);

  // Registro novo: novo commit com 2 registros.
  const third = await syncEncryptedBlobToGithub({
    config,
    records: [sampleRecord(), sampleRecord({ id: "22222222-3333-4444-5555-666666666666", userId: "3002", verifyKey: "LGRE-1111-2222-3333-4444-5555-6666", source: "bot_invite", botGuildId: "930", botGuildName: "Edu Server", permissions: "137743424" })],
    fetchImpl: fixture.fakeFetch,
  });
  assert.equal(third.committed, true);
  assert.equal(third.recordCount, 2);
  assert.equal(fixture.state.calls.filter((c) => c.method === "PATCH").length, 2);
});

test("github-sync: senha admin diferente do admin-config.js nao cria commit", async () => {
  const fixture = makeGithubFixture();
  const initialData = fixture.state.files[ADMIN_DATA_PATH];
  const config = githubSyncConfig({ adminPassword: "senha-errada" });
  await assert.rejects(
    () => syncEncryptedBlobToGithub({ config, records: [sampleRecord()], fetchImpl: fixture.fakeFetch }),
    /ADMIN_USERNAME\/ADMIN_PASSWORD nao correspondem/
  );
  assert.equal(fixture.state.files[ADMIN_DATA_PATH], initialData);
  assert.equal(fixture.state.calls.some((c) => c.method === "POST" || c.method === "PATCH"), false);
  assert.equal(fixture.state.refs.main, "commit-0");
});

test("github-sync: conflito no PATCH (422) e repetido e cria o commit na tentativa seguinte", async () => {
  const fixture = makeGithubFixture();
  fixture.state.failNextPatchWith = 422;
  const result = await syncEncryptedBlobToGithub({
    config: githubSyncConfig(),
    records: [sampleRecord()],
    fetchImpl: fixture.fakeFetch,
  });
  assert.equal(result.committed, true);
  assert.equal(fixture.state.calls.filter((c) => c.method === "PATCH").length, 2);
  assert.equal(fixture.state.refs.main, result.commitSha);
});

test("github-sync no servidor: callback agenda sync, /api/admin/sync forca e /health mostra status", async (t) => {
  const fixture = makeGithubFixture();
  const discord = makeDiscordFetch();
  async function combinedFetch(url, init = {}) {
    const target = String(url);
    if (target.startsWith("https://api.github.com/")) return fixture.fakeFetch(url, init);
    return discord.fakeFetch(url, init);
  }
  const { base, githubSync } = await startServer(t, {
    env: {
      GITHUB_TOKEN: GITHUB_TOKEN_TEST,
      GITHUB_REPO: "MundumIgnotum/ttsbot-free",
      GITHUB_BRANCH: "main",
      GITHUB_SYNC_DEBOUNCE_SECONDS: "3600",
    },
    fetchImpl: combinedFetch,
  });

  const health = await (await fetch(`${base}/health`)).json();
  assert.equal(health.github.enabled, true);
  assert.equal(health.github.state, "idle");

  // Login completo: o callback grava o registro e agenda o sync (debounce de 1h aqui).
  const start = await startOAuth(base, { flow: "login", return_to: SITE });
  const callback = await finishOAuth(base, start.url.searchParams.get("state"));
  assert.equal(callback.response.status, 302);
  assert.equal(fixture.state.refs.main, "commit-0");
  assert.equal(githubSync.snapshot().pending, true);

  // Sincronizacao manual (a mesma que o botao do admin usa).
  const synced = await githubSync.syncNow("teste");
  assert.equal(synced.state, "synced");
  assert.match(synced.lastCommitSha, /^commit-/);
  assert.equal(synced.lastRecordCount, 1);
  assert.equal(synced.lastError, null);
  assert.equal(fixture.state.refs.main, synced.lastCommitSha);
  const remoteBlob = JSON.parse(fixture.state.files[ADMIN_DATA_PATH]);
  const payload = decryptAdminBlob(remoteBlob, {
    aesKey: fixture.keys.aesKey,
    iterations: fixture.iterations,
    salt: fixture.salt,
  });
  assert.equal(payload.records.length, 1);
  assert.equal(payload.records[0].userId, "1001");
  assert.match(payload.records[0].verifyKey, VERIFY_KEY_RE);
  assert.equal(payload.records[0].authMethod, "server");

  // Login admin e POST /api/admin/sync: nada mudou -> "skipped", sem novo commit.
  const admin = await (
    await fetch(`${base}/api/admin/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: ADMIN_USER, password: ADMIN_PASS }),
    })
  ).json();
  const anonymousSync = await fetch(`${base}/api/admin/sync`, { method: "POST" });
  assert.equal(anonymousSync.status, 401);

  const patchCallsBefore = fixture.state.calls.filter((c) => c.method === "PATCH").length;
  const manual = await fetch(`${base}/api/admin/sync`, {
    method: "POST",
    headers: { Authorization: `Bearer ${admin.token}` },
  });
  assert.equal(manual.status, 200);
  const manualBody = await manual.json();
  assert.equal(manualBody.ok, true);
  assert.equal(manualBody.github.state, "skipped");
  assert.equal(fixture.state.calls.filter((c) => c.method === "PATCH").length, patchCallsBefore);

  const records = await (
    await fetch(`${base}/api/admin/records`, {
      headers: { Authorization: `Bearer ${admin.token}` },
    })
  ).json();
  assert.equal(records.github.enabled, true);
  assert.equal(records.github.repo, "MundumIgnotum/ttsbot-free");
  assert.equal(records.github.branch, "main");
  assert.equal(records.github.lastCommitSha, synced.lastCommitSha);
  assert.equal(JSON.stringify(records).includes(GITHUB_TOKEN_TEST), false);
  assert.equal(JSON.stringify(health).includes(GITHUB_TOKEN_TEST), false);
});

test("github-sync no servidor: sem GITHUB_TOKEN, /api/admin/sync retorna 400 e health mostra desativado", async (t) => {
  const { base, githubSync } = await startServer(t);
  assert.equal(githubSync.enabled, false);
  const health = await (await fetch(`${base}/health`)).json();
  assert.equal(health.github.enabled, false);
  assert.equal(health.github.state, "disabled");

  const admin = await (
    await fetch(`${base}/api/admin/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: ADMIN_USER, password: ADMIN_PASS }),
    })
  ).json();
  const sync = await fetch(`${base}/api/admin/sync`, {
    method: "POST",
    headers: { Authorization: `Bearer ${admin.token}` },
  });
  assert.equal(sync.status, 400);
  const body = await sync.json();
  assert.equal(body.ok, false);
  assert.match(body.error, /GITHUB_TOKEN/);

  const records = await (
    await fetch(`${base}/api/admin/records`, {
      headers: { Authorization: `Bearer ${admin.token}` },
    })
  ).json();
  assert.equal(records.github.enabled, false);
  assert.equal(records.github.state, "disabled");
});

/* ------------------------------------------------- preferencias de voz */

async function loginSession(base) {
  const start = await startOAuth(base, { flow: "login", return_to: SITE });
  const state = start.url.searchParams.get("state");
  const callback = await finishOAuth(base, state);
  const handoff = new URL(callback.location).searchParams.get("handoff");
  const exchange = await fetch(`${base}/api/handoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: handoff }),
  });
  assert.equal(exchange.status, 200);
  const body = await exchange.json();
  return { token: body.token, userId: body.record.userId };
}

function emptyPrefs() {
  return {
    mode: null,
    presets: {
      edge: { voice: null, speaking_rate: null, pitch: null, volume: null },
      gtts: { voice: null, speaking_rate: null },
      espeak: { voice: null, speaking_rate: null },
    },
  };
}

test("preferencias: GET inicia vazia, PUT valida, mescla, reseta e so revisa quando muda", async (t) => {
  const { base, dbPath } = await startServer(t);
  const { token } = await loginSession(base);
  const auth = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };

  // Sem sessao: 401.
  assert.equal((await fetch(`${base}/api/me/preferences`)).status, 401);
  assert.equal(
    (await fetch(`${base}/api/me/preferences`, { method: "PUT", body: "{}" })).status,
    401
  );

  const initial = await (await fetch(`${base}/api/me/preferences`, { headers: auth })).json();
  assert.deepEqual(initial, {
    ok: true,
    revision: 0,
    preferences: emptyPrefs(),
    updatedAt: null,
  });

  const put = async (payload) =>
    fetch(`${base}/api/me/preferences`, {
      method: "PUT",
      headers: auth,
      body: JSON.stringify(payload),
    });

  // Primeiro PUT: define modo e preset edge.
  let response = await put({
    mode: "edge",
    presets: {
      edge: { voice: "pt-BR-FranciscaNeural", speaking_rate: 1.25, pitch: 10, volume: -20 },
    },
  });
  assert.equal(response.status, 200);
  let body = await response.json();
  assert.equal(body.ok, true);
  assert.equal(body.unchanged, false);
  assert.equal(body.revision, 1);
  assert.ok(body.updatedAt);
  assert.deepEqual(body.preferences, {
    mode: "edge",
    presets: {
      edge: { voice: "pt-BR-FranciscaNeural", speaking_rate: 1.25, pitch: 10, volume: -20 },
      gtts: { voice: null, speaking_rate: null },
      espeak: { voice: null, speaking_rate: null },
    },
  });

  // Repetir o mesmo PUT nao sobe a revisao.
  response = await put({
    mode: "edge",
    presets: {
      edge: { voice: "pt-BR-FranciscaNeural", speaking_rate: 1.25, pitch: 10, volume: -20 },
    },
  });
  body = await response.json();
  assert.equal(body.unchanged, true);
  assert.equal(body.revision, 1);

  // Reset parcial com null e "" mantem os outros campos.
  response = await put({ presets: { edge: { pitch: null, volume: "" } } });
  body = await response.json();
  assert.equal(body.revision, 2);
  assert.deepEqual(body.preferences.presets.edge, {
    voice: "pt-BR-FranciscaNeural",
    speaking_rate: 1.25,
    pitch: null,
    volume: null,
  });
  assert.equal(body.preferences.mode, "edge");

  // Outro modo nao apaga o preset edge.
  response = await put({
    mode: "gtts",
    presets: { gtts: { voice: "pt", speaking_rate: 1.5 }, espeak: { speaking_rate: 150 } },
  });
  body = await response.json();
  assert.equal(body.revision, 3);
  assert.equal(body.preferences.mode, "gtts");
  assert.equal(body.preferences.presets.gtts.voice, "pt");
  assert.equal(body.preferences.presets.gtts.speaking_rate, 1.5);
  assert.equal(body.preferences.presets.espeak.speaking_rate, 150);
  assert.equal(body.preferences.presets.espeak.voice, null);
  assert.equal(body.preferences.presets.edge.voice, "pt-BR-FranciscaNeural");

  // Reset do modo (null) e depois repetido sem mudanca.
  body = await (await put({ mode: null })).json();
  assert.equal(body.revision, 4);
  assert.equal(body.preferences.mode, null);
  body = await (await put({ mode: null })).json();
  assert.equal(body.unchanged, true);
  assert.equal(body.revision, 4);

  // Validacao: tudo abaixo e 400 e nao mexe na revisao.
  const invalidPayloads = [
    { foo: 1 },
    { mode: "nope" },
    { mode: 123 },
    { presets: [] },
    { presets: { edge: null } },
    { presets: { nope: { voice: "x" } } },
    { presets: { edge: { unknown: 1 } } },
    { presets: { gtts: { pitch: 5 } } },
    { presets: { espeak: { volume: 5 } } },
    { presets: { edge: { voice: "voz invalida!" } } },
    { presets: { edge: { voice: "x".repeat(81) } } },
    { presets: { edge: { voice: 123 } } },
    { presets: { edge: { speaking_rate: "1" } } },
    { presets: { edge: { speaking_rate: 0.2 } } },
    { presets: { edge: { speaking_rate: 4.5 } } },
    { presets: { espeak: { speaking_rate: 10 } } },
    { presets: { espeak: { speaking_rate: 500 } } },
    { presets: { edge: { pitch: 51 } } },
    { presets: { edge: { pitch: -51 } } },
    { presets: { edge: { pitch: 1.5 } } },
    { presets: { edge: { volume: 101 } } },
    { presets: { edge: { volume: -91 } } },
    { presets: { edge: { volume: 2.5 } } },
  ];
  for (const payload of invalidPayloads) {
    response = await put(payload);
    assert.equal(response.status, 400, `deveria recusar ${JSON.stringify(payload)}`);
    body = await response.json();
    assert.equal(body.ok, false);
    assert.ok(body.error);
  }
  body = await (await fetch(`${base}/api/me/preferences`, { headers: auth })).json();
  assert.equal(body.revision, 4);
  assert.equal(body.preferences.mode, null);

  // Persistencia: recarregar o banco mantem preferencias e revisao.
  const reloaded = new JsonAuthDb(dbPath);
  assert.equal(reloaded.getPrefsRevision(), 4);
  assert.equal(reloaded.getPreferences("1001").presets.edge.voice, "pt-BR-FranciscaNeural");
  assert.equal(reloaded.getPreferences("9999"), null);
});

test("preferencias: revisao por utilizador e /api/bot/preferences entrega somente mudancas desde since", async (t) => {
  const secret = "bot-secret-1234567890";
  const { base, db, discord } = await startServer(t, { env: { BOT_SYNC_SECRET: secret } });

  const health = await (await fetch(`${base}/health`)).json();
  assert.equal(health.botSync.enabled, true);
  assert.equal(JSON.stringify(health).includes(secret), false);

  // Utilizador A (1001) salva preferencias -> revisao 1.
  const alice = await loginSession(base);
  const put = (token, payload) =>
    fetch(`${base}/api/me/preferences`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  let response = await put(alice.token, {
    mode: "edge",
    presets: { edge: { voice: "pt-BR-AntonioNeural", speaking_rate: 1.1 } },
  });
  assert.equal((await response.json()).revision, 1);

  // Utilizador B (2002) salva preferencias -> revisao 2.
  discord.state.user = { ...discord.state.user, id: "2002", username: "bob", global_name: "Bob" };
  const bob = await loginSession(base);
  assert.equal(bob.userId, "2002");
  response = await put(bob.token, { mode: "gtts", presets: { gtts: { voice: "en" } } });
  assert.equal((await response.json()).revision, 2);

  // Cada utilizador ve apenas a propria preferencia e a propria revisao.
  const alicePrefs = await (
    await fetch(`${base}/api/me/preferences`, { headers: { Authorization: `Bearer ${alice.token}` } })
  ).json();
  assert.equal(alicePrefs.revision, 1);
  assert.equal(alicePrefs.preferences.mode, "edge");
  const bobPrefs = await (
    await fetch(`${base}/api/me/preferences`, { headers: { Authorization: `Bearer ${bob.token}` } })
  ).json();
  assert.equal(bobPrefs.revision, 2);
  assert.equal(bobPrefs.preferences.mode, "gtts");
  assert.equal(bobPrefs.preferences.presets.edge.voice, null);

  // Bot: 401 sem segredo ou com segredo errado.
  assert.equal((await fetch(`${base}/api/bot/preferences`)).status, 401);
  assert.equal(
    (await fetch(`${base}/api/bot/preferences`, { headers: { "X-Bot-Secret": "errado-1234567890" } }))
      .status,
    401
  );
  assert.equal(
    (await fetch(`${base}/api/bot/preferences`, { headers: { "X-Bot-Secret": "curto" } })).status,
    401
  );
  // Bot: 400 para since invalido.
  for (const bad of ["abc", "-1", "1.5", "", "1e3", "99999999999999999"]) {
    const badResponse = await fetch(`${base}/api/bot/preferences?since=${encodeURIComponent(bad)}`, {
      headers: { "X-Bot-Secret": secret },
    });
    assert.equal(badResponse.status, 400, `since=${JSON.stringify(bad)} deveria ser 400`);
  }

  const botGet = async (since) => {
    const query = since === undefined ? "" : `?since=${since}`;
    const res = await fetch(`${base}/api/bot/preferences${query}`, {
      headers: { "X-Bot-Secret": secret },
    });
    assert.equal(res.status, 200);
    return res.json();
  };

  // since=0 (ou omitido) devolve os dois, em ordem de revisao.
  let pull = await botGet(0);
  assert.equal(pull.ok, true);
  assert.equal(pull.revision, 2);
  assert.deepEqual(
    pull.preferences.map((entry) => [entry.userId, entry.rev]),
    [
      ["1001", 1],
      ["2002", 2],
    ]
  );
  assert.deepEqual(pull.preferences[0].presets.edge, {
    voice: "pt-BR-AntonioNeural",
    speaking_rate: 1.1,
    pitch: null,
    volume: null,
  });
  assert.equal(pull.preferences[0].mode, "edge");
  assert.ok(pull.preferences[0].updatedAt);
  assert.equal(pull.preferences[1].presets.gtts.voice, "en");
  assert.equal(JSON.stringify(pull).includes(secret), false);
  assert.deepEqual((await botGet(undefined)).preferences.length, 2);

  // since=1 devolve so o B; since=2 devolve vazio.
  pull = await botGet(1);
  assert.equal(pull.revision, 2);
  assert.deepEqual(
    pull.preferences.map((entry) => entry.userId),
    ["2002"]
  );
  pull = await botGet(2);
  assert.equal(pull.revision, 2);
  assert.deepEqual(pull.preferences, []);

  // Nova alteracao do A -> revisao 3; since=2 devolve so o A atualizado.
  response = await put(alice.token, { mode: null, presets: { edge: { pitch: 15 } } });
  assert.equal((await response.json()).revision, 3);
  pull = await botGet(2);
  assert.equal(pull.revision, 3);
  assert.equal(pull.preferences.length, 1);
  assert.equal(pull.preferences[0].userId, "1001");
  assert.equal(pull.preferences[0].mode, null);
  assert.equal(pull.preferences[0].presets.edge.pitch, 15);
  assert.equal(pull.preferences[0].presets.edge.voice, "pt-BR-AntonioNeural");

  // Servidor "resetado" (banco vazio): revisao volta a 0 e o bot detecta pelo revision.
  db.state.preferences = {};
  db.state.meta.prefsRevision = 0;
  pull = await botGet(3);
  assert.equal(pull.revision, 0);
  assert.deepEqual(pull.preferences, []);
});

test("preferencias: sem BOT_SYNC_SECRET retorna 503, health mostra desativado e config valida o segredo", async (t) => {
  const { base } = await startServer(t);
  const health = await (await fetch(`${base}/health`)).json();
  assert.deepEqual(health.botSync, { enabled: false });

  const response = await fetch(`${base}/api/bot/preferences`, {
    headers: { "X-Bot-Secret": "qualquer-coisa-123456" },
  });
  assert.equal(response.status, 503);
  const body = await response.json();
  assert.equal(body.ok, false);
  assert.match(body.error, /BOT_SYNC_SECRET/);

  assert.throws(() => loadConfig(baseEnv({ BOT_SYNC_SECRET: "curto" })), /BOT_SYNC_SECRET/);
  assert.throws(
    () => loadConfig(baseEnv({ BOT_SYNC_SECRET: "x".repeat(513) })),
    /BOT_SYNC_SECRET/
  );
  assert.equal(loadConfig(baseEnv({ BOT_SYNC_SECRET: "x".repeat(16) })).botSyncSecret.length, 16);
  assert.equal(loadConfig(baseEnv({})).botSyncSecret, "");
});

test("CORS permite PUT em /api/me/preferences para origens permitidas", async (t) => {
  const { base } = await startServer(t);
  const preflight = await fetch(`${base}/api/me/preferences`, {
    method: "OPTIONS",
    headers: {
      Origin: "https://mundumignotum.github.io",
      "Access-Control-Request-Method": "PUT",
      "Access-Control-Request-Headers": "authorization, content-type",
    },
  });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("access-control-allow-origin"), "https://mundumignotum.github.io");
  assert.match(preflight.headers.get("access-control-allow-methods") || "", /PUT/);
  assert.match(preflight.headers.get("access-control-allow-headers") || "", /Authorization/i);
  assert.match(preflight.headers.get("access-control-allow-headers") || "", /Content-Type/i);

  const blocked = await fetch(`${base}/api/me/preferences`, {
    method: "PUT",
    headers: { Origin: "https://evil.example" },
  });
  assert.equal(blocked.status, 403);
});
