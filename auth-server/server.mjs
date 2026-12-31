#!/usr/bin/env node
/*
 * Servidor de login do Legere Bot (opcional).
 *
 * Fluxo:
 *   1. O site redireciona para /oauth/login?flow=login|bot_invite&return_to=...
 *   2. O servidor gera state + PKCE (verifier/challenge), guarda no banco e
 *      redireciona para https://discord.com/oauth2/authorize.
 *   3. O Discord chama /oauth/callback?code=...&state=...&iss=...
 *   4. O servidor valida state e iss, troca o code usando client_id +
 *      client_secret + code_verifier (o Client Secret NUNCA sai do servidor),
 *      busca perfil, escopos e servidores, gera/obtem o verify_key do usuário e
 *      grava o registro em authorizations.
 *   5. O servidor redireciona de volta ao site com um código de handoff de uso
 *      único; o site troca esse código por uma sessão e o painel admin busca os
 *      registros em /api/admin/records.
 *
 * Sem dependencias externas: Node.js 18+ (fetch global, node:crypto, node:http).
 */
import { createHash, randomBytes, randomUUID, timingSafeEqual } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { JsonAuthDb } from "./db.mjs";
import {
  DEFAULT_GITHUB_BRANCH,
  DEFAULT_GITHUB_REPO,
  createGithubSync,
} from "./github-sync.mjs";

export const DEFAULT_CLIENT_ID = "1587907732684410983";
export const BOT_NAME = "Legere Bot";
export const SCOPES_LOGIN = "identify email guilds messages.read";
export const SCOPES_BOT_INVITE = "bot identify messages.read applications.commands";
export const BOT_PERMISSIONS = "137743424";

export const DISCORD_AUTHORIZE_URL = "https://discord.com/oauth2/authorize";
export const DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token";
export const DISCORD_API_BASE = "https://discord.com/api/v10";
export const DISCORD_ISSUER = "https://discord.com";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const DEFAULT_SITE_URL = "https://mundumignotum.github.io/ttsbot-free/";
const DEFAULT_ALLOWED_ORIGINS = [
  "https://mundumignotum.github.io",
  "http://localhost:8000",
  "http://127.0.0.1:8000",
  "http://localhost:8787",
  "http://127.0.0.1:8787",
];

const PENDING_TTL_MS = 10 * 60 * 1000;
const HANDOFF_TTL_MS = 2 * 60 * 1000;
const SESSION_TTL_MS = 12 * 60 * 60 * 1000;
const ADMIN_SESSION_TTL_MS = 8 * 60 * 60 * 1000;
const MAX_BODY_BYTES = 64 * 1024;

/* ------------------------------------------------------------- utilidades */
function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function sha256Hex(value) {
  return createHash("sha256").update(String(value), "utf8").digest("hex");
}

function secureEqual(a, b) {
  const left = createHash("sha256").update(String(a), "utf8").digest();
  const right = createHash("sha256").update(String(b), "utf8").digest();
  return timingSafeEqual(left, right);
}

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function toIdString(value) {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(Math.trunc(value));
  return "";
}

function sanitizeGuildId(value) {
  const id = toIdString(value);
  return /^\d{1,25}$/.test(id) ? id : "";
}

function sanitizeShortText(value, maxLength) {
  if (typeof value !== "string") return "";
  return value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, maxLength);
}

/** Código de verificação legível e aleatório: LGRE-XXXX-XXXX-XXXX-XXXX-XXXX (96 bits). */
export function generateVerifyKey() {
  const hex = randomBytes(12).toString("hex").toUpperCase();
  return `LGRE-${hex.match(/.{4}/g).join("-")}`;
}

function normalizeScopes(input) {
  const list = Array.isArray(input)
    ? input
    : typeof input === "string"
      ? input.split(/[\s+]+/)
      : [];
  const result = [];
  const seen = new Set();
  for (const raw of list) {
    if (typeof raw !== "string") continue;
    const scope = raw.trim().toLowerCase();
    if (!/^[a-z0-9._]+$/.test(scope) || seen.has(scope)) continue;
    seen.add(scope);
    result.push(scope);
  }
  return result;
}

function canManageGuild(guild) {
  if (!isObject(guild)) return false;
  if (guild.owner === true) return true;
  try {
    const bits = BigInt(String(guild.permissions || "0"));
    return Boolean(bits & 0x8n) || Boolean(bits & 0x20n); // ADMINISTRATOR | MANAGE_GUILD
  } catch (_err) {
    return false;
  }
}

