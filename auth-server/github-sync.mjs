/*
 * Sincronizacao do banco do servidor de login com o repositorio do GitHub.
 *
 * Quando GITHUB_TOKEN esta configurado, o servidor:
 *   1. Le docs/admin-config.js do repositorio (sal, iteracoes e verificador PBKDF2);
 *   2. Deriva a mesma chave AES-256-GCM a partir de ADMIN_USERNAME/ADMIN_PASSWORD e
 *      confere o verificador (se as credenciais nao baterem, nada e commitado);
 *   3. Criptografa todos os registros no mesmo formato de docs/admin-data.enc.json;
 *   4. Se o blob remoto ja tiver os mesmos registros (comparando o digest do
 *      conteudo descriptografado), nao faz commit;
 *   5. Caso contrario, cria UM commit no branch configurado alterando apenas
 *      docs/admin-data.enc.json, via GitHub Git Data API (blob + tree + commit + ref).
 *
 * O docs/admin-config.js NAO e alterado (sal/verificador continuam os mesmos),
 * entao o painel admin do site continua descriptografando o blob sem cache
 * quebrado. Nenhum token do GitHub e gravado no banco ou em logs.
 *
 * Sem dependencias externas: Node.js 18+ (fetch global, node:crypto).
 */
import { createCipheriv, createDecipheriv, createHash, pbkdf2Sync, randomBytes, timingSafeEqual } from "node:crypto";

export const AAD_PREFIX = "legere-admin-v1:";
export const DEFAULT_GITHUB_REPO = "MundumIgnotum/ttsbot-free";
export const DEFAULT_GITHUB_BRANCH = "main";
export const ADMIN_CONFIG_PATH = "docs/admin-config.js";
export const ADMIN_DATA_PATH = "docs/admin-data.enc.json";
export const GITHUB_API_BASE = "https://api.github.com";

const MAX_GUILDS = 200;
const REQUEST_TIMEOUT_MS = 20000;
const MAX_COMMIT_ATTEMPTS = 3;

