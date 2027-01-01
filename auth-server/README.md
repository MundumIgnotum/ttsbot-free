# Servidor de login do Legere Bot (opcional)

Este servidor Node.js (18+) permite guardar os logins do site **no servidor** e
enviá-los **automaticamente** para o painel administrativo do site:

- Gera `state` + PKCE (`verifier`/`challenge`) por login;
- Troca o `code` no Discord usando `client_id` + `client_secret` + `code_verifier`
  — o **Client Secret nunca sai do servidor** e nunca vai para o site público;
- Valida `state` (uso único, expira em 10 minutos) e `iss === "https://discord.com"`;
- Busca `/users/@me`, `/oauth2/@me` e `/users/@me/guilds` (quando o escopo `guilds`
  foi concedido);
- Gera um `verify_key` estável por utilizador (`LGRE-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX`);
- Grava **login, servidores, autorizações, escopos, perfil, verify_key** em um banco
  JSON local;
- Devolve o utilizador ao site com um código de handoff de uso único (2 minutos); o
  site troca esse código por uma sessão de 12 horas;
- Expõe `/api/admin/records` protegido pelas credenciais administrativas para o
  painel `#admin` carregar tudo automaticamente;
- Opcionalmente (**GitHub sync**, com `GITHUB_TOKEN`), criptografa os registros no
  mesmo formato de `docs/admin-data.enc.json` e cria **um commit** no repositório
  alterando apenas esse blob — o site no GitHub Pages passa a exibir os novos
  registros sem ninguém rodar o gerador manualmente;
- Guarda as **preferências de voz** de cada utilizador definidas no configurador do
  site (**Aplicar pelo site**: modo, voz, velocidade, tom e volume) e as entrega ao
  bot em `GET /api/bot/preferences` (protegido por `X-Bot-Secret`), para o Legere Bot
  aplicar em até ~20 segundos sem precisar digitar `/set` no Discord.

O site continua funcionando **sem** este servidor (modo estático com PKCE no
navegador). O servidor só é usado quando `docs/auth-config.js` tem `apiBase`
preenchido.

## Requisitos

- Node.js **18.17 ou superior** (usa `fetch`, `node:crypto`, `node:http`; zero
  dependências externas — não precisa de `npm install`);
- Um host que mantenha o processo rodando e a porta acessível por HTTPS
  (Wispbyte em um segundo servidor Node, Railway, Render, Fly.io, VPS, etc.);
- Disco persistente para o arquivo do banco (veja `DB_PATH`).

## Variáveis de ambiente

Copie `auth-server/.env.example` para `auth-server/.env` (ou cadastre no painel do
host). **Nunca faça commit do `.env` nem do Client Secret.**

| Variável | Obrigatória | Descrição |
| --- | --- | --- |
| `DISCORD_CLIENT_ID` | não | Padrão `1587907732684410983` (Legere Bot). |
| `DISCORD_CLIENT_SECRET` | sim | Client Secret do aplicativo no Developer Portal → OAuth2. |
| `DISCORD_REDIRECT_URI` | sim | URL pública **exata** deste servidor + `/oauth/callback`. |
| `ADMIN_USERNAME` | sim | Usuário do painel admin (use o mesmo do site, ou um exclusivo do servidor). |
| `ADMIN_PASSWORD` | sim | Senha do painel admin (forte e exclusiva). |
| `PUBLIC_SITE_URL` | não | URL do site no GitHub Pages. Padrão `https://mundumignotum.github.io/ttsbot-free/`. |
| `ALLOWED_ORIGINS` | não | Origens autorizadas a chamar a API, separadas por vírgula (sem barra no final). |
| `DB_PATH` | não | Caminho do banco JSON. Padrão `auth-server/data/store.json`. |
| `PORT` / `SERVER_PORT` | não | Porta HTTP. O Wispbyte/Pterodactyl injeta `SERVER_PORT`; padrão `8787`. |
| `HOST` | não | Interface de escuta. Padrão `0.0.0.0`. |
| `GITHUB_TOKEN` | não | Personal Access Token (fine-grained, `Contents: Read and write` neste repositório). Sem ele o GitHub sync fica desativado. |
| `GITHUB_REPO` | não | Repositório do blob. Padrão `MundumIgnotum/ttsbot-free`. |
| `GITHUB_BRANCH` | não | Branch do blob. Padrão `main`. |
| `GITHUB_SYNC_DEBOUNCE_SECONDS` | não | Segundos sem novas alterações antes do commit automático (0 a 3600; padrão `20`). |
| `BOT_SYNC_SECRET` | não | Segredo compartilhado com o bot (16 a 512 caracteres; o mesmo `BOT_SYNC_SECRET` do `.env` do bot). Sem ele `GET /api/bot/preferences` responde `503` e o health mostra `botSync.enabled: false`. |