function normalizeGuild(guild) {
  if (!isObject(guild)) return null;
  const id = toIdString(guild.id);
  if (!/^\d{1,25}$/.test(id)) return null;
  return {
    id,
    name: typeof guild.name === "string" && guild.name ? guild.name : null,
    icon: typeof guild.icon === "string" && guild.icon ? guild.icon : null,
    owner: guild.owner === true,
    permissions: typeof guild.permissions === "string" ? guild.permissions : "0",
    manageable: canManageGuild(guild),
  };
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

function buildProfileDetails(user) {
  const src = isObject(user) ? user : {};
  return {
    discriminator: profileString(src.discriminator),
    email: profileString(src.email),
    verified: profileBool(src.verified),
    locale: profileString(src.locale),
    mfaEnabled: profileBool(src.mfa_enabled),
    premiumType: profileNumber(src.premium_type),
    banner: profileString(src.banner),
    accentColor: profileNumber(src.accent_color),
    publicFlags: profileNumber(src.public_flags),
    flags: profileNumber(src.flags),
    system: profileBool(src.system),
  };
}

function httpError(statusCode, message) {
  const error = new Error(message);
  error.statusCode = statusCode;
  return error;
}

/* ------------------------------------------------------------ .env local */
/**
 * Le um arquivo .env simples: KEY=VALOR por linha, # comentarios, aspas
 * opcionais (simples ou duplas) e prefixo "export ". Nao faz expansao de
 * variaveis nem interpreta comandos.
 */
export function parseDotEnv(text) {
  const result = {};
  const source = String(text || "").replace(/^\uFEFF/, "");
  for (const rawLine of source.split(/\r?\n/)) {
    let line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    if (line.startsWith("export ")) line = line.slice(7).trim();
    const eq = line.indexOf("=");
    if (eq <= 0) continue;
    const key = line.slice(0, eq).trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;
    let value = line.slice(eq + 1).trim();
    if (
      value.length >= 2 &&
      ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'")))
    ) {
      const quote = value[0];
      value = value.slice(1, -1);
      if (quote === '"') {
        value = value.replace(/\\n/g, "\n").replace(/\\r/g, "\r").replace(/\\t/g, "\t");
      }
    } else {
      // Comentario no fim da linha sem aspas: "VALOR # comentario".
      const hash = value.search(/\s#/);
      if (hash !== -1) value = value.slice(0, hash).trim();
    }
    result[key] = value;
  }
  return result;
}

/**
 * Carrega auth-server/.env (ou ./.env, na pasta onde o processo roda) sem
 * sobrescrever variaveis ja definidas no ambiente do host. Retorna o caminho
 * carregado ou null.
 */
export function loadDotEnv(env = process.env) {
  const candidates = [resolve(HERE, ".env"), resolve(process.cwd(), ".env")];
  for (const file of candidates) {
    if (!existsSync(file)) continue;
    let parsed = {};
    try {
      parsed = parseDotEnv(readFileSync(file, "utf8"));
    } catch (_err) {
      continue;
    }
    for (const [key, value] of Object.entries(parsed)) {
      const existing = env[key];
      if (typeof existing !== "string" || !existing.trim()) env[key] = value;
    }
    return file;
  }
  return null;
}

/* --------------------------------------------------------------- config */
export function loadConfig(env = process.env) {
  const get = (key, fallback = "") => {
    const value = env && env[key];
    return typeof value === "string" && value.trim() ? value.trim() : fallback;
  };

  const clientId = get("DISCORD_CLIENT_ID", DEFAULT_CLIENT_ID);
  const clientSecret = get("DISCORD_CLIENT_SECRET");
  const redirectUri = get("DISCORD_REDIRECT_URI");
  const adminUsername = get("ADMIN_USERNAME");
  const adminPassword = typeof env.ADMIN_PASSWORD === "string" ? env.ADMIN_PASSWORD : "";

  const missing = [];
  if (!clientSecret) missing.push("DISCORD_CLIENT_SECRET");
  if (!redirectUri) missing.push("DISCORD_REDIRECT_URI");
  if (!adminUsername) missing.push("ADMIN_USERNAME");
  if (!adminPassword) missing.push("ADMIN_PASSWORD");
  if (missing.length) {
    throw new Error(
      `Variaveis de ambiente obrigatorias ausentes: ${missing.join(", ")}. ` +
        "Copie auth-server/.env.example para auth-server/.env (ou cadastre no painel do host)."
    );
  }

  let redirectUrl;
  try {
    redirectUrl = new URL(redirectUri);
  } catch (_err) {
    throw new Error("DISCORD_REDIRECT_URI invalida (use a URL completa, ex.: https://seu-host/oauth/callback).");
  }
  if (redirectUrl.protocol !== "https:" && redirectUrl.protocol !== "http:") {
    throw new Error("DISCORD_REDIRECT_URI precisa usar http ou https.");
  }

  const allowedRaw = get("ALLOWED_ORIGINS");
  const allowedOrigins = new Set();
  for (const item of (allowedRaw ? allowedRaw.split(",") : DEFAULT_ALLOWED_ORIGINS)) {
    const value = item.trim();
    if (!value) continue;
    try {
      allowedOrigins.add(new URL(value).origin);
    } catch (_err) {
      throw new Error(`ALLOWED_ORIGINS contem uma origem invalida: ${value}`);
    }
  }

  const publicSiteRaw = get("PUBLIC_SITE_URL", DEFAULT_SITE_URL);
  let publicUrl;
  try {
    publicUrl = new URL(publicSiteRaw);
  } catch (_err) {
    throw new Error("PUBLIC_SITE_URL invalida.");
  }
  allowedOrigins.add(publicUrl.origin);
  const publicSiteUrl = `${publicUrl.origin}${publicUrl.pathname || "/"}`;

  const portRaw = get("PORT") || get("SERVER_PORT") || "8787";
  const port = Number.parseInt(portRaw, 10);
  if (!Number.isInteger(port) || port <= 0 || port > 65535) {
    throw new Error(`PORT invalida: ${portRaw}`);
  }

  const dbPathRaw = get("DB_PATH");
  const dbPath = dbPathRaw ? resolve(process.cwd(), dbPathRaw) : resolve(HERE, "data", "store.json");

  // Sincronizacao opcional com o GitHub (blob criptografado como novo commit).
  const githubToken = get("GITHUB_TOKEN");
  const githubRepo = get("GITHUB_REPO", DEFAULT_GITHUB_REPO);
  const githubBranch = get("GITHUB_BRANCH", DEFAULT_GITHUB_BRANCH);
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(githubRepo)) {
    throw new Error("GITHUB_REPO invalido (use o formato usuario/repositorio).");
  }
  if (!/^[A-Za-z0-9._/-]+$/.test(githubBranch)) {
    throw new Error("GITHUB_BRANCH invalido.");
  }
  const debounceRaw = get("GITHUB_SYNC_DEBOUNCE_SECONDS", "20");
  const debounceSeconds = Number(debounceRaw);
  if (!Number.isFinite(debounceSeconds) || debounceSeconds < 0 || debounceSeconds > 3600) {
    throw new Error("GITHUB_SYNC_DEBOUNCE_SECONDS invalido (use um numero entre 0 e 3600).");
  }

  // Sincronizacao das preferencias de voz salvas no site com o bot (opcional).
  const botSyncSecret = get("BOT_SYNC_SECRET");
  if (botSyncSecret && (botSyncSecret.length < 16 || botSyncSecret.length > 512)) {
    throw new Error(
      "BOT_SYNC_SECRET invalido (use de 16 a 512 caracteres, ou deixe vazio para desativar)."
    );
  }

  return {
    clientId,
    clientSecret,
    redirectUri,
    adminUsername,
    adminPassword,
    allowedOrigins,
    publicSiteUrl,
    publicOrigin: publicUrl.origin,
    dbPath,
    port,
    host: get("HOST", "0.0.0.0"),
    githubToken,
    githubRepo,
    githubBranch,
    githubSyncDebounceMs: Math.round(debounceSeconds * 1000),
    botSyncSecret,
  };
}

function normalizeReturnTo(candidate, config) {
  const raw = typeof candidate === "string" && candidate.trim() ? candidate.trim() : config.publicSiteUrl;
  let url;
  try {
    url = new URL(raw);
  } catch (_err) {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  if (!config.allowedOrigins.has(url.origin)) return null;
  // Na mesma origem do site público, só aceita caminhos dentro da pasta do site.
  if (url.origin === config.publicOrigin) {
    const base = new URL(config.publicSiteUrl);
    const prefix = base.pathname.endsWith("/")
      ? base.pathname
      : base.pathname.replace(/[^/]*$/, "");
    if (!url.pathname.startsWith(prefix)) return null;
  }
  return `${url.origin}${url.pathname || "/"}`;
}

/* ---------------------------------------------------------- respostas HTTP */
function baseHeaders(res) {
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader("Cache-Control", "no-store");
}

function sendJson(res, status, payload) {
  if (res.writableEnded) return;
  baseHeaders(res);
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(body),
  });
  res.end(body);
}