/* ------------------------------------------------------------- utilidades */
function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function sha256Hex(value) {
  return createHash("sha256").update(String(value), "utf8").digest("hex");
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

/** Normaliza um registro igual ao scripts/build_admin_data.mjs e ao docs/admin.js. */
export function normalizeRecordForBlob(raw, clientId) {
  if (!isObject(raw)) return null;
  if (raw.appId && String(raw.appId) !== clientId) return null;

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
      if (!isObject(guild)) continue;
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
    appId: clientId,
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
    guilds: guilds.slice(0, MAX_GUILDS),
    guildsFromCache: typeof raw.guildsFromCache === "boolean" ? raw.guildsFromCache : null,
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

/** Normaliza, remove invalidos e deduplica (mesma chave do gerador/admin). */
export function normalizeRecordsForBlob(rawRecords, clientId) {
  const seen = new Map();
  if (!Array.isArray(rawRecords)) return [];
  for (const raw of rawRecords) {
    const record = normalizeRecordForBlob(raw, clientId);
    if (!record) continue;
    const key = [
      record.userId,
      record.source,
      record.botGuildId || "",
      record.acceptedAt,
      record.id || "",
    ].join("|");
    seen.set(key, record);
  }
  return Array.from(seen.values());
}

export function digestRecords(records) {
  return sha256Hex(JSON.stringify(records));
}

/* ----------------------------------------------------- config/admin blob */
/** Le iterations/salt/verifier de docs/admin-config.js (gerado pelo build_admin_data.mjs). */
export function parseAdminConfig(source) {
  const text = String(source || "");
  const match = /LEGERE_ADMIN_CONFIG\s*=\s*Object\.freeze\(\s*(\{[\s\S]*?\})\s*\)\s*;?/.exec(text);
  if (!match) {
    throw new Error("docs/admin-config.js invalido: LEGERE_ADMIN_CONFIG nao encontrado.");
  }
  let parsed;
  try {
    parsed = JSON.parse(match[1]);
  } catch (_err) {
    throw new Error("docs/admin-config.js invalido: objeto de configuracao ilegivel.");
  }
  if (!isObject(parsed)) {
    throw new Error("docs/admin-config.js invalido: configuracao ausente.");
  }
  const iterations = parsed.iterations;
  if (!Number.isInteger(iterations) || iterations < 100000) {
    throw new Error("docs/admin-config.js invalido: iterations precisa ser um inteiro >= 100000.");
  }
  const salt = typeof parsed.salt === "string" ? Buffer.from(parsed.salt, "base64") : Buffer.alloc(0);
  if (salt.length !== 16) {
    throw new Error("docs/admin-config.js invalido: salt precisa ter 16 bytes.");
  }
  const verifier =
    typeof parsed.verifier === "string" ? Buffer.from(parsed.verifier, "base64") : Buffer.alloc(0);
  if (verifier.length !== 32) {
    throw new Error("docs/admin-config.js invalido: verifier precisa ter 32 bytes.");
  }
  const dataUrl =
    typeof parsed.dataUrl === "string" && /^[A-Za-z0-9._-]+$/.test(parsed.dataUrl)
      ? parsed.dataUrl
      : "admin-data.enc.json";
  return {
    iterations,
    salt,
    saltBase64: parsed.salt,
    verifier,
    dataUrl,
    dataPath: `docs/${dataUrl}`,
  };
}

/** Deriva 64 bytes de "usuario\0senha": 32 bytes = chave AES-256-GCM, 32 bytes = verificador. */
export function deriveAdminKeys(username, password, salt, iterations) {
  const derived = pbkdf2Sync(
    Buffer.from(`${username}\u0000${password}`, "utf8"),
    salt,
    iterations,
    64,
    "sha256"
  );
  return { aesKey: derived.subarray(0, 32), verifier: derived.subarray(32, 64) };
}

export function verifierMatches(derivedVerifier, storedVerifier) {
  if (!Buffer.isBuffer(derivedVerifier) || !Buffer.isBuffer(storedVerifier)) return false;
  if (derivedVerifier.length !== storedVerifier.length) return false;
  return timingSafeEqual(derivedVerifier, storedVerifier);
}

/** Criptografa o payload no mesmo formato de docs/admin-data.enc.json. */
export function encryptAdminPayload(payload, { aesKey, iterations, salt, iv }) {
  const cipher = createCipheriv("aes-256-gcm", aesKey, iv);
  cipher.setAAD(Buffer.from(`${AAD_PREFIX}${iterations}`, "utf8"));
  const ciphertext = Buffer.concat([
    cipher.update(JSON.stringify(payload), "utf8"),
    cipher.final(),
  ]);
  const tag = cipher.getAuthTag();
  return {
    version: 1,
    alg: "AES-256-GCM",
    kdf: "PBKDF2-SHA256",
    iterations,
    salt: salt.toString("base64"),
    iv: iv.toString("base64"),
    data: Buffer.concat([ciphertext, tag]).toString("base64"),
  };
}

/** Descriptografa um blob remoto; lanca erro se o formato/chave nao baterem. */
export function decryptAdminBlob(blob, { aesKey, iterations, salt }) {
  if (!isObject(blob)) throw new Error("blob remoto invalido.");
  if (blob.alg !== "AES-256-GCM" || blob.kdf !== "PBKDF2-SHA256") {
    throw new Error("blob remoto com algoritmo diferente.");
  }
  if (blob.iterations !== iterations) throw new Error("blob remoto com iterations diferente.");
  if (blob.salt !== salt.toString("base64")) throw new Error("blob remoto com salt diferente.");
  const iv = typeof blob.iv === "string" ? Buffer.from(blob.iv, "base64") : Buffer.alloc(0);
  const data = typeof blob.data === "string" ? Buffer.from(blob.data, "base64") : Buffer.alloc(0);
  if (iv.length !== 12 || data.length < 17) throw new Error("blob remoto incompleto.");
  const ciphertext = data.subarray(0, data.length - 16);
  const tag = data.subarray(data.length - 16);
  const decipher = createDecipheriv("aes-256-gcm", aesKey, iv);
  decipher.setAAD(Buffer.from(`${AAD_PREFIX}${iterations}`, "utf8"));
  decipher.setAuthTag(tag);
  const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]).toString("utf8");
  return JSON.parse(plaintext);
}

