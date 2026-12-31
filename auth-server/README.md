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
  painel `#admin` carregar tudo automaticamente.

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

Para voltar ao modo estático (somente navegador), deixe `apiBase: ""`.

## Rotas

| Método | Rota | Descrição |
| --- | --- | --- |
| `GET` | `/` ou `/health` | Verificação de saúde. |
| `GET` | `/oauth/login` | Inicia o OAuth (`flow=login\|bot_invite`, `return_to`, `guild_id`, `guild_name`). Redireciona para o Discord. |
| `GET` | `/oauth/callback` | Callback cadastrado no Developer Portal; valida `state`/`iss`, troca o código e grava o registro. |
| `POST` | `/api/handoff` | Troca o código de handoff por uma sessão (`{ code }`). |
| `GET` | `/api/me` | Perfil/registro da sessão atual (`Authorization: Bearer <token>`). |
| `POST` | `/api/logout` | Invalida a sessão atual. |
| `POST` | `/api/admin/login` | Login administrativo (`{ username, password }`) → token de 8 horas. |
| `GET` | `/api/admin/records` | Lista todos os registros e utilizadores (token administrativo). |

## Segurança

- Tokens de acesso do Discord **não** são gravados no banco nem devolvidos ao
  site; só são usados durante o callback para buscar perfil/escopos/servidores.
- `state`, códigos de handoff, tokens de sessão e tokens administrativos são
  gravados apenas como hash SHA-256.
- O Client Secret fica somente nas variáveis de ambiente do servidor.
- CORS: apenas origens em `ALLOWED_ORIGINS` recebem cabeçalhos CORS; chamadas do
  navegador para `/api/*` de outras origens recebem `403`.
- `return_to` só aceita origens permitidas (e, na origem do site oficial, apenas
  caminhos dentro da pasta do site).
- Nenhum registro de outro aplicativo é aceito; o servidor confere
  `application.id` em `/oauth2/@me`.
- Use uma senha administrativa forte e exclusiva. Se o repositório for público,
  mantenha o blob criptografado do site e o servidor com credenciais diferentes
  ou iguais às do admin — o servidor nunca as expõe ao navegador.