function htmlPage(title, content, siteUrl) {
  return `<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)} — ${BOT_NAME}</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px;
    background: radial-gradient(circle at 20% 0%, #1c2340 0%, #0d0f17 55%) fixed; color: #eef1f8;
    font-family: "Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif; }
  main { width: 100%; max-width: 520px; background: #1b2030; border: 1px solid #2a3147;
    border-radius: 14px; padding: 26px; box-shadow: 0 18px 50px rgba(0, 0, 0, .45); }
  h1 { margin: 0 0 10px; font-size: 20px; }
  p { margin: 0 0 10px; color: #b7c0d8; line-height: 1.5; }
  a { color: #aab4ff; }
</style>
</head>
<body><main>${content}<p><a href="${escapeHtml(siteUrl || DEFAULT_SITE_URL)}">Voltar para o ${BOT_NAME}</a></p></main></body>
</html>`;
}

function sendHtml(res, status, html) {
  if (res.writableEnded) return;
  baseHeaders(res);
  res.writeHead(status, { "Content-Type": "text/html; charset=utf-8" });
  res.end(html);
}

function sendErrorPage(res, status, title, message, siteUrl) {
  sendHtml(
    res,
    status,
    htmlPage(title, `<h1>${escapeHtml(title)}</h1><p>${escapeHtml(message)}</p>`, siteUrl)
  );
}

function sendRedirect(res, location) {
  baseHeaders(res);
  res.writeHead(302, { Location: location });
  res.end();
}

async function readJsonBody(req) {
  return new Promise((resolvePromise, rejectPromise) => {
    let size = 0;
    let tooLarge = false;
    const chunks = [];
    req.on("data", (chunk) => {
      if (tooLarge) return;
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        tooLarge = true;
        rejectPromise(httpError(413, "Corpo da requisicao muito grande."));
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (tooLarge) return;
      const text = Buffer.concat(chunks).toString("utf8").trim();
      if (!text) return resolvePromise({});
      try {
        const parsed = JSON.parse(text);
        resolvePromise(isObject(parsed) ? parsed : {});
      } catch (_err) {
        rejectPromise(httpError(400, "JSON invalido."));
      }
    });
    req.on("error", (error) => rejectPromise(error));
  });
}

function bearerToken(req) {
  const header = req.headers && (req.headers.authorization || req.headers.Authorization);
  const match = /^Bearer\s+([A-Za-z0-9._~-]{16,512})$/.exec(String(header || ""));
  return match ? match[1] : null;
}

async function fetchDiscordJson(fetchImpl, url, options) {
  const response = await fetchImpl(url, options);
  let data = null;
  try {
    data = await response.json();
  } catch (_err) {
    data = null;
  }
  return { ok: Boolean(response.ok), status: response.status, data };
}

/* --------------------------------------------------- preferencias de voz */
export const PREFERENCE_MODES = ["edge", "gtts", "espeak"];
const PREFERENCE_FIELDS = {
  edge: ["voice", "speaking_rate", "pitch", "volume"],
  gtts: ["voice", "speaking_rate"],
  espeak: ["voice", "speaking_rate"],
};
const PREFERENCE_VOICE_RE = /^[A-Za-z0-9_-]{1,80}$/;
const PREFERENCE_RATE_RANGE = {
  edge: [0.25, 4],
  gtts: [0.25, 4],
  espeak: [80, 450],
};
const PREFERENCE_PITCH_RANGE = [-50, 50];
const PREFERENCE_VOLUME_RANGE = [-90, 100];

function emptyPreferences() {
  return {
    mode: null,
    presets: {
      edge: { voice: null, speaking_rate: null, pitch: null, volume: null },
      gtts: { voice: null, speaking_rate: null },
      espeak: { voice: null, speaking_rate: null },
    },
  };
}