/* ------------------------------------------------------------ GitHub API */
function githubError(status, message) {
  const error = new Error(message);
  error.status = status;
  return error;
}

function githubHeaders(token, accept) {
  return {
    Authorization: `Bearer ${token}`,
    Accept: accept || "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "legere-auth-server",
  };
}

function withTimeout(options) {
  if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
    return { ...options, signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) };
  }
  return options;
}

async function githubJson(fetchImpl, token, method, path, body) {
  let response;
  try {
    response = await fetchImpl(
      `${GITHUB_API_BASE}${path}`,
      withTimeout({
        method,
        headers: {
          ...githubHeaders(token),
          ...(body ? { "Content-Type": "application/json" } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
      })
    );
  } catch (error) {
    throw githubError(0, `falha de rede ao acessar a API do GitHub: ${error.message}`);
  }
  let data = null;
  try {
    data = await response.json();
  } catch (_err) {
    data = null;
  }
  if (!response.ok) {
    const detail =
      isObject(data) && typeof data.message === "string" ? data.message.slice(0, 200) : "";
    throw githubError(
      response.status,
      `GitHub API ${response.status} em ${method} ${path.split("?")[0]}${detail ? `: ${detail}` : ""}`
    );
  }
  return data;
}

async function githubRaw(fetchImpl, token, path) {
  let response;
  try {
    response = await fetchImpl(
      `${GITHUB_API_BASE}${path}`,
      withTimeout({
        method: "GET",
        headers: githubHeaders(token, "application/vnd.github.raw+json"),
      })
    );
  } catch (error) {
    throw githubError(0, `falha de rede ao acessar a API do GitHub: ${error.message}`);
  }
  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      if (isObject(data) && typeof data.message === "string") detail = data.message.slice(0, 200);
    } catch (_err) {
      detail = "";
    }
    throw githubError(
      response.status,
      `GitHub API ${response.status} em ${path.split("?")[0]}${detail ? `: ${detail}` : ""}`
    );
  }
  return response.text();
}

function branchRefPath(branch) {
  return branch.split("/").map(encodeURIComponent).join("/");
}

/** Cria um unico commit alterando apenas o arquivo indicado (Git Data API). */
async function commitFile(fetchImpl, token, repo, branch, filePath, content, message) {
  const base = `/repos/${repo}`;
  const refPath = branchRefPath(branch);
  const ref = await githubJson(fetchImpl, token, "GET", `${base}/git/ref/heads/${refPath}`);
  const parentSha = isObject(ref) && isObject(ref.object) ? ref.object.sha : "";
  if (!parentSha) throw githubError(0, "nao foi possivel ler o commit atual do branch.");
  const parent = await githubJson(fetchImpl, token, "GET", `${base}/git/commits/${parentSha}`);
  const baseTree = isObject(parent) && isObject(parent.tree) ? parent.tree.sha : "";
  if (!baseTree) throw githubError(0, "nao foi possivel ler a arvore do commit atual.");

  const blob = await githubJson(fetchImpl, token, "POST", `${base}/git/blobs`, {
    content: Buffer.from(content, "utf8").toString("base64"),
    encoding: "base64",
  });
  const blobSha = isObject(blob) ? blob.sha : "";
  if (!blobSha) throw githubError(0, "GitHub nao retornou o sha do blob.");

  const tree = await githubJson(fetchImpl, token, "POST", `${base}/git/trees`, {
    base_tree: baseTree,
    tree: [{ path: filePath, mode: "100644", type: "blob", sha: blobSha }],
  });
  const treeSha = isObject(tree) ? tree.sha : "";
  if (!treeSha) throw githubError(0, "GitHub nao retornou o sha da arvore.");

  const commit = await githubJson(fetchImpl, token, "POST", `${base}/git/commits`, {
    message,
    tree: treeSha,
    parents: [parentSha],
  });
  const commitSha = isObject(commit) ? commit.sha : "";
  if (!commitSha) throw githubError(0, "GitHub nao retornou o sha do commit.");

  await githubJson(fetchImpl, token, "PATCH", `${base}/git/refs/heads/${refPath}`, {
    sha: commitSha,
    force: false,
  });
  return commitSha;
}

