/*
 * Banco de dados simples em JSON para o servidor de login do Legere Bot.
 * Sem dependencias externas: um arquivo com escrita atomica (tmp + rename).
 *
 * Estrutura:
 *   users          -> por Discord ID: verify_key estavel, primeiro/ultimo login, ultima lista de servidores
 *   authorizations -> registros de login/convite (formato consumido pelo painel admin do site)
 *   pendingOAuth   -> state -> { verifier, flow, guildId, guildName, returnTo, expiresAt }
 *   handoffs       -> hash do codigo de handoff -> { userId, recordId, returnTo, expiresAt }
 *   sessions       -> hash do token de sessao -> { userId, recordId, expiresAt }
 *   adminSessions  -> hash do token admin -> { expiresAt }
 *   preferences    -> por Discord ID: { userId, rev, mode, presets, updatedAt }
 *   meta           -> { prefsRevision } (contador global monotonico das preferencias)
 *
 * Tokens, codigos de handoff e states NUNCA sao gravados em texto claro aqui;
 * o servidor guarda apenas o hash SHA-256 (state e chave publica de uso unico
 * e fica so em memoria do fluxo, mas tambem e persistido para sobreviver a um
 * reinicio rapido do processo).
 */
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

const MAX_AUTHORIZATIONS = 5000;
const MAX_PENDING = 500;
const MAX_SESSIONS = 5000;

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function emptyState() {
  return {
    version: 1,
    users: {},
    authorizations: [],
    pendingOAuth: {},
    handoffs: {},
    sessions: {},
    adminSessions: {},
    preferences: {},
    meta: { prefsRevision: 0 },
  };
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

export class JsonAuthDb {
  constructor(filePath) {
    if (!filePath) throw new Error("JsonAuthDb: caminho do banco nao informado.");
    this.filePath = filePath;
    this.state = this.#load();
  }

  #load() {
    if (!existsSync(this.filePath)) return emptyState();
    let parsed;
    try {
      parsed = JSON.parse(readFileSync(this.filePath, "utf8"));
    } catch (error) {
      throw new Error(`Banco JSON invalido em ${this.filePath}: ${error.message}`);
    }
    if (!isObject(parsed)) return emptyState();
    const base = emptyState();
    base.users = isObject(parsed.users) ? parsed.users : {};
    base.authorizations = Array.isArray(parsed.authorizations) ? parsed.authorizations : [];
    base.pendingOAuth = isObject(parsed.pendingOAuth) ? parsed.pendingOAuth : {};
    base.handoffs = isObject(parsed.handoffs) ? parsed.handoffs : {};
    base.sessions = isObject(parsed.sessions) ? parsed.sessions : {};
    base.adminSessions = isObject(parsed.adminSessions) ? parsed.adminSessions : {};
    base.preferences = isObject(parsed.preferences) ? parsed.preferences : {};
    base.meta = isObject(parsed.meta) ? parsed.meta : {};
    const prefsRevision = base.meta.prefsRevision;
    base.meta.prefsRevision =
      Number.isFinite(prefsRevision) && prefsRevision > 0 ? Math.floor(prefsRevision) : 0;
    return base;
  }

  save() {
    mkdirSync(dirname(this.filePath), { recursive: true });
    const tmp = `${this.filePath}.tmp`;
    writeFileSync(tmp, `${JSON.stringify(this.state, null, 2)}\n`, "utf8");
    renameSync(tmp, this.filePath);
  }

  /** Remove entradas expiradas e limita o tamanho das listas. */
  prune(now = Date.now()) {
    let changed = false;
    for (const mapName of ["pendingOAuth", "handoffs", "sessions", "adminSessions"]) {
      const map = this.state[mapName];
      for (const [key, entry] of Object.entries(map)) {
        if (!entry || !Number.isFinite(entry.expiresAt) || entry.expiresAt <= now) {
          delete map[key];
          changed = true;
        }
      }
      if (Object.keys(map).length > MAX_SESSIONS) {
        const kept = Object.entries(map)
          .sort((a, b) => (b[1].expiresAt || 0) - (a[1].expiresAt || 0))
          .slice(0, MAX_SESSIONS);
        this.state[mapName] = Object.fromEntries(kept);
        changed = true;
      }
    }
    if (Object.keys(this.state.pendingOAuth).length > MAX_PENDING) {
      const kept = Object.entries(this.state.pendingOAuth)
        .sort((a, b) => (b[1].expiresAt || 0) - (a[1].expiresAt || 0))
        .slice(0, MAX_PENDING);
      this.state.pendingOAuth = Object.fromEntries(kept);
      changed = true;
    }
    if (this.state.authorizations.length > MAX_AUTHORIZATIONS) {
      this.state.authorizations = this.state.authorizations.slice(-MAX_AUTHORIZATIONS);
      changed = true;
    }
    if (changed) this.save();
    return changed;
  }

  /* ------------------------------------------------------------ usuários */
  getUser(userId) {
    const key = String(userId);
    const user = this.state.users[key];
    return isObject(user) ? user : null;
  }

  ensureUser(userId, { verifyKey, nowIso }) {
    const key = String(userId);
    let user = this.getUser(key);
    let changed = false;
    if (!user) {
      user = {
        discordId: key,
        verifyKey,
        verifyKeyCreatedAt: nowIso,
        firstSeenAt: nowIso,
        lastLoginAt: nowIso,
        loginCount: 0,
        lastGuilds: [],
        lastManageableGuilds: [],
      };
      this.state.users[key] = user;
      changed = true;
    } else if (!user.verifyKey) {
      user.verifyKey = verifyKey;
      user.verifyKeyCreatedAt = nowIso;
      changed = true;
    }
    return { user, changed };
  }

  /* ----------------------------------------------------- fluxo OAuth */
  putPending(state, entry) {
    this.prune();
    if (!isObject(this.state.pendingOAuth)) this.state.pendingOAuth = {};
    this.state.pendingOAuth[state] = entry;
    this.save();
  }

  takePending(state) {
    const entry = this.state.pendingOAuth[state];
    if (!entry) return null;
    delete this.state.pendingOAuth[state];
    this.save();
    return entry;
  }

  putHandoff(codeHash, entry) {
    this.prune();
    this.state.handoffs[codeHash] = entry;
    this.save();
  }

  takeHandoff(codeHash) {
    const entry = this.state.handoffs[codeHash];
    if (!entry) return null;
    delete this.state.handoffs[codeHash];
    this.save();
    return entry;
  }

  createSession(tokenHash, entry) {
    this.prune();
    this.state.sessions[tokenHash] = entry;
    this.save();
  }

  getSession(tokenHash, now = Date.now()) {
    const entry = this.state.sessions[tokenHash];
    if (!entry) return null;
    if (!Number.isFinite(entry.expiresAt) || entry.expiresAt <= now) {
      delete this.state.sessions[tokenHash];
      this.save();
      return null;
    }
    return entry;
  }

  deleteSession(tokenHash) {
    if (!this.state.sessions[tokenHash]) return false;
    delete this.state.sessions[tokenHash];
    this.save();
    return true;
  }

  createAdminSession(tokenHash, entry) {
    this.prune();
    this.state.adminSessions[tokenHash] = entry;
    this.save();
  }

  getAdminSession(tokenHash, now = Date.now()) {
    const entry = this.state.adminSessions[tokenHash];
    if (!entry) return null;
    if (!Number.isFinite(entry.expiresAt) || entry.expiresAt <= now) {
      delete this.state.adminSessions[tokenHash];
      this.save();
      return null;
    }
    return entry;
  }

  /* ---------------------------------------------------- autorizações */
  insertAuthorization(record, { verifyKey, nowIso, guilds, manageableGuilds } = {}) {
    const userId = String(record.userId);
    const { user } = this.ensureUser(userId, { verifyKey, nowIso });
    user.lastLoginAt = nowIso;
    user.loginCount = (Number.isFinite(user.loginCount) ? user.loginCount : 0) + 1;
    if (record.avatar !== undefined) user.avatar = record.avatar;
    if (record.username) user.username = record.username;
    if (record.displayName) user.displayName = record.displayName;
    if (Array.isArray(guilds)) user.lastGuilds = clone(guilds);
    if (Array.isArray(manageableGuilds)) user.lastManageableGuilds = clone(manageableGuilds);
    user.updatedAt = nowIso;

    this.state.authorizations.push(clone(record));
    if (this.state.authorizations.length > MAX_AUTHORIZATIONS) {
      this.state.authorizations = this.state.authorizations.slice(-MAX_AUTHORIZATIONS);
    }
    this.save();
    return user;
  }

  findAuthorization(recordId) {
    return this.state.authorizations.find((item) => item && item.id === recordId) || null;
  }

  listAuthorizations() {
    return clone(this.state.authorizations);
  }

  listUsers() {
    return clone(Object.values(this.state.users));
  }

  /* --------------------------------------------------------- preferências */
  getPrefsRevision() {
    const revision = this.state.meta && this.state.meta.prefsRevision;
    return Number.isFinite(revision) && revision > 0 ? Math.floor(revision) : 0;
  }

  getPreferences(userId) {
    const entry = this.state.preferences[String(userId)];
    return isObject(entry) ? clone(entry) : null;
  }

  putPreferences(userId, { mode, presets, updatedAt } = {}) {
    const key = String(userId);
    const revision = this.getPrefsRevision() + 1;
    const entry = {
      userId: key,
      rev: revision,
      mode: mode === undefined ? null : mode,
      presets: isObject(presets) ? clone(presets) : {},
      updatedAt: typeof updatedAt === "string" && updatedAt ? updatedAt : new Date().toISOString(),
    };
    this.state.preferences[key] = entry;
    if (!isObject(this.state.meta)) this.state.meta = {};
    this.state.meta.prefsRevision = revision;
    this.save();
    return clone(entry);
  }

  listPreferencesSince(since = 0) {
    const threshold = Number.isFinite(since) && since > 0 ? Math.floor(since) : 0;
    return Object.values(this.state.preferences)
      .filter((entry) => isObject(entry) && Number.isFinite(entry.rev) && entry.rev > threshold)
      .sort((a, b) => a.rev - b.rev)
      .map((entry) => clone(entry));
  }
}