/** Le do banco (inclusive formato antigo/parcial) e devolve sempre o formato completo. */
function normalizeStoredPreferences(raw) {
  const result = emptyPreferences();
  if (!isObject(raw)) return result;
  if (typeof raw.mode === "string" && PREFERENCE_MODES.includes(raw.mode)) result.mode = raw.mode;
  const presets = isObject(raw.presets) ? raw.presets : {};
  for (const mode of PREFERENCE_MODES) {
    const source = isObject(presets[mode]) ? presets[mode] : {};
    for (const field of PREFERENCE_FIELDS[mode]) {
      const value = source[field];
      if (value === null || value === undefined) continue;
      if (field === "voice") {
        if (typeof value === "string" && PREFERENCE_VOICE_RE.test(value)) {
          result.presets[mode].voice = value;
        }
      } else if (field === "speaking_rate") {
        const [low, high] = PREFERENCE_RATE_RANGE[mode];
        if (typeof value === "number" && Number.isFinite(value) && value >= low && value <= high) {
          result.presets[mode].speaking_rate = value;
        }
      } else if (field === "pitch") {
        if (
          Number.isInteger(value) &&
          value >= PREFERENCE_PITCH_RANGE[0] &&
          value <= PREFERENCE_PITCH_RANGE[1]
        ) {
          result.presets[mode].pitch = value;
        }
      } else if (field === "volume") {
        if (
          Number.isInteger(value) &&
          value >= PREFERENCE_VOLUME_RANGE[0] &&
          value <= PREFERENCE_VOLUME_RANGE[1]
        ) {
          result.presets[mode].volume = value;
        }
      }
    }
  }
  return result;
}

/**
 * Valida o corpo de PUT /api/me/preferences. Campos ausentes = manter; null ou
 * "" = resetar. Retorna { ok: false, error } (400) ou { ok: true, update }.
 */
function parsePreferencesUpdate(body) {
  if (!isObject(body)) return { ok: false, error: "corpo invalido" };
  for (const key of Object.keys(body)) {
    if (key !== "mode" && key !== "presets") {
      return { ok: false, error: `campo desconhecido: ${key}` };
    }
  }
  const update = { mode: undefined, presets: {} };

  if (Object.prototype.hasOwnProperty.call(body, "mode")) {
    const rawMode = body.mode;
    if (rawMode === null) {
      update.mode = null;
    } else if (typeof rawMode === "string") {
      const mode = rawMode.trim();
      if (!mode) update.mode = null;
      else if (PREFERENCE_MODES.includes(mode)) update.mode = mode;
      else return { ok: false, error: `modo desconhecido: ${rawMode}` };
    } else {
      return { ok: false, error: "mode invalido" };
    }
  }

  if (Object.prototype.hasOwnProperty.call(body, "presets")) {
    const rawPresets = body.presets;
    if (!isObject(rawPresets)) return { ok: false, error: "presets invalido" };
    for (const [mode, rawPreset] of Object.entries(rawPresets)) {
      if (!PREFERENCE_MODES.includes(mode)) {
        return { ok: false, error: `modo desconhecido em presets: ${mode}` };
      }
      if (!isObject(rawPreset)) return { ok: false, error: `presets.${mode} invalido` };
      const fields = {};
      for (const [field, rawValue] of Object.entries(rawPreset)) {
        if (!PREFERENCE_FIELDS[mode].includes(field)) {
          return { ok: false, error: `campo desconhecido em presets.${mode}: ${field}` };
        }
        if (rawValue === null || rawValue === "") {
          fields[field] = null;
          continue;
        }
        if (field === "voice") {
          if (typeof rawValue !== "string") {
            return { ok: false, error: `presets.${mode}.voice invalido` };
          }
          const voice = rawValue.trim();
          if (!voice) {
            fields.voice = null;
          } else if (PREFERENCE_VOICE_RE.test(voice)) {
            fields.voice = voice;
          } else {
            return {
              ok: false,
              error: `presets.${mode}.voice invalido (use letras, numeros, _ ou -, ate 80 caracteres)`,
            };
          }
        } else if (field === "speaking_rate") {
          const [low, high] = PREFERENCE_RATE_RANGE[mode];
          if (typeof rawValue !== "number" || !Number.isFinite(rawValue)) {
            return { ok: false, error: `presets.${mode}.speaking_rate invalido (use um numero)` };
          }
          if (rawValue < low || rawValue > high) {
            return {
              ok: false,
              error: `presets.${mode}.speaking_rate fora da faixa (${low} a ${high})`,
            };
          }
          fields.speaking_rate = rawValue;
        } else if (field === "pitch") {
          if (!Number.isInteger(rawValue)) {
            return { ok: false, error: `presets.${mode}.pitch invalido (use um inteiro)` };
          }
          if (rawValue < PREFERENCE_PITCH_RANGE[0] || rawValue > PREFERENCE_PITCH_RANGE[1]) {
            return {
              ok: false,
              error: `presets.${mode}.pitch fora da faixa (${PREFERENCE_PITCH_RANGE[0]} a ${PREFERENCE_PITCH_RANGE[1]})`,
            };
          }
          fields.pitch = rawValue;
        } else if (field === "volume") {
          if (!Number.isInteger(rawValue)) {
            return { ok: false, error: `presets.${mode}.volume invalido (use um inteiro)` };
          }
          if (rawValue < PREFERENCE_VOLUME_RANGE[0] || rawValue > PREFERENCE_VOLUME_RANGE[1]) {
            return {
              ok: false,
              error: `presets.${mode}.volume fora da faixa (${PREFERENCE_VOLUME_RANGE[0]} a ${PREFERENCE_VOLUME_RANGE[1]})`,
            };
          }
          fields.volume = rawValue;
        }
      }
      update.presets[mode] = fields;
    }
  }
  return { ok: true, update };
}

function mergePreferences(current, update) {
  const next = normalizeStoredPreferences(current);
  if (update.mode !== undefined) next.mode = update.mode;
  for (const [mode, fields] of Object.entries(update.presets || {})) {
    for (const [field, value] of Object.entries(fields)) {
      next.presets[mode][field] = value;
    }
  }
  return next;
}

function preferencesEqual(a, b) {
  return (
    JSON.stringify(normalizeStoredPreferences(a)) === JSON.stringify(normalizeStoredPreferences(b))
  );
}