`PUBLIC_SITE_URL` e a origem dela são adicionadas automaticamente a
`ALLOWED_ORIGINS`. Para desenvolvimento local, `http://localhost:8000` e
`http://127.0.0.1:8000` já vêm liberados por padrão.

## 1. Cadastrar o Redirect URI no Discord Developer Portal

1. Abra <https://discord.com/developers/applications> → seu aplicativo → **OAuth2**.
2. Em **Redirects**, adicione exatamente a URL pública do servidor seguida de
   `/oauth/callback`, por exemplo:

   ```text
   https://legere-auth.exemplo.com/oauth/callback
   ```

3. Salve. A mesma URL precisa estar em `DISCORD_REDIRECT_URI`.
4. Em **OAuth2 → General**, copie o **Client Secret** para `DISCORD_CLIENT_SECRET`
   (nunca no site, nunca no Git).

## 2. Rodar localmente (teste)

```powershell
cd auth-server
Copy-Item .env.example .env
# edite o .env com Client Secret, ADMIN_USERNAME/ADMIN_PASSWORD e
# DISCORD_REDIRECT_URI=http://localhost:8787/oauth/callback
node server.mjs
```

No Discord Developer Portal, cadastre também
`http://localhost:8787/oauth/callback` para testar localmente (ou use apenas o
Redirect URI de produção e teste o restante pelo site publicado).

O `server.mjs` carrega automaticamente `auth-server/.env` (ou `./.env` da pasta
onde o processo roda) ao iniciar, sem sobrescrever variáveis já definidas no
ambiente do host. O arquivo `.env` é ignorado pelo Git — nunca faça commit dele.

Testes automatizados (não usam rede nem credenciais reais):

```powershell
cd auth-server
npm test
# ou: node --test test/*.test.mjs
```

## 3. Publicar no Wispbyte (segundo servidor Node)

O bot Python continua no servidor Wispbyte dele. Crie um **segundo servidor** no
Wispbyte escolhendo a imagem **Node.js** (Node 18+):

1. Envie a pasta `auth-server/` (pode copiar os arquivos por SFTP ou Git).
2. Em **Startup**, defina o comando de início:

   ```text
   node server.mjs
   ```

3. Em **Startup → Variables** (ou um arquivo `.env` na raiz), cadastre:
   `DISCORD_CLIENT_SECRET`, `DISCORD_REDIRECT_URI`, `ADMIN_USERNAME`,
   `ADMIN_PASSWORD`, `PUBLIC_SITE_URL`, `ALLOWED_ORIGINS` e `DB_PATH=auth-server/data/store.json`
   (ou `DB_PATH=data/store.json`, conforme a pasta onde o processo inicia).
   Para ativar o GitHub sync, cadastre também `GITHUB_TOKEN` (e, se quiser mudar,
   `GITHUB_REPO`, `GITHUB_BRANCH`, `GITHUB_SYNC_DEBOUNCE_SECONDS`). Para o site
   enviar preferências de voz ao bot, cadastre `BOT_SYNC_SECRET` com o mesmo valor
   usado no servidor do bot (16 a 512 caracteres, ex.: `openssl rand -hex 32`).
   Se o painel do host não permitir criar variáveis personalizadas, envie um
   arquivo `.env` (modelo em `.env.example`) pela página **Files** para a pasta
   `auth-server/` do servidor: ele é lido ao iniciar e não precisa estar no Git.
   Depois de um **Pull** da integração com o GitHub, confirme que o `.env`
   continua lá (o deploy pode substituir os arquivos da pasta).
4. O servidor já escuta em `0.0.0.0` e usa `PORT` ou `SERVER_PORT` (injetadas pelo
   Wispbyte). No painel, aponte o subdomínio/porta principal para a porta alocada.