/**
 * Executa uma sincronizacao: compara o digest dos registros locais com o blob
 * remoto (descriptografado) e, se diferente, cria um commit com o novo blob.
 */
export async function syncEncryptedBlobToGithub({ config, records, fetchImpl, now = () => Date.now() }) {
  const token = config.githubToken;
  if (!token) throw new Error("GITHUB_TOKEN nao configurado.");
  const repo = config.githubRepo;
  const branch = config.githubBranch;
  const ref = encodeURIComponent(branch);

  // 1) Configuracao admin atual do repositorio (sal, iteracoes, verificador).
  const configPath = ADMIN_CONFIG_PATH;
  let configSource;
  try {
    configSource = await githubRaw(fetchImpl, token, `/repos/${repo}/contents/${configPath}?ref=${ref}`);
  } catch (error) {
    if (error && error.status === 404) {
      throw new Error(`${configPath} nao encontrado em ${repo}@${branch}.`);
    }
    throw error;
  }
  const adminConfig = parseAdminConfig(configSource);
  const keys = deriveAdminKeys(
    config.adminUsername,
    config.adminPassword,
    adminConfig.salt,
    adminConfig.iterations
  );
  if (!verifierMatches(keys.verifier, adminConfig.verifier)) {
    throw new Error(
      "ADMIN_USERNAME/ADMIN_PASSWORD nao correspondem ao docs/admin-config.js do repositorio; " +
        "o blob criptografado nao foi atualizado."
    );
  }

  // 2) Registros normalizados e digest local.
  const normalized = normalizeRecordsForBlob(records, config.clientId);
  const localDigest = digestRecords(normalized);
  const dataPath = adminConfig.dataPath;

  // 3) Blob remoto: se ja tiver os mesmos registros, nao faz commit.
  let remoteRaw = null;
  try {
    remoteRaw = await githubRaw(fetchImpl, token, `/repos/${repo}/contents/${dataPath}?ref=${ref}`);
  } catch (error) {
    if (!error || error.status !== 404) throw error;
  }
  if (remoteRaw) {
    try {
      const remoteBlob = JSON.parse(remoteRaw.replace(/^\uFEFF/, ""));
      const remotePayload = decryptAdminBlob(remoteBlob, {
        aesKey: keys.aesKey,
        iterations: adminConfig.iterations,
        salt: adminConfig.salt,
      });
      if (remotePayload && Array.isArray(remotePayload.records)) {
        const remoteRecords = normalizeRecordsForBlob(remotePayload.records, config.clientId);
        if (digestRecords(remoteRecords) === localDigest) {
          return {
            committed: false,
            reason: "blob remoto ja contem os mesmos registros",
            recordCount: normalized.length,
            commitSha: null,
            dataPath,
          };
        }
      }
    } catch (_err) {
      // Blob remoto invalido/ilegivel (ex.: senha admin trocada): sera substituido.
    }
  }

  // 4) Criptografa e cria um unico commit com o novo blob.
  const payload = {
    version: 1,
    generatedAt: new Date(now()).toISOString(),
    application: { id: config.clientId, name: "Legere Bot" },
    records: normalized,
  };
  const blob = encryptAdminPayload(payload, {
    aesKey: keys.aesKey,
    iterations: adminConfig.iterations,
    salt: adminConfig.salt,
    iv: randomBytes(12),
  });
  const content = `${JSON.stringify(blob, null, 2)}\n`;
  const message = `chore(admin): sincroniza blob criptografado (${normalized.length} registro(s))`;

  let lastError = null;
  for (let attempt = 1; attempt <= MAX_COMMIT_ATTEMPTS; attempt += 1) {
    try {
      const commitSha = await commitFile(fetchImpl, token, repo, branch, dataPath, content, message);
      return {
        committed: true,
        reason: "novo commit criado",
        recordCount: normalized.length,
        commitSha,
        dataPath,
      };
    } catch (error) {
      lastError = error;
      // 409/422 = o branch mudou entre a leitura e o PATCH: tenta de novo do zero.
      if (error && (error.status === 409 || error.status === 422) && attempt < MAX_COMMIT_ATTEMPTS) {
        continue;
      }
      throw error;
    }
  }
  throw lastError || new Error("nao foi possivel atualizar o branch.");
}