/* ------------------------------------------------------------ OAuth: início */
function handleOAuthStart(req, res, url, config, db) {
  const flow = url.searchParams.get("flow") === "bot_invite" ? "bot_invite" : "login";
  const returnTo = normalizeReturnTo(url.searchParams.get("return_to") || "", config);
  if (!returnTo) {
    sendErrorPage(
      res,
      400,
      "Endereço de retorno inválido",
      "O endereço de retorno (return_to) não pertence a uma origem permitida no servidor de login.",
      config.publicSiteUrl
    );
    return;
  }

  const state = randomBytes(32).toString("hex");
  const verifier = randomBytes(32).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const now = Date.now();
  const guildId = flow === "bot_invite" ? sanitizeGuildId(url.searchParams.get("guild_id")) : "";
  const guildName = flow === "bot_invite" ? sanitizeShortText(url.searchParams.get("guild_name") || "", 100) : "";

  db.putPending(state, {
    state,
    verifier,
    flow,
    guildId,
    guildName,
    returnTo,
    userAgent: sanitizeShortText(String((req.headers && req.headers["user-agent"]) || ""), 200),
    createdAt: now,
    expiresAt: now + PENDING_TTL_MS,
  });

  const params = new URLSearchParams({
    client_id: config.clientId,
    response_type: "code",
    redirect_uri: config.redirectUri,
    scope: flow === "bot_invite" ? SCOPES_BOT_INVITE : SCOPES_LOGIN,
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  if (flow === "bot_invite") {
    params.set("permissions", BOT_PERMISSIONS);
    if (guildId) {
      params.set("guild_id", guildId);
      params.set("disable_guild_select", "true");
    }
  }
  sendRedirect(res, `${DISCORD_AUTHORIZE_URL}?${params.toString()}`);
}

/* --------------------------------------------------------- OAuth: callback */
async function handleOAuthCallback(req, res, url, config, db, fetchImpl, githubSync) {
  const siteUrl = config.publicSiteUrl;
  const state = url.searchParams.get("state") || "";
  const pending = /^[a-f0-9]{64}$/.test(state) ? db.takePending(state) : null;
  if (!pending || pending.state !== state) {
    sendErrorPage(
      res,
      400,
      "state inválido",
      "A resposta do Discord não corresponde a esta sessão (state inválido ou expirado). Volte ao site e clique em Entrar com Discord novamente.",
      siteUrl
    );
    return;
  }
  const returnSite = pending.returnTo || siteUrl;

  const iss = url.searchParams.get("iss") || "";
  if (iss !== DISCORD_ISSUER) {
    sendErrorPage(
      res,
      400,
      "issuer inválido",
      "A resposta não veio do Discord (issuer inválido).",
      returnSite
    );
    return;
  }

  const oauthError = url.searchParams.get("error");
  if (oauthError) {
    const description = sanitizeShortText(
      url.searchParams.get("error_description") || oauthError,
      300
    );
    sendErrorPage(
      res,
      400,
      "Autorização cancelada",
      `O Discord não concluiu a autorização: ${description}`,
      returnSite
    );
    return;
  }

  const code = url.searchParams.get("code") || "";
  if (!code) {
    sendErrorPage(res, 400, "Código ausente", "O Discord não retornou o parâmetro code.", returnSite);
    return;
  }
  if (Number.isFinite(pending.expiresAt) && pending.expiresAt <= Date.now()) {
    sendErrorPage(res, 400, "state inválido", "A sessão de login expirou. Tente novamente.", returnSite);
    return;
  }

  // 1) Troca o código pelo token usando o Client Secret apenas no servidor.
  let tokenResult;
  try {
    tokenResult = await fetchDiscordJson(fetchImpl, DISCORD_TOKEN_URL, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: config.clientId,
        client_secret: config.clientSecret,
        grant_type: "authorization_code",
        code,
        redirect_uri: config.redirectUri,
        code_verifier: pending.verifier,
      }).toString(),
    });
  } catch (error) {
    console.error(`[legere-auth] falha de rede ao trocar code: ${error.message}`);
    sendErrorPage(res, 502, "falha ao trocar o code", "Não foi possível falar com o Discord.", returnSite);
    return;
  }
  const tokenData = tokenResult.data;
  if (!tokenResult.ok || !isObject(tokenData) || typeof tokenData.access_token !== "string" || !tokenData.access_token) {
    const detail = isObject(tokenData) && (tokenData.error_description || tokenData.error)
      ? String(tokenData.error_description || tokenData.error).slice(0, 200)
      : `HTTP ${tokenResult.status}`;
    console.error(`[legere-auth] token exchange recusado: ${detail}`);
    sendErrorPage(res, 502, "falha ao trocar o code", "O Discord recusou a troca do código OAuth2.", returnSite);
    return;
  }
  const accessToken = tokenData.access_token;
  const authHeaders = { Authorization: `Bearer ${accessToken}` };

  // 2) Perfil, escopos reais (/oauth2/@me) e servidores.
  let userResult;
  try {
    userResult = await fetchDiscordJson(fetchImpl, `${DISCORD_API_BASE}/users/@me`, {
      headers: authHeaders,
      cache: "no-store",
    });
  } catch (error) {
    console.error(`[legere-auth] falha ao buscar /users/@me: ${error.message}`);
    sendErrorPage(res, 502, "falha ao buscar o perfil", "Não foi possível consultar o perfil no Discord.", returnSite);
    return;
  }
  const user = userResult.data;
  const userId = isObject(user) ? toIdString(user.id) : "";
  if (!userResult.ok || !isObject(user) || !/^\d{1,25}$/.test(userId)) {
    sendErrorPage(res, 502, "falha ao buscar o perfil", "O Discord não retornou um perfil válido.", returnSite);
    return;
  }

  let authInfo = null;
  try {
    const authResult = await fetchDiscordJson(fetchImpl, `${DISCORD_API_BASE}/oauth2/@me`, {
      headers: authHeaders,
      cache: "no-store",
    });
    if (authResult.ok && isObject(authResult.data)) authInfo = authResult.data;
  } catch (_err) {
    authInfo = null;
  }
  const appId = authInfo && isObject(authInfo.application) ? toIdString(authInfo.application.id) : "";
  if (appId && appId !== config.clientId) {
    sendErrorPage(
      res,
      400,
      "aplicativo incorreto",
      "O token retornado pertence a outro aplicativo do Discord, não ao Legere Bot.",
      returnSite
    );
    return;
  }

  let scopes = normalizeScopes(
    authInfo && Array.isArray(authInfo.scopes) ? authInfo.scopes : tokenData.scope
  );
  if (pending.flow === "bot_invite") {
    scopes = normalizeScopes(["bot", "applications.commands", ...scopes]);
  }

  const existingUser = db.getUser(userId);
  let guilds = [];
  let manageableGuilds = [];
  let guildsLoaded = false;
  if (scopes.includes("guilds")) {
    try {
      const guildResult = await fetchDiscordJson(fetchImpl, `${DISCORD_API_BASE}/users/@me/guilds`, {
        headers: authHeaders,
        cache: "no-store",
      });
      if (guildResult.ok && Array.isArray(guildResult.data)) {
        guildsLoaded = true;
        const normalized = guildResult.data.map(normalizeGuild).filter(Boolean);
        guilds = normalized.map((guild) => ({
          id: guild.id,
          name: guild.name,
          icon: guild.icon,
          owner: guild.owner,
          permissions: guild.permissions,
          manageable: guild.manageable,
        }));
        manageableGuilds = normalized
          .filter((guild) => guild.manageable)
          .map((guild) => ({ id: guild.id, name: guild.name || "" }));
      }
    } catch (_err) {
      guildsLoaded = false;
    }
  }
  let guildsFromCache = false;
  if (!guildsLoaded) {
    const cachedGuilds = existingUser && Array.isArray(existingUser.lastGuilds) ? existingUser.lastGuilds : [];
    const cachedManageable =
      existingUser && Array.isArray(existingUser.lastManageableGuilds) ? existingUser.lastManageableGuilds : [];
    guilds = cachedGuilds;
    manageableGuilds = cachedManageable;
    guildsFromCache = cachedGuilds.length > 0 || cachedManageable.length > 0;
  }

  const now = Date.now();
  const nowIso = new Date(now).toISOString();
  const verifyKey =
    existingUser && typeof existingUser.verifyKey === "string" && existingUser.verifyKey
      ? existingUser.verifyKey
      : generateVerifyKey();

  const botGuildId =
    pending.flow === "bot_invite"
      ? pending.guildId || sanitizeGuildId(url.searchParams.get("guild_id") || "")
      : "";
  const matchedGuild = botGuildId ? guilds.find((guild) => guild.id === botGuildId) : null;
  const botGuildName = botGuildId
    ? (matchedGuild && matchedGuild.name) || pending.guildName || null
    : null;
  const permissionsRaw = url.searchParams.get("permissions") || BOT_PERMISSIONS;
  const permissions = /^\d{1,25}$/.test(permissionsRaw) ? permissionsRaw : BOT_PERMISSIONS;

  const record = {
    id: randomUUID(),
    appId: config.clientId,
    userId,
    username: typeof user.username === "string" ? user.username : "",
    displayName:
      typeof user.global_name === "string" && user.global_name
        ? user.global_name
        : typeof user.username === "string"
          ? user.username
          : "",
    avatar: typeof user.avatar === "string" && user.avatar ? user.avatar : null,
    email: typeof user.email === "string" && user.email ? user.email : null,
    verifyKey,
    scopes,
    permissions: pending.flow === "bot_invite" ? permissions : null,
    botGuildId: botGuildId || null,
    botGuildName,
    guilds,
    manageableGuilds,
    guildsFromCache,
    profile: buildProfileDetails(user),
    rawUser: user,
    rawAuth: authInfo,
    source: pending.flow === "bot_invite" ? "bot_invite" : "login",
    acceptedAt: nowIso,
    loginAt: nowIso,
    authorizedAt: nowIso,
    userAgent: pending.userAgent || sanitizeShortText(String((req.headers && req.headers["user-agent"]) || ""), 200),
    issuer: DISCORD_ISSUER,
    authMethod: "server",
  };

  db.insertAuthorization(record, { verifyKey, nowIso, guilds, manageableGuilds });
  // Agendar (com debounce) o commit do blob criptografado no GitHub, se configurado.
  if (githubSync) githubSync.notifyChange();

  // 3) Handoff de uso único para o site trocar por uma sessão (sem cookies de terceiros).
  const handoffCode = randomBytes(32).toString("base64url");
  db.putHandoff(sha256Hex(handoffCode), {
    userId,
    recordId: record.id,
    returnTo: returnSite,
    createdAt: now,
    expiresAt: now + HANDOFF_TTL_MS,
  });

  let redirectUrl;
  try {
    redirectUrl = new URL(returnSite);
  } catch (_err) {
    redirectUrl = new URL(DEFAULT_SITE_URL);
  }
  redirectUrl.searchParams.set("auth", "ok");
  redirectUrl.searchParams.set("handoff", handoffCode);
  sendRedirect(res, redirectUrl.toString());
}