5. Acesse `https://SEU_SUBDOMINIO/health` e confirme `{"ok":true,"service":"legere-auth"}`.
6. Cadastre `https://SEU_SUBDOMINIO/oauth/callback` nos Redirects do Developer
   Portal e em `DISCORD_REDIRECT_URI`.

> O banco JSON precisa ficar em disco persistente. Se o host apagar arquivos a
> cada reinício, use um volume persistente ou um host com disco (VPS/Wispbyte
> com armazenamento persistente) para não perder os registros.

## 4. Ativar no site

Edite `docs/auth-config.js` e coloque a URL pública do servidor (sem barra no
final):

```js
window.LEGERE_AUTH_CONFIG = Object.freeze({
  apiBase: "https://legere-auth.exemplo.com"
});
```

Publique o site (commit + push em `main:/docs`). Pronto:

- O botão **Entrar com Discord** passa a redirecionar para
  `${apiBase}/oauth/login?flow=login&return_to=<site>`;
- O botão **Adicionar o Legere Bot** usa `flow=bot_invite` (com `guild_id` e
  `guild_name` quando um servidor foi escolhido);
- Depois do login, o servidor grava tudo em `authorizations` e devolve o
  utilizador ao site com `?auth=ok&handoff=...`;
- O site troca o handoff por uma sessão em `/api/handoff` e carrega o perfil em
  `/api/me` (com o `verify_key`);
- No painel `#admin`, ao desbloquear com as credenciais administrativas, o site
  chama `/api/admin/login` e `/api/admin/records` e mostra também os registros do
  servidor (logins, servidores, autorizações, `verify_key`), além do blob
  criptografado e dos registros locais do navegador.

### Vários servidores de login (menor ping automático)

Se tiver mais de um `auth-server` publicado, liste as URLs em `apiBases`:

```js
window.LEGERE_AUTH_CONFIG = Object.freeze({
  apiBase: "https://legere-auth.exemplo.com",
  apiBases: [
    "https://legere-auth.exemplo.com",
    "https://legere-auth2.exemplo.com"
  ],
  // opcionais: healthPath: "/health" (padrão) e pingTimeoutMs: 2500 (padrão)
});
```

- Com **2 ou mais** URLs, o site faz `GET <servidor>/health` em todos ao mesmo tempo e usa o que
  responder mais rápido (menor ping). Se todos falharem ou passarem do `pingTimeoutMs`, usa o
  `apiBase`/primeiro da lista (ou o último servidor usado nesta sessão, se ainda estiver na lista).
- Com **uma única** URL não há teste de ping: o site usa-a direto (igual ao modo de um servidor).
- O servidor escolhido fica em `sessionStorage` (`ttsbot.auth_server`) e é mantido no retorno do
  OAuth (`?auth=ok&handoff=...`) e enquanto houver sessão ativa, para o login e o painel admin
  (`docs/admin.js`) continuarem sempre no mesmo servidor.
- Cada servidor precisa da origem do site em `PUBLIC_SITE_URL`/`ALLOWED_ORIGINS` (senão o `/health`
  e a API são bloqueados pelo CORS) e do respetivo `https://SEU_SUBDOMINIO/oauth/callback`
  cadastrado nos Redirects do Discord e em `DISCORD_REDIRECT_URI`. Cada servidor tem o seu próprio
  banco (`store.json`), então os registos de login ficam no servidor que atendeu aquele login.

Para voltar ao modo estático (somente navegador), deixe `apiBase: ""` e não defina `apiBases`.

## 5. GitHub sync: servidor → blob criptografado no repositório

O GitHub Pages é só arquivos estáticos: ele não recebe dados sozinho. Quem faz a
ponte é este servidor. Com `GITHUB_TOKEN` configurado:

1. O servidor lê `docs/admin-config.js` do repositório (`GITHUB_REPO`/`GITHUB_BRANCH`),
   deriva a mesma chave PBKDF2 a partir de `ADMIN_USERNAME`/`ADMIN_PASSWORD` e confere
   o verificador. Se as credenciais não baterem com o `admin-config.js`, nada é
   commitado (erro registrado em `/api/admin/records` → `github.lastError`).
