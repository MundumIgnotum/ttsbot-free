#!/usr/bin/env node
/*
 * Gera os arquivos da área administrativa criptografada do site:
 *   - docs/admin-config.js       (sal, iterações e verificador PBKDF2; SEM usuário/senha em texto claro)
 *   - docs/admin-data.enc.json   (dados JSON cifrados com AES-256-GCM)
 *
 * Uso (as credenciais vêm do ambiente e nunca são gravadas em arquivo):
 *   PowerShell:
 *     $env:ADMIN_USERNAME = "seu_usuario_admin"
 *     $env:ADMIN_PASSWORD = "sua_senha_admin_forte"
 *     node scripts/build_admin_data.mjs --input legere-admin-local.json
 *     Remove-Item Env:ADMIN_USERNAME, Env:ADMIN_PASSWORD
 *
 *   Bash:
 *     ADMIN_USERNAME=... ADMIN_PASSWORD=... node scripts/build_admin_data.mjs --input legere-admin-local.json
 *
 * Entrada (--input, opcional): JSON no formato exportado pelo painel admin
 *   { "records": [ ... ] }  ou uma lista [ ... ]
 * Também aceita a resposta de GET /api/admin/records do servidor de login
 * (auth-server/), que tem o formato { application, records, users }.
 * Os registros são normalizados (incluindo verify_key, login, servidores,
 * autorizações, permissões e User-Agent) e apenas autorizações do aplicativo
 * Legere Bot (Client ID 1587907732684410983) são aceitas.
 *
 * Sem --input, o blob é gerado com a lista de registros vazia.
 *
 * Segurança: o blob e o verificador são públicos (GitHub Pages). A senha admin
 * precisa ser forte e exclusiva; PBKDF2 (210.000 iterações) + AES-256-GCM
 * escondem os dados de quem não sabe a senha, mas não substituem um servidor.
 */
import { createCipheriv, pbkdf2Sync, randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DOCS = resolve(ROOT, "docs");
const CLIENT_ID = "1587907732684410983";
const BOT_NAME = "Legere Bot";
const AAD_PREFIX = "legere-admin-v1:";
const DEFAULT_ITERATIONS = 210000;

const HELP = `Uso: ADMIN_USERNAME=... ADMIN_PASSWORD=... node scripts/build_admin_data.mjs [opcoes]

Opcoes:
  --input <arquivo>       JSON exportado pelo painel admin ({records: [...]} ou [...])
  --config-out <arquivo>  saida do admin-config.js (padrao: docs/admin-config.js)
  --data-out <arquivo>    saida do admin-data.enc.json (padrao: docs/admin-data.enc.json)
  --iterations <n>        iteracoes do PBKDF2 (padrao e minimo: ${DEFAULT_ITERATIONS})
  -h, --help              mostra esta ajuda

As credenciais (ADMIN_USERNAME e ADMIN_PASSWORD) sao lidas apenas do ambiente.`;

function parseArgs(argv) {
  const args = {
    input: null,
    iterations: DEFAULT_ITERATIONS,
    configOut: resolve(DOCS, "admin-config.js"),
    dataOut: resolve(DOCS, "admin-data.enc.json"),
    help: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--input" || arg === "-i") {
      args.input = argv[++i];
      if (!args.input) throw new Error("--input exige um caminho de arquivo.");
    } else if (arg === "--iterations") {
      args.iterations = Number.parseInt(argv[++i], 10);
    } else if (arg === "--config-out") {
      args.configOut = resolve(argv[++i]);
    } else if (arg === "--data-out") {
      args.dataOut = resolve(argv[++i]);
    } else if (arg === "--help" || arg === "-h") {
      args.help = true;
    } else {
      throw new Error(`Argumento desconhecido: ${arg}`);
    }
  }
  if (args.help) return args;
  if (!Number.isInteger(args.iterations) || args.iterations < 100000) {
    throw new Error("--iterations deve ser um inteiro >= 100000.");
  }
  args.configOut = resolve(process.cwd(), args.configOut);
  args.dataOut = resolve(process.cwd(), args.dataOut);
  if (args.input) args.input = resolve(process.cwd(), args.input);
  return args;
}

function toIdString(value) {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(Math.trunc(value));
  return "";
}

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
  if (raw.appId && String(raw.appId) !== CLIENT_ID) return null;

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
    appId: CLIENT_ID,
    userId,
    username,
    displayName,
    avatar: typeof raw.avatar === "string" && raw.avatar ? raw.avatar : null,
    email: profileString(raw.email),
    verifyKey: normalizeVerifyKey(raw),
    scopes: Array.from(scopes).sort(),
    permissions: /^\d{1,25}$/.test(permissionsRaw) ? permissionsRaw : null,
    botGuildId,
    botGuildName:
      typeof raw.botGuildName === "string" && raw.botGuildName ? raw.botGuildName : null,
    guilds: guilds.slice(0, 200),
    guildsFromCache: typeof raw.guildsFromCache === "boolean" ? raw.guildsFromCache : null,
    // Dados detalhados do perfil: só aparecem no painel administrativo.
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