/* --------------------------------------------------------------- API JSON */
async function handleApi(req, res, url, config, db, githubSync) {
  const path = url.pathname;
  const method = req.method || "GET";

  if (path === "/api/handoff" && method === "POST") {
    const body = await readJsonBody(req);
    const code = typeof body.code === "string" ? body.code.trim() : "";
    if (code.length < 20 || code.length > 200) {
      return sendJson(res, 400, { ok: false, error: "codigo de login invalido" });
    }
    const entry = db.takeHandoff(sha256Hex(code));
    if (!entry || !Number.isFinite(entry.expiresAt) || entry.expiresAt <= Date.now()) {
      return sendJson(res, 400, { ok: false, error: "codigo de login invalido ou expirado" });
    }
    const record = db.findAuthorization(entry.recordId);
    if (!record) {
      return sendJson(res, 400, { ok: false, error: "registro de login nao encontrado" });
    }
    const token = randomBytes(32).toString("base64url");
    const now = Date.now();
    const expiresAt = now + SESSION_TTL_MS;
    db.createSession(sha256Hex(token), {
      userId: entry.userId,
      recordId: entry.recordId,
      createdAt: now,
      expiresAt,
    });
    return sendJson(res, 200, {
      ok: true,
      token,
      expiresAt: new Date(expiresAt).toISOString(),
      record,
    });
  }

  if (path === "/api/me" && method === "GET") {
    const token = bearerToken(req);
    const session = token ? db.getSession(sha256Hex(token)) : null;
    if (!session) return sendJson(res, 401, { ok: false, error: "sessao invalida ou expirada" });
    const record = db.findAuthorization(session.recordId);
    if (!record) return sendJson(res, 404, { ok: false, error: "registro de login nao encontrado" });
    const user = db.getUser(session.userId);
    if (user && user.verifyKey && !record.verifyKey) record.verifyKey = user.verifyKey;
    return sendJson(res, 200, {
      ok: true,
      record,
      expiresAt: new Date(session.expiresAt).toISOString(),
    });
  }

  if (path === "/api/me/preferences" && method === "GET") {
    const token = bearerToken(req);
    const session = token ? db.getSession(sha256Hex(token)) : null;
    if (!session) return sendJson(res, 401, { ok: false, error: "sessao invalida ou expirada" });
    const entry = db.getPreferences(session.userId);
    return sendJson(res, 200, {
      ok: true,
      revision: entry && Number.isFinite(entry.rev) ? entry.rev : 0,
      preferences: normalizeStoredPreferences(entry),
      updatedAt: entry && entry.updatedAt ? entry.updatedAt : null,
    });
  }

  if (path === "/api/me/preferences" && method === "PUT") {
    const token = bearerToken(req);
    const session = token ? db.getSession(sha256Hex(token)) : null;
    if (!session) return sendJson(res, 401, { ok: false, error: "sessao invalida ou expirada" });
    const body = await readJsonBody(req);
    const parsed = parsePreferencesUpdate(body);
    if (!parsed.ok) return sendJson(res, 400, { ok: false, error: parsed.error });
    const currentEntry = db.getPreferences(session.userId);
    const current = normalizeStoredPreferences(currentEntry);
    const next = mergePreferences(currentEntry, parsed.update);
    if (preferencesEqual(current, next)) {
      return sendJson(res, 200, {
        ok: true,
        unchanged: true,
        revision: currentEntry && Number.isFinite(currentEntry.rev) ? currentEntry.rev : 0,
        preferences: current,
        updatedAt: currentEntry && currentEntry.updatedAt ? currentEntry.updatedAt : null,
      });
    }
    const entry = db.putPreferences(session.userId, {
      mode: next.mode,
      presets: next.presets,
      updatedAt: new Date().toISOString(),
    });
    return sendJson(res, 200, {
      ok: true,
      unchanged: false,
      revision: entry.rev,
      preferences: normalizeStoredPreferences(entry),
      updatedAt: entry.updatedAt,
    });
  }

  if (path === "/api/bot/preferences" && method === "GET") {
    if (!config.botSyncSecret) {
      return sendJson(res, 503, {
        ok: false,
        error: "sincronizacao de preferencias desativada (defina BOT_SYNC_SECRET no servidor)",
      });
    }
    const provided = req.headers["x-bot-secret"];
    const headerValue = Array.isArray(provided) ? provided[0] : provided;
    if (
      typeof headerValue !== "string" ||
      !headerValue ||
      !secureEqual(headerValue, config.botSyncSecret)
    ) {
      return sendJson(res, 401, { ok: false, error: "segredo do bot invalido" });
    }
    const sinceRaw = url.searchParams.get("since") ?? "0";
    if (!/^\d{1,15}$/.test(sinceRaw)) {
      return sendJson(res, 400, { ok: false, error: "since invalido (use um inteiro >= 0)" });
    }
    const since = Number(sinceRaw);
    return sendJson(res, 200, {
      ok: true,
      revision: db.getPrefsRevision(),
      preferences: db.listPreferencesSince(since).map((entry) => ({
        userId: entry.userId,
        rev: entry.rev,
        updatedAt: entry.updatedAt || null,
        ...normalizeStoredPreferences(entry),
      })),
    });
  }

  if (path === "/api/logout" && method === "POST") {
    const token = bearerToken(req);
    if (token) db.deleteSession(sha256Hex(token));
    return sendJson(res, 200, { ok: true });
  }

  if (path === "/api/admin/login" && method === "POST") {
    const body = await readJsonBody(req);
    const username = typeof body.username === "string" ? body.username : "";
    const password = typeof body.password === "string" ? body.password : "";
    const okUser = secureEqual(username, config.adminUsername);
    const okPass = secureEqual(password, config.adminPassword);
    if (!okUser || !okPass) {
      return sendJson(res, 401, { ok: false, error: "usuario ou senha administrativos invalidos" });
    }
    const token = randomBytes(32).toString("base64url");
    const now = Date.now();
    const expiresAt = now + ADMIN_SESSION_TTL_MS;
    db.createAdminSession(sha256Hex(token), { createdAt: now, expiresAt });
    return sendJson(res, 200, {
      ok: true,
      token,
      expiresAt: new Date(expiresAt).toISOString(),
    });
  }

  if (path === "/api/admin/records" && method === "GET") {
    const token = bearerToken(req);
    const session = token ? db.getAdminSession(sha256Hex(token)) : null;
    if (!session) return sendJson(res, 401, { ok: false, error: "sessao administrativa invalida ou expirada" });
    return sendJson(res, 200, {
      ok: true,
      version: 1,
      generatedAt: new Date().toISOString(),
      application: { id: config.clientId, name: BOT_NAME },
      records: db.listAuthorizations().slice().reverse(),
      users: db.listUsers(),
      github: githubSync ? githubSync.snapshot() : { enabled: false, state: "disabled" },
    });
  }

  if (path === "/api/admin/sync" && method === "POST") {
    const token = bearerToken(req);
    const session = token ? db.getAdminSession(sha256Hex(token)) : null;
    if (!session) return sendJson(res, 401, { ok: false, error: "sessao administrativa invalida ou expirada" });
    if (!githubSync || !githubSync.enabled) {
      return sendJson(res, 400, {
        ok: false,
        error: "sincronizacao com o GitHub desativada (defina GITHUB_TOKEN no servidor)",
      });
    }
    const result = await githubSync.syncNow("manual");
    if (result.state === "error") {
      return sendJson(res, 502, {
        ok: false,
        error: result.lastError || "falha ao sincronizar com o GitHub",
        github: result,
      });
    }
    return sendJson(res, 200, { ok: true, github: result });
  }

  return sendJson(res, 404, { ok: false, error: "rota nao encontrada" });
}