2. Lê e descriptografa o `docs/admin-data.enc.json` remoto e compara o conteúdo
   normalizado com os registros do banco (`store.json`). Se forem iguais, não faz
   commit.
3. Se houver diferença, criptografa `{ version, generatedAt, application, records }`
   com AES-256-GCM (novo IV de 12 bytes, mesmo sal/iterações/verificador do
   `admin-config.js`) e cria **um único commit** via GitHub Git Data API alterando
   apenas `docs/admin-data.enc.json`:
   `chore(admin): sincroniza blob criptografado (N registro(s))`.
   Em conflito de branch (409/422) tenta de novo até 3 vezes.
4. Quando sincroniza: no boot do servidor (compara e faz commit se o remoto estiver
   desatualizado), após cada login/convite gravado (com debounce de
   `GITHUB_SYNC_DEBOUNCE_SECONDS`, padrão 20 s) e ao clicar **Sincronizar GitHub**
   no painel admin (`POST /api/admin/sync`).

Observações:

- Só registros do modo servidor vão para o commit (o banco do servidor é a fonte).
  Registros locais do navegador (modo estático) continuam precisando de exportação
  manual + `scripts/build_admin_data.mjs`.
- `docs/admin-config.js` **não** é alterado pelo sync, então o painel admin continua
  abrindo com as mesmas credenciais. Se você rodar `scripts/build_admin_data.mjs`
  manualmente, ele gera um sal/verificador novo e o sync passa a usá-lo
  automaticamente (basta manter `ADMIN_USERNAME`/`ADMIN_PASSWORD` iguais no servidor).
- **Criar o token:** GitHub → Settings → Developer settings → Personal access tokens
  → **Fine-grained tokens** → *Generate new token* → em *Repository access* escolha
  somente `MundumIgnotum/ttsbot-free` → em *Permissions → Repository permissions*
  marque **Contents: Read and write** (Metadata: Read-only é automático) → gere e
  cole apenas em `GITHUB_TOKEN` nas variáveis do Wispbyte (nunca no site, nunca no
  Git). Se o token for de outra conta, o usuário precisa ter permissão de escrita
  no repositório.
- O status aparece em `GET /health` (`github: { enabled, state, lastSyncAt, pending }`)
  e em `GET /api/admin/records` (`github: { enabled, repo, branch, state, lastSyncAt,
  lastCommitSha, lastRecordCount, lastError, pending }`), e o painel admin mostra
  tudo na linha **GitHub** e no botão **Sincronizar GitHub**. `state` pode ser
  `disabled`, `idle`, `syncing`, `synced`, `skipped` ou `error`.
- O token nunca é gravado no banco nem devolvido pela API; só vai no cabeçalho
  `Authorization` das chamadas à API do GitHub.

## 6. Preferências de voz: site → bot

O configurador do site permite escolher **modo, voz, velocidade, tom e volume** e
aplicar com o botão **Aplicar pelo site** (além de continuar gerando os comandos
`/set` para copiar). O caminho é:

1. O site (logado, com sessão Bearer) envia `PUT /api/me/preferences` com
   `{ mode?, presets?: { edge?: {...}, gtts?: {...}, espeak?: {...} } }`. Campos
   omitidos são mantidos; `null` (ou `""`) reseta o campo. O servidor valida,
   mescla e responde `{ ok, unchanged, revision, preferences, updatedAt }`.
2. O banco guarda `preferences[userId] = { userId, rev, mode, presets, updatedAt }` e
   um contador global `meta.prefsRevision`, incrementado **somente quando algo muda**.
3. O bot consulta `GET /api/bot/preferences?since=<rev>` a cada
   `AUTH_SYNC_INTERVAL_SECONDS` (padrão 20 s) com o cabeçalho
   `X-Bot-Secret: <BOT_SYNC_SECRET>` e recebe só as entradas com `rev > since`
   (`{ ok, revision, preferences: [...] }`), aplicando no SQLite local do bot.

Validação (no site e no servidor):

- `mode`: `edge`, `gtts`, `espeak` ou `null`;
- `voice`: `^[A-Za-z0-9_-]{1,80}$` (o site ainda confere se a voz existe no catálogo
  do modo);
