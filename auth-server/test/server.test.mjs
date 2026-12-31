import assert from "node:assert/strict";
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
} from "../server.mjs";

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
  const { server, config, db } = createAuthServer({
    env: baseEnv(env),
    fetchImpl: discord.fakeFetch || discord,
    dbPath,
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    await new Promise((resolve) => server.close(resolve));
    rmSync(dir, { recursive: true, force: true });
  });
  return { base, server, config, db, dir, dbPath, discord };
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