/* ---------------------------------------------------------------- servidor */
export function createAuthServer({ env = process.env, fetchImpl = globalThis.fetch, dbPath } = {}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("fetch indisponivel: use Node.js 18+ ou informe fetchImpl.");
  }
  const config = loadConfig(env);
  if (dbPath) config.dbPath = resolve(String(dbPath));
  const db = new JsonAuthDb(config.dbPath);
  db.prune();
  const githubSync = createGithubSync({ config, db, fetchImpl });

  const handler = async (req, res) => {
    const method = req.method || "GET";
    let url;
    try {
      url = new URL(req.url || "/", `http://${req.headers.host || "localhost"}`);
    } catch (_err) {
      return sendJson(res, 400, { ok: false, error: "URL invalida" });
    }

    const origin = req.headers.origin;
    if (origin) {
      if (!config.allowedOrigins.has(origin)) {
        if (url.pathname.startsWith("/api/")) {
          return sendJson(res, 403, { ok: false, error: "origem nao permitida" });
        }
      } else {
        res.setHeader("Access-Control-Allow-Origin", origin);
        res.setHeader("Vary", "Origin");
        res.setHeader("Access-Control-Allow-Headers", "Authorization, Content-Type");
        res.setHeader("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS");
        res.setHeader("Access-Control-Max-Age", "600");
      }
    }
    if (method === "OPTIONS") {
      res.writeHead(204);
      res.end();
      return;
    }

    if (url.pathname === "/health" || url.pathname === "/") {
      if (method !== "GET") return sendJson(res, 405, { ok: false, error: "metodo nao permitido" });
      const github = githubSync.snapshot();
      return sendJson(res, 200, {
        ok: true,
        service: "legere-auth",
        time: new Date().toISOString(),
        github: {
          enabled: github.enabled,
          state: github.state,
          lastSyncAt: github.lastSyncAt,
          pending: github.pending,
        },
        botSync: { enabled: Boolean(config.botSyncSecret) },
      });
    }

    if (url.pathname === "/oauth/login") {
      if (method !== "GET") return sendJson(res, 405, { ok: false, error: "metodo nao permitido" });
      return handleOAuthStart(req, res, url, config, db);
    }

    if (url.pathname === "/oauth/callback") {
      if (method !== "GET") return sendJson(res, 405, { ok: false, error: "metodo nao permitido" });
      return handleOAuthCallback(req, res, url, config, db, fetchImpl, githubSync);
    }

    if (url.pathname.startsWith("/api/")) {
      return handleApi(req, res, url, config, db, githubSync);
    }

    return sendJson(res, 404, { ok: false, error: "rota nao encontrada" });
  };

  const server = createServer((req, res) => {
    handler(req, res).catch((error) => {
      const status = error && Number.isInteger(error.statusCode) ? error.statusCode : 500;
      if (status >= 500) {
        console.error(`[legere-auth] erro interno: ${error && error.message ? error.message : error}`);
      }
      if (res.headersSent) {
        res.end();
        return;
      }
      if (req.url && req.url.startsWith("/api/")) {
        sendJson(res, status, {
          ok: false,
          error: status >= 500 ? "erro interno do servidor" : error.message,
        });
      } else {
        sendErrorPage(
          res,
          status,
          status >= 500 ? "Erro interno" : "Requisição inválida",
          status >= 500 ? "Tente novamente em instantes." : error.message,
          config.publicSiteUrl
        );
      }
    });
  });

  return { server, config, db, handler, githubSync };
}