function loadRecords(inputPath) {
  if (!inputPath) return { records: [], skipped: 0, note: "sem --input (lista vazia)" };

  let parsed;
  try {
    // Remove BOM (arquivos salvos pelo PowerShell 5.1 com -Encoding utf8).
    parsed = JSON.parse(readFileSync(inputPath, "utf8").replace(/^\uFEFF/, ""));
  } catch (error) {
    throw new Error(`Nao foi possivel ler o JSON de entrada (${inputPath}): ${error.message}`);
  }

  if (parsed && !Array.isArray(parsed) && parsed.application && parsed.application.id) {
    if (String(parsed.application.id) !== CLIENT_ID) {
      throw new Error(
        `O arquivo de entrada pertence ao aplicativo ${parsed.application.id}, ` +
          `nao ao Legere Bot (${CLIENT_ID}).`
      );
    }
  }

  const rawList = Array.isArray(parsed)
    ? parsed
    : parsed && Array.isArray(parsed.records)
      ? parsed.records
      : null;
  if (!rawList) {
    throw new Error("Formato de entrada invalido: esperado {records: [...]} ou [...].");
  }

  const seen = new Map();
  let skipped = 0;
  for (const raw of rawList) {
    const record = normalizeRecord(raw);
    if (!record) {
      skipped += 1;
      continue;
    }
    const key = [
      record.userId,
      record.source,
      record.botGuildId || "",
      record.acceptedAt,
      record.id || "",
    ].join("|");
    seen.set(key, record);
  }
  return { records: Array.from(seen.values()), skipped, note: inputPath };
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) {
    process.stdout.write(`${HELP}\n`);
    return;
  }

  const username = (process.env.ADMIN_USERNAME || "").trim();
  const password = process.env.ADMIN_PASSWORD || "";
  if (!username || !password) {
    process.stderr.write(
      "Erro: defina ADMIN_USERNAME e ADMIN_PASSWORD no ambiente antes de rodar o script.\n\n" +
        `${HELP}\n`
    );
    process.exitCode = 1;
    return;
  }

  const { records, skipped, note } = loadRecords(args.input);
  const generatedAt = new Date().toISOString();
  const payload = {
    version: 1,
    generatedAt,
    application: { id: CLIENT_ID, name: BOT_NAME },
    records,
  };

  const salt = randomBytes(16);
  const iv = randomBytes(12);
  const iterations = args.iterations;
  const derived = pbkdf2Sync(
    Buffer.from(`${username}\u0000${password}`, "utf8"),
    salt,
    iterations,
    64,
    "sha256"
  );
  const aesKey = derived.subarray(0, 32);
  const verifier = derived.subarray(32, 64);

  const cipher = createCipheriv("aes-256-gcm", aesKey, iv);
  cipher.setAAD(Buffer.from(`${AAD_PREFIX}${iterations}`, "utf8"));
  const ciphertext = Buffer.concat([
    cipher.update(JSON.stringify(payload), "utf8"),
    cipher.final(),
  ]);
  const tag = cipher.getAuthTag();
  const data = Buffer.concat([ciphertext, tag]);

  const encryptedBlob = {
    version: 1,
    alg: "AES-256-GCM",
    kdf: "PBKDF2-SHA256",
    iterations,
    salt: salt.toString("base64"),
    iv: iv.toString("base64"),
    data: data.toString("base64"),
  };

  const config = {
    version: 1,
    kdf: "PBKDF2-SHA256",
    iterations,
    salt: salt.toString("base64"),
    verifier: verifier.toString("base64"),
    dataUrl: "admin-data.enc.json",
  };
  const configJs = `/* Gerado por scripts/build_admin_data.mjs — nao contem usuario nem senha em texto claro. */\nwindow.LEGERE_ADMIN_CONFIG = Object.freeze(${JSON.stringify(config, null, 2)});\n`;

  writeFileSync(args.configOut, configJs, "utf8");
  writeFileSync(args.dataOut, `${JSON.stringify(encryptedBlob, null, 2)}\n`, "utf8");

  process.stdout.write(
    `[ok] ${args.dataOut} (${records.length} registro(s), ${skipped} ignorado(s); entrada: ${note})\n` +
      `[ok] ${args.configOut} (PBKDF2-SHA256, ${iterations} iteracoes, AES-256-GCM)\n` +
      "     Nenhum usuario/senha foi gravado em texto claro.\n"
  );
}

try {
  main();
} catch (error) {
  process.stderr.write(`Erro: ${error && error.message ? error.message : error}\n`);
  process.exitCode = 1;
}