/* ------------------------------------------------------------ agendador */
/**
 * Agendador com debounce: alteracoes chamam notifyChange() e o commit acontece
 * depois de GITHUB_SYNC_DEBOUNCE_SECONDS sem novas alteracoes. syncNow() forca
 * uma sincronizacao imediata (usado no inicio do servidor e em POST /api/admin/sync).
 */
export function createGithubSync({ config, db, fetchImpl, logger = console, now = () => Date.now() }) {
  const enabled = Boolean(config.githubToken);
  const status = {
    enabled,
    repo: config.githubRepo,
    branch: config.githubBranch,
    state: enabled ? "idle" : "disabled",
    lastSyncAt: null,
    lastCommitSha: null,
    lastRecordCount: null,
    lastError: null,
    pending: false,
  };
  let timer = null;
  let inFlight = null;
  let rerunRequested = false;

  function snapshot() {
    return { ...status };
  }

  function setState(state, extra) {
    status.state = state;
    if (extra) Object.assign(status, extra);
  }

  async function runOnce(reason) {
    setState("syncing", { lastError: null, pending: false });
    try {
      const result = await syncEncryptedBlobToGithub({
        config,
        records: db.listAuthorizations(),
        fetchImpl,
        now,
      });
      const finishedAt = new Date(now()).toISOString();
      status.lastSyncAt = finishedAt;
      status.lastRecordCount = result.recordCount;
      if (result.committed) {
        status.lastCommitSha = result.commitSha;
        setState("synced");
        logger.log(
          `[legere-auth] GitHub sincronizado (${reason}): ${result.recordCount} registro(s), ` +
            `commit ${String(result.commitSha).slice(0, 7)} em ${config.githubRepo}@${config.githubBranch}`
        );
      } else {
        setState("skipped");
        logger.log(`[legere-auth] GitHub ja estava atualizado (${reason}): ${result.reason}`);
      }
      return snapshot();
    } catch (error) {
      const message = error && error.message ? error.message : String(error);
      setState("error", {
        lastError: message,
        lastSyncAt: new Date(now()).toISOString(),
      });
      logger.error(`[legere-auth] falha ao sincronizar com o GitHub: ${message}`);
      return snapshot();
    }
  }

  function syncNow(reason = "manual") {
    if (!enabled) return Promise.resolve(snapshot());
    if (inFlight) {
      rerunRequested = true;
      return inFlight;
    }
    inFlight = (async () => {
      let result = await runOnce(reason);
      while (rerunRequested) {
        rerunRequested = false;
        result = await runOnce("revalidacao");
      }
      inFlight = null;
      return result;
    })();
    return inFlight;
  }

  function notifyChange() {
    if (!enabled) return;
    status.pending = true;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      void syncNow("alteracao");
    }, config.githubSyncDebounceMs);
    if (timer && typeof timer.unref === "function") timer.unref();
  }

  function start() {
    if (!enabled) return;
    void syncNow("inicializacao");
  }

  function stop() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  }

  return { enabled, snapshot, notifyChange, syncNow, start, stop };
}