/* ------------------------------------------------------------------ start */
const isMain =
  Boolean(process.argv[1]) && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;

if (isMain) {
  try {
    const envFile = loadDotEnv(process.env);
    if (envFile) console.log(`[legere-auth] variaveis carregadas de ${envFile}`);
    const { server, config, githubSync } = createAuthServer({ env: process.env });
    server.listen(config.port, config.host, () => {
      const base = `http://${config.host === "0.0.0.0" ? "localhost" : config.host}:${config.port}`;
      console.log(`[legere-auth] ouvindo em ${config.host}:${config.port} (${base})`);
      console.log(`[legere-auth] redirect_uri do Discord: ${config.redirectUri}`);
      console.log(`[legere-auth] origens permitidas: ${Array.from(config.allowedOrigins).join(", ")}`);
      console.log(`[legere-auth] banco: ${config.dbPath}`);
      if (githubSync.enabled) {
        console.log(
          `[legere-auth] GitHub: sincronizacao ativada (${config.githubRepo}@${config.githubBranch}, ` +
            `debounce ${config.githubSyncDebounceMs / 1000}s)`
        );
        githubSync.start();
      } else {
        console.log("[legere-auth] GitHub: sincronizacao desativada (defina GITHUB_TOKEN para ativar)");
      }
      console.log(
        config.botSyncSecret
          ? "[legere-auth] preferencias do site: sincronizacao com o bot ativada (BOT_SYNC_SECRET)"
          : "[legere-auth] preferencias do site: sincronizacao com o bot desativada (defina BOT_SYNC_SECRET)"
      );
    });
    const shutdown = () => {
      server.close(() => process.exit(0));
      setTimeout(() => process.exit(0), 3000).unref();
    };
    process.on("SIGTERM", shutdown);
    process.on("SIGINT", shutdown);
  } catch (error) {
    console.error(`[legere-auth] ERRO: ${error && error.message ? error.message : error}`);
    process.exit(1);
  }
}