- `speaking_rate`: número finito; `edge`/`gtts` de `0.25` a `4`; `espeak` de `80` a
  `450` (palavras por minuto);
- `pitch`: inteiro de `-50` a `50` (somente `edge`);
- `volume`: inteiro de `-90` a `100` (somente `edge`).

Observações:

- A rota do bot fica **desativada** (responde `503`) enquanto `BOT_SYNC_SECRET` não
  estiver definido; com segredo errado responde `401`. O segredo precisa ter de 16
  a 512 caracteres (o servidor se recusa a iniciar com um valor inválido).
- `GET /health` mostra `botSync: { enabled }` e `GET /api/admin/records` não expõe
  o segredo.
- CORS permite também `PUT` nas origens de `ALLOWED_ORIGINS` (usado por
  `PUT /api/me/preferences`).
- No bot, configure `AUTH_SERVER_URL` (ex.: `https://legere-auth.wispbyte.app`) e o
  mesmo `BOT_SYNC_SECRET`; sem isso os comandos `/set` continuam funcionando mas o
  botão **Aplicar pelo site** não chega ao bot.

## Rotas

| Método | Rota | Descrição |
| --- | --- | --- |
| `GET` | `/` ou `/health` | Verificação de saúde (inclui `botSync: { enabled }` e `github: { enabled, state, lastSyncAt, pending }`). |
| `GET` | `/oauth/login` | Inicia o OAuth (`flow=login\|bot_invite`, `return_to`, `guild_id`, `guild_name`). Redireciona para o Discord. |
| `GET` | `/oauth/callback` | Callback cadastrado no Developer Portal; valida `state`/`iss`, troca o código e grava o registro. |
| `POST` | `/api/handoff` | Troca o código de handoff por uma sessão (`{ code }`). |
| `GET` | `/api/me` | Perfil/registro da sessão atual (`Authorization: Bearer <token>`). |
| `GET` | `/api/me/preferences` | Preferências de voz do utilizador da sessão (`{ ok, revision, preferences, updatedAt }`). |
| `PUT` | `/api/me/preferences` | Mescla/valida e grava as preferências de voz do utilizador da sessão (só incrementa a revisão se mudar). |
| `GET` | `/api/bot/preferences?since=<rev>` | Mudanças de preferências desde `<rev>` para o bot (`X-Bot-Secret: <BOT_SYNC_SECRET>`); `503` sem segredo configurado, `401` com segredo errado, `400` com `since` inválido. |
| `POST` | `/api/logout` | Invalida a sessão atual. |
| `POST` | `/api/admin/login` | Login administrativo (`{ username, password }`) → token de 8 horas. |
| `GET` | `/api/admin/records` | Lista todos os registros, utilizadores e o status do GitHub sync (token administrativo). |
| `POST` | `/api/admin/sync` | Força uma sincronização imediata com o GitHub (token administrativo). Retorna `400` se `GITHUB_TOKEN` não estiver configurado, `502` em falha e `200` com `{ ok, github }`. |

## Segurança

- Tokens de acesso do Discord **não** são gravados no banco nem devolvidos ao
  site; só são usados durante o callback para buscar perfil/escopos/servidores.
- `state`, códigos de handoff, tokens de sessão e tokens administrativos são
  gravados apenas como hash SHA-256.
- O Client Secret e o `GITHUB_TOKEN` ficam somente nas variáveis de ambiente do
  servidor; o token do GitHub nunca é gravado no banco nem devolvido pela API.
- O blob commitado no GitHub é sempre criptografado (AES-256-GCM) antes de sair do
  servidor; o commit contém apenas `docs/admin-data.enc.json`.
- CORS: apenas origens em `ALLOWED_ORIGINS` recebem cabeçalhos CORS; chamadas do
  navegador para `/api/*` de outras origens recebem `403`.
- `return_to` só aceita origens permitidas (e, na origem do site oficial, apenas
  caminhos dentro da pasta do site).
- Nenhum registro de outro aplicativo é aceito; o servidor confere
  `application.id` em `/oauth2/@me`.
- Use uma senha administrativa forte e exclusiva. Se o repositório for público,
  mantenha o blob criptografado do site e o servidor com credenciais diferentes
  ou iguais às do admin — o servidor nunca as expõe ao navegador.
