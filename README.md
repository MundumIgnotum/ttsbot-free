# Legere Bot (Python) 🎙️

O **Legere Bot** é uma recriação fiel em Python do [Discord-TTS/Bot](https://github.com/Discord-TTS/Bot) — mas **100% gratuita**.
Sem AWS Polly, sem Google Cloud, sem DeepL, sem PostgreSQL e sem Patreon: tudo o que era pago no
original agora funciona de graça, e os limites do servidor são configuráveis (inclusive **ilimitado**).

- **Modos de voz gratuitos:** Edge Neural TTS (`edge`, padrão, ~309 vozes neurais), Google Translate TTS (`gtts`) e eSpeak NG local (`espeak`, opcional).
- **Tradução gratuita:** endpoint público do Google Translate (sem chave de API).
- **Banco de dados:** SQLite local (substitui o PostgreSQL).
- **Paridade de comandos:** comandos híbridos (prefixo `-` + slash), menus de contexto, pipeline de limpeza de mensagens, embeds e mensagens iguais às do original.
- **Vários servidores do bot (pool de TTS):** um único bot conectado ao Discord pode gerar o áudio em **várias instâncias deste mesmo bot** rodando em modo servidor (`BOT_SERVER_MODE=worker`). O bot testa o ping de cada uma, usa a de **menor ping** no modo automático, **troca sozinho** se a atual cair/falhar e ainda **cai para a síntese local** se todas falharem. O comando `/setserverviaping` mostra cada servidor com o ping e permite fixar um manualmente ou voltar ao automático. No **modo cluster** (`BOT_SERVER_MODE=cluster`) **não existe servidor chefe**: todas as instâncias são iguais, elegem sozinhas qual conecta o bot no Discord e outra assume automaticamente se ela cair. Em qualquer um dos modos, os servidores também **compartilham as configurações salvas** (canal de setup, vozes, prefixos, limites, apelidos...): quem não tem um dado recebe de quem tem e, quando mais de um tem, vale a alteração mais recente.
- **Novo:** avatar do bot por servidor grátis, limites por servidor com `ilimitado`, ajustes de tom/volume da voz, e um site estático em `docs/` (GitHub Pages) com login OAuth2 do Discord, **código de verificação (`verify_key`)**, **primeiros passos**, **códigos do Legere Bot** (comandos prontos para copiar), **configurador do bot** para montar comandos `/set`, registro das permissões aceitas e **área administrativa criptografada** (onde ficam os dados detalhados do perfil e a aba **logins**). Inclui ainda o servidor de login opcional em [`auth-server/`](auth-server/README.md) (Node.js, zero dependências), que guarda login/servidores/autorizações/`verify_key` no servidor, envia-os automaticamente ao painel admin e, com `GITHUB_TOKEN`, criptografa tudo e faz **commit do blob atualizado de volta no GitHub**.

- **Repositório:** <https://github.com/MundumIgnotum/ttsbot-free>
- **Site (GitHub Pages):** <https://mundumignotum.github.io/ttsbot-free/>

> Licença: **AGPL-3.0** (a mesma do projeto original), veja [LICENSE](LICENSE).

---

## Índice

1. [Diferenças em relação ao original](#diferenças-em-relação-ao-original)
2. [Requisitos](#requisitos)
3. [Instalação](#instalação)
4. [Configuração (`.env`)](#configuração-env)
5. [Configurando o bot no Discord Developer Portal](#configurando-o-bot-no-discord-developer-portal)
6. [Site de OAuth2, permissões e área administrativa (GitHub Pages)](#site-de-oauth2-permissões-e-área-administrativa-github-pages)
7. [Comandos](#comandos)
8. [Configurações por servidor (`/set`) e limites](#configurações-por-servidor-set-e-limites)
9. [Vários servidores do bot (pool de TTS)](#vários-servidores-do-bot-pool-de-tts)
10. [Modos de voz e ajustes de voz](#modos-de-voz-e-ajustes-de-voz)
11. [Docker](#docker)
12. [Testes](#testes)
13. [Publicando no GitHub](#publicando-no-github)
14. [Estrutura do projeto](#estrutura-do-projeto)

---

## Diferenças em relação ao original

| Original (Rust) | Esta versão (Python) |
| --- | --- |
| AWS Polly / Google Cloud TTS (pagos) | **Edge Neural TTS** (`edge-tts`, grátis, sem chave) — os modos `polly` e `gcloud` viram `edge` |
| gTTS bloqueado/limitado a premium | **gTTS liberado** (`gtts`, 69 idiomas) |
| DeepL / Google Translate pagos | Endpoint público do Google Translate, sem chave, com fallback e retry |
| PostgreSQL | **SQLite** (`data/ttsbot.db`), zero configuração |
| Avatar do servidor exclusivo de premium | **Grátis** (`/set avatar`) |
| Limites fixos no código (1500 chars, 20 na fila, 30s) | **Configuráveis por servidor**, com `ilimitado`/`unlimited`/`0` |
| Premium via Patreon | Tudo desbloqueado; comandos `/premium` mantidos por compatibilidade |
| Sem ajuste de tom/volume | `/set voice_tuning pitch|volume` (modo Edge) |
| Nome fixo "TTS Bot" | Renomeado para **Legere Bot** (`BOT_NAME`, padrão `Legere Bot`); nomes de comandos e comportamento continuam iguais |
| — | Site estático em `docs/` (GitHub Pages): login OAuth2 com PKCE, configurador do bot (gera comandos `/set`), registro das permissões aceitas e área admin criptografada (`#admin`) com os dados detalhados do perfil |

---

## Requisitos

- **Python 3.11+** (testado com 3.13)
- **FFmpeg** no `PATH` (ou defina `FFMPEG_PATH`)
  - Windows: `winget install Gyan.FFmpeg` ou baixe em <https://ffmpeg.org/download.html>
  - Debian/Ubuntu: `sudo apt install ffmpeg`
- **eSpeak NG** (opcional, só para o modo `espeak`)
- Um aplicativo/bot no Discord (veja abaixo)

---

## Instalação

### Windows (PowerShell)

```powershell
cd D:\BOT
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# edite o .env e coloque o DISCORD_TOKEN
.\.venv\Scripts\python.exe bot.py
```

Ou simplesmente dê dois cliques em `start.bat` / rode `.\start.ps1` (cria o venv e instala as dependências se necessário).

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# edite o .env e coloque o DISCORD_TOKEN
python bot.py
```

---

## Configuração (`.env`)

Copie `.env.example` para `.env` e preencha. O `.env` **nunca** é commitado (está no `.gitignore`).

O bot carrega o `.env` da raiz do repositório ao iniciar. Variáveis **não vazias** já definidas no ambiente/painel têm
prioridade sobre o arquivo; variáveis **ausentes ou vazias** (comuns em painéis que cadastram a variável sem valor) são
preenchidas pelo `.env`. No início do log, linhas seguras (sem valores de tokens/segredos) mostram o arquivo lido e a
origem das principais variáveis:

```text
Env file: /caminho/do/repo/.env (exists=True, keys=12, loaded=9, filled_empty_env=3, kept_env=3)
Env sources: BOT_SERVER_MODE=env-empty->file, BOT_SERVER_NAME=file, ..., DATA_DIR=missing
Config: mode=cluster name=acl servers=3 settings_sync=on secret=set token=set auth_server=set prefs_sync=on solo_fallback=on
```

Origens: `env` (ambiente/painel), `env-empty->file` (estava vazia e veio do `.env`), `file` (só no `.env`), `env-empty`
(vazia nos dois) e `missing` (ausente nos dois). Se `Wispbyte/.env` existir e você rodar `python bot.py`, o log avisa
que esse arquivo não é lido (ele só é usado por `Wispbyte/bot.py`).

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `DISCORD_TOKEN` | — | **Obrigatório.** Token do bot (Developer Portal → Bot → Reset Token). |
| `BOT_NAME` | `Legere Bot` | Nome exibido do bot nos rodapés/textos de fallback quando o nome do usuário do bot não está disponível. |
| `PREFIX` | `-` | Prefixo global dos comandos de texto (pode ser mudado por servidor com `/set command_prefix`). |
| `OWNER_IDS` | vazio | IDs de donos do bot separados por vírgula (comandos ocultos, ex.: `-sync`). |
| `DEV_GUILD_ID` | vazio | ID de um servidor de testes: comandos slash são sincronizados nele (instantâneo). |
| `FFMPEG_PATH` | `ffmpeg` | Caminho do executável do FFmpeg. |
| `ESPEAK_PATH` | vazio | Caminho do `espeak-ng` (se vazio, procura no `PATH`). |
| `OPUS_PATH` | vazio | Opcional — caminho de uma `libopus` específica para a voz do Discord. Se vazio, o bot usa a biblioteca do sistema e, em Linux x86_64, recorre à cópia embutida em `ttsbot/libs/linux-x86_64-musl/libopus.so.0` (para containers mínimos/Alpine sem o pacote `opus`). |
| `DATA_DIR` | `data` | Pasta de dados: banco SQLite, cache de áudio e temporários. |
| `CACHE_MAX_MB` | `256` | Tamanho máximo do cache de áudio em MB (mínimo 16). |
| `SUPPORT_SERVER_INVITE` | vazio | Convite do servidor de suporte exibido em rodapés. |
| `LOG_LEVEL` | `INFO` | Nível de log (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `EDGE_VOICES_REFRESH_HOURS` | `24` | A cada quantas horas atualizar a lista de vozes Edge (`0` = nunca, usa a lista embutida). |
| `AUTH_SERVER_URL` | vazio | Opcional — URL pública do servidor de login (`auth-server/`, ex.: `https://legere-auth.wispbyte.app`). Com ela e `BOT_SYNC_SECRET`, o bot busca as preferências aplicadas pelo site. |
| `BOT_SYNC_SECRET` | vazio | Opcional — segredo compartilhado com o `auth-server/` (16 a 512 caracteres, o mesmo valor dos dois lados). Sem ele (ou com menos de 16 caracteres) a sincronização de preferências fica desligada. |
| `AUTH_SYNC_INTERVAL_SECONDS` | `20` | Opcional — intervalo entre consultas ao servidor de login (5 a 3600 s). |
| `BOT_SERVERS` | vazio | Opcional — lista de servidores extras de TTS no formato `nome=https://url`, separados por `,`, `;` ou quebra de linha (até 24; sem nome o bot usa o host). No modo `cluster`, liste **todos** os nós, inclusive o próprio. Veja [Vários servidores do bot](#vários-servidores-do-bot-pool-de-tts). |
| `BOT_SERVER_SECRET` | vazio | Opcional — segredo compartilhado entre o bot principal e os workers (ou entre todos os nós do cluster; mínimo 16 caracteres, o mesmo valor em todos). Sem ele os servidores extras ficam desligados (e o modo cluster não inicia) e o bot usa só a síntese local. |
| `BOT_SERVER_PING_INTERVAL_SECONDS` | `15` | Opcional — intervalo entre os pings `GET /health` nos servidores (5 a 3600 s). |
| `BOT_SERVER_PING_TIMEOUT_SECONDS` | `3` | Opcional — tempo máximo de espera de cada ping (0,5 a 60 s). |
| `BOT_SERVER_SYNTH_TIMEOUT_SECONDS` | `45` | Opcional — tempo máximo de espera de cada `POST /synth` (5 a 300 s). |
| `BOT_SETTINGS_SYNC_INTERVAL_SECONDS` | `20` | Opcional — intervalo entre as trocas de configurações salvas (setup, vozes, prefixos...) com os servidores de `BOT_SERVERS` (5 a 3600 s). Veja [Configurações compartilhadas entre os servidores](#6-configurações-compartilhadas-entre-os-servidores). |
| `BOT_SERVER_MODE` | `bot` | Opcional — `bot` (instância normal, conecta no Discord), `worker` (servidor de TTS via HTTP, **não** conecta no Discord e não precisa de `DISCORD_TOKEN`) ou `cluster` (todos os nós iguais, sem servidor chefe: um é eleito para conectar o bot; veja [Modo cluster](#5-modo-cluster-sem-servidor-chefe)). |
| `BOT_SERVER_NAME` | vazio | Opcional (worker/cluster) — nome exibido em `GET /health` e no `/setserverviaping` (padrão: hostname). No modo `cluster` é o nome **deste** nó e precisa existir em `BOT_SERVERS`. |
| `BOT_CLUSTER_CAN_LEAD` | `1` | Opcional (cluster) — `1` permite que o nó hospede o bot (exige `DISCORD_TOKEN`); `0` faz o nó só votar, gerar TTS e guardar snapshots. |
| `BOT_CLUSTER_HEARTBEAT_SECONDS` | `2` | Opcional (cluster) — intervalo do batimento cardíaco do líder (0,5 a 30 s). |
| `BOT_CLUSTER_LEASE_SECONDS` | `6` | Opcional (cluster) — validade do líder sem batimento; se vencer, ele se desliga e outro nó é eleito (3 a 120 s, sempre pelo menos 3× o batimento). |
| `BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS` | `5` | Opcional (cluster) — intervalo mínimo entre snapshots do SQLite enviados aos seguidores (2 a 300 s). |
| `BOT_CLUSTER_SOLO_FALLBACK` | `1` | Opcional (cluster) — `1` (padrão): se nenhum outro nó de `BOT_SERVERS` responder por 2,5× `BOT_CLUSTER_LEASE_SECONDS` (≈ 15 s no padrão), o nó sozinho assume e hospeda o bot, voltando à votação normal quando outro nó responder; `0` exige maioria sempre (o bot fica offline enquanto não houver quórum). |
| `BOT_SERVER_HOST` | `0.0.0.0` | Opcional (worker) — endereço HTTP de escuta. |
| `BOT_SERVER_PORT` | `8080` | Opcional (worker) — porta HTTP. Se vazio, usa `SERVER_PORT`, depois `PORT` e por fim `8080`. |
| `BOT_SERVER_CONCURRENCY` | `2` | Opcional (worker) — sínteses simultâneas por worker (1 a 16). |
| `DISCORD_CLIENT_ID` | vazio | Opcional — Client ID do aplicativo (usado só como referência; o site em `docs/` já tem o ID público embutido). |
| `DISCORD_CLIENT_SECRET` | vazio | Opcional — **secreto**, apenas para uso no servidor. **Nunca** coloque no site/frontend (o site usa PKCE e não precisa dele). |
| `DISCORD_PUBLIC_KEY` | vazio | Opcional — chave pública do aplicativo (interações HTTP). **Nunca** coloque no frontend. |

> **Área administrativa do site:** o usuário e a senha do admin **não** ficam no `.env` do bot nem no repositório.
> Eles são lidos apenas das variáveis de ambiente `ADMIN_USERNAME` e `ADMIN_PASSWORD` no momento em que você roda
> `scripts/build_admin_data.mjs` (veja [Área administrativa criptografada](#área-administrativa-criptografada)).
> O script grava somente o sal/verificador PBKDF2 em `docs/admin-config.js` e os dados cifrados em
> `docs/admin-data.enc.json`; nunca grave a senha admin em arquivo versionado.

---

## Configurando o bot no Discord Developer Portal

1. Acesse <https://discord.com/developers/applications> e crie (ou abra) seu aplicativo.
2. **Bot → Privileged Gateway Intents:** ative **Message Content Intent** (obrigatório para o bot ler mensagens). Salve.
   Sem isso o bot encerra ao iniciar com `PrivilegedIntentsRequired`.
3. **Bot → Token:** copie o token para `DISCORD_TOKEN` no `.env`. Se o token já foi exposto em algum chat/log, clique em **Reset Token** e atualize o `.env`.
4. **OAuth2 → Redirects:** adicione as URIs de redirecionamento do site (veja a seção seguinte). Sem a URI exata, o login e o botão de adicionar o bot falham com `Invalid OAuth2 redirect_uri`.
5. **Convite do bot:** use o link abaixo (escopos `bot` + `applications.commands`, sem redirect):

   ```
   https://discord.com/oauth2/authorize?client_id=1587907732684410983&scope=bot+applications.commands&permissions=137743424
   ```

   Permissões incluídas: Ver Canais, Enviar Mensagens, Inserir Links, Anexar Arquivos, Adicionar Reações, Ler Histórico, Conectar, Falar, Gerenciar Apelidos e Usar Emojis Externos.

6. Inicie o bot: `python bot.py` (ou `.\.venv\Scripts\python.exe bot.py`). Os comandos slash são sincronizados automaticamente ao conectar (globalmente, ou no `DEV_GUILD_ID` se definido).
7. No servidor, entre em um canal de voz e rode `/setup` (ou `-setup #canal`) no canal de texto que o bot deve ler.

---

## Site de OAuth2, permissões e área administrativa (GitHub Pages)

O site está em [`docs/`](docs/) e é 100% estático (HTML/CSS/JS puro). Ele é publicado no GitHub Pages
(origem branch `main`, pasta `/docs`) em **<https://mundumignotum.github.io/ttsbot-free/>**. Por padrão funciona sem
backend; opcionalmente, o servidor de login em [`auth-server/`](auth-server/README.md) guarda os registros no servidor
e os envia automaticamente ao painel administrativo.

Arquivos do site:

| Arquivo | Função |
| --- | --- |
| `docs/index.html` | Página única com portão de demonstração, login OAuth2, perfil mínimo + `verify_key` + primeiros passos + códigos do bot + configurador, login admin e painel admin. |
| `docs/style.css` | Estilos (tema escuro, abas, colunas de utilizadores/servidores, chips de permissões, código de verificação, comandos do bot, formulário do configurador, histórico de logins e detalhes do admin). |
| `docs/app.js` | OAuth2 com PKCE (modo estático) ou redirecionamento para o servidor de login, chamadas à API do Discord, registro das permissões aceitas e dados detalhados do perfil (para o admin), `verify_key` estável, convite do bot com servidor escolhido, configurador do bot e preferências locais. |
| `docs/auth-config.js` | Configuração do servidor de login opcional: `apiBase` vazio (`""`) e sem `apiBases` = modo estático; `apiBase` e/ou `apiBases` (lista de URLs) = usa `auth-server/`. Com 2+ servidores, o site testa `GET /health` em todos e escolhe o de menor ping (`healthPath` e `pingTimeoutMs` opcionais). Nunca coloque Client Secret aqui. |
| `docs/voices-data.js` | Catálogo estático gerado por `scripts/build_site_catalog.py` (modos, limites, 309 vozes Edge, idiomas gTTS, vozes eSpeak e idiomas de tradução). Não edite à mão; o site carrega antes de `app.js`. |
| `docs/admin.js` | Login admin com PBKDF2-SHA256 + AES-256-GCM (WebCrypto), painel por permissão, aba **logins** (histórico), bloco “Dados completos do perfil (admin)”, carregamento automático dos registros do servidor de login (`/api/admin/login` + `/api/admin/records`) e status/botão **Sincronizar GitHub** (`POST /api/admin/sync`). |
| `docs/admin-config.js` | Gerado por `scripts/build_admin_data.mjs`: sal, iterações e verificador PBKDF2 (sem usuário/senha em texto claro). |
| `docs/admin-data.enc.json` | Gerado por `scripts/build_admin_data.mjs`: registros cifrados com AES-256-GCM. |
| `docs/.nojekyll` | Faz o Pages publicar os arquivos estáticos diretamente, sem Jekyll. |

### Fluxo do utilizador (login e “Adicionar o Legere Bot”)

O site tem **dois modos** (controlados por `docs/auth-config.js`); o modo servidor de login aceita **um ou vários servidores**:

- **Modo estático (padrão, `apiBase: ""`):** o login usa **authorization code + PKCE (S256)** direto no navegador, sem
  Client Secret; os registros (login, servidores, autorizações, `verify_key`) ficam apenas no `localStorage` deste navegador.
- **Modo servidor de login (`apiBase` preenchido):** o botão **Entrar com Discord** (e o convite do bot) redireciona para
  `${apiBase}/oauth/login`; o servidor [`auth-server/`](auth-server/README.md) guarda `state` + PKCE + `client_secret`,
  troca o código, grava login/servidores/autorizações/`verify_key` e devolve o utilizador ao site com
  `?auth=ok&handoff=...` (código de uso único, 2 min). O site troca o handoff em `POST /api/handoff` por uma sessão de 12h
  (guardada em `sessionStorage`), carrega o perfil em `GET /api/me` e o painel admin carrega tudo automaticamente. Nenhum
  token do Discord ou Client Secret é gravado no banco nem devolvido ao site.
- **Vários servidores de login (`apiBases` com 2+ URLs):** o site testa `GET <servidor>/health` em todos ao mesmo tempo
  e usa o que responder mais rápido (menor ping). Se todos falharem, usa o servidor guardado (se ainda estiver na lista)
  ou o primeiro (`apiBase`/primeiro de `apiBases`). O escolhido fica em `sessionStorage` (`ttsbot.auth_server`) e é
  mantido no retorno do OAuth (`?auth=ok&handoff=...`) e enquanto houver sessão ativa; o `admin.js` usa o mesmo servidor.
  Com um único servidor configurado não há teste de ping (comportamento igual ao anterior). Opcionais: `healthPath`
  (padrão `/health`) e `pingTimeoutMs` (padrão `2500`).

Passos:

1. **Login de demonstração:** usuário `Utilizauser`, senha `PassFuckingHard123`.
   > ⚠️ **Aviso de segurança:** essa senha está escrita no `app.js` (código público) e roda só no navegador.
   > É apenas um portão visual de demonstração, **não é segurança real** — qualquer pessoa pode ler o código ou pular essa etapa.
2. **“Entrar com Discord”** (`login`): o site redireciona para o Discord usando **authorization code + PKCE (S256)** com os escopos
   `identify email guilds messages.read`. O Discord devolve `?code=...&state=...`; o site valida o `state`, troca o código em
   `POST https://discord.com/api/v10/oauth2/token` usando apenas `client_id` + `code_verifier` (**sem Client Secret**) e guarda o
   token somente em `sessionStorage`. A URL é limpa em seguida.
   > O escopo `messages.read` é restrito no Discord (pode exigir aprovação do aplicativo); se o Discord não o conceder, o login
   > continua funcionando com os escopos aprovados e o `/oauth2/@me` mostra somente os que foram realmente aceitos.
3. **“Adicionar o Legere Bot ao meu servidor”** (`bot_invite`): mesmo fluxo code + PKCE, com os escopos
   `bot identify messages.read applications.commands` e as permissões `137743424` (Ver Canais, Enviar Mensagens, Inserir Links,
   Anexar Arquivos, Adicionar Reações, Ler Histórico, Conectar, Falar, Gerenciar Apelidos, Usar Emojis Externos).
   É a tela do Discord com **Adicionar um bot a um servidor**, **Acessar seu nome de usuário, avatar e faixa**,
   **Ler todas as mensagens** e **Criar comandos**, além do seletor **Adicionar ao servidor**.
   O Discord redireciona com `?code=...&guild_id=...&permissions=...&state=...`; o site captura o servidor e as permissões,
   troca o código pelo token e registra o evento.
   > O escopo `bot` **não** aparece na lista de escopos do token do Discord (ele apenas adiciona o bot ao servidor). Por isso o
   > site sempre inclui `bot` (e `applications.commands`) no registro quando o retorno veio do fluxo de adicionar o bot.
   > O convite não pede `guilds` (para a tela mostrar somente esses quatro itens); o servidor onde o bot entrou vem de
   > `guild_id`, e o nome do servidor aparece no painel admin (o perfil público não mostra servidores). Quando o convite é
   > iniciado pelo perfil com um servidor escolhido, o site envia `guild_id` + `disable_guild_select=true` e guarda o nome
   > escolhido para o registro/admin; sem servidor escolhido, o nome aparece como `Servidor <id>`.
4. **Perfil público mínimo:** com o token (modo estático), o site chama `GET /oauth2/@me` (fonte da verdade para os escopos realmente concedidos e
   para conferir que o token é do aplicativo `1587907732684410983`), `GET /users/@me` (perfil) e, se `guilds` foi concedido,
   `GET /users/@me/guilds` (servidores). No modo servidor, o perfil vem de `GET /api/me`. No perfil público aparecem somente o
   **avatar**, o **nome de exibição**, o **`@usuário`**, o **convite do bot com a escolha do servidor** (primeiro item da aba
   **Bot e voz**), o **configurador de voz e preferências**, os **Primeiros passos no Discord** e os **Comandos do Legere
   Bot** com botão Copiar em cada comando; o **código de verificação (`verify_key`)** com botão **Copiar código**, as opções
   de administrador e os comandos `/set` gerados ficam na aba **Avançados**. ID, nome de usuário, discriminador, e-mail,
   verificação de e-mail, idioma, MFA, assinatura, avatar/banner (hash), cor de destaque, flags, conta do sistema, permissões
   aceitas, servidores visíveis e as respostas completas de `/users/@me` e `/oauth2/@me` **não aparecem na tela pública**: ficam
   guardados no registro (local e/ou no servidor de login) e são exibidos somente na **área administrativa**.
5. **`verify_key`:** cada utilizador recebe um código estável `LGRE-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX` (34 caracteres). No modo
   servidor ele é gerado e guardado no banco; no modo estático é gerado no navegador e guardado em
   `localStorage` (`legere.verifykeys.v1`), mantendo-se o mesmo a cada novo login. O código aparece no perfil do utilizador
   (aba **Avançados**) e em todos os registros do painel admin.
6. **Registro:** no modo estático cada retorno é salvo no `localStorage` deste navegador em `legere.authorizations.v1` (até 100
   registros, atualizados por `(usuário, origem, servidor do bot)`); no modo servidor o registro é gravado no banco do
   `auth-server/` (e uma cópia local é mantida como reserva). Além dos campos básicos (permissões, servidor do bot, lista de
   servidores, `manageableGuilds`, `guildsFromCache`), o registro guarda `verifyKey`, `email`, `permissions`, `loginAt`,
   `authorizedAt`, `userAgent`, `authMethod` (`static` ou `server`), `profile` (campos detalhados normalizados), `rawUser`
   (resposta de `GET /users/@me`) e `rawAuth` (resposta de `GET /oauth2/@me`). Registros de outros aplicativos são descartados.
   Registros antigos gravados antes desta atualização não têm esses campos até o utilizador entrar novamente; no admin eles
   aparecem com o aviso “Sem dados detalhados neste registro”.

### Perfil público, convite do bot e configurador

Depois de entrar com o Discord, o perfil mostra o essencial da conta e duas abas: **Bot e voz** (padrão) e **Avançados**
(seletor com `#profile-tab-main`/`#profile-tab-advanced`; a aba Avançados fica oculta por padrão e é restaurada para a aba
principal a cada nova visita ao perfil).

Na aba **Bot e voz**, nesta ordem:

- **1. Adicionar o Legere Bot ao seu servidor** (primeiro item, em destaque): o seletor **“Servidor onde adicionar o bot”**
  lista os servidores em que o utilizador pode adicionar o bot (proprietário, **Administrador** ou **Gerenciar Servidor**). Ao
  escolher um servidor e clicar em **Adicionar o Legere Bot**, o site inicia o fluxo `bot_invite` com `guild_id=<servidor>` e
  `disable_guild_select=true`, então o Discord já abre com aquele servidor selecionado. A opção **“Escolher o servidor no
  Discord”** mantém o comportamento anterior (o Discord mostra o seletor de servidor). O nome do servidor escolhido é guardado
  em `sessionStorage` (`ttsbot.oauth_guild_name`) antes do redirecionamento e usado em `botGuildName` no registro/admin, já que
  o convite não pede o escopo `guilds`. Como o token retornado pelo convite também não tem `guilds`, o seletor de convite e o
  configurador reutilizam a última lista de servidores gerenciáveis salva neste navegador em `legere.guilds.v1` (atualizada a
  cada login com o escopo `guilds`) enquanto não houver uma consulta nova. O botão **“Adicionar o Legere Bot ao meu servidor”**
  da tela “Adicionar o bot e entrar com o Discord” (primeiro botão dessa tela, antes de **Entrar com Discord**) continua
  disponível para quem ainda não entrou (nesse caso, o Discord pede para escolher o servidor).
- **2. Sua voz e preferências:** o configurador de modo de voz, idioma/voz, velocidade, tom, volume e apelido (catálogo em
  `docs/voices-data.js`) com os botões **Aplicar pelo site** e **Salvar neste navegador**, logo no começo da página.
- **Primeiros passos no Discord:** lista numerada na ordem em que o bot precisa ser configurado: `/setup #canal-de-texto`
  (ex.: `/setup #geral`, com permissão de Administrador; sem canal o bot abre um seletor) para definir o canal de mensagens
  lido pelo bot, `/join` em um canal de voz, mensagem no canal configurado ou `/tts sua mensagem` para testar o áudio, e
  ajustes pelo site ou `/settings`; também cita `/leave` e `/help`.
- **Comandos do Legere Bot:** lista de 13 comandos (dentro do bloco recolhível “Ver a lista de comandos”) com descrição e botão
  **Copiar** em cada um: `/join`, `/leave`, `/setup`, `/settings`, `/voices`, `/tts`, `/set`, `/clear`, `/help`, `/ping`,
  `/invite`, `/translation_languages` e `/setserverviaping` (administrador; mostra o ping dos servidores do bot e deixa escolher um).

Na aba **Avançados** ficam as opções que o utilizador comum não precisa usar:

- **Seu código de verificação:** exibe o `verify_key` do utilizador com o botão **Copiar código** e uma nota explicando onde
  ele fica guardado (no navegador, no modo estático, ou no servidor de login e no painel admin).
- **Usar comandos `/set` no Discord:** seletor **“Servidor (para salvar as preferências neste navegador)”**, botão **Limpar
  preferências**, lista **Comandos gerados** e botão **Copiar todos os comandos**.
- **Configurações do servidor (pedem permissão de administrador):** bloco recolhível (`#config-server-settings`) com prefixo,
  prefixo obrigatório, modo/voz padrão do servidor, `autojoin`, `xsaid`, `botignore`, `require_voice`, `audience_ignore`,
  `text_in_voice`, `skip_emoji`, `translation`, `translation_lang`, `msg_length`, `char_limit`, `queue_limit` e
  `repeated_characters`.
- **Nota de privacidade:** aviso de que os dados detalhados do perfil ficam somente na área administrativa.

Na tela “Adicionar o bot e entrar com o Discord”, a URI de redirecionamento e a explicação dos escopos ficam no bloco
recolhível **Avançados (URI de redirecionamento e escopos)**; os botões principais são **Adicionar o Legere Bot ao meu
servidor** (verde, primeiro) e **Entrar com Discord**.

O configurador **“Sua voz e preferências”** permite escolher modo de voz, idioma/voz, velocidade, tom, volume e demais opções
em selects e sliders (catálogo em `docs/voices-data.js`) e oferece **dois caminhos**:

1. **Aplicar pelo site** — quando o servidor de login está conectado (`docs/auth-config.js` com `apiBase`) e o utilizador entrou
   com o Discord. O site envia `PUT /api/me/preferences` ao `auth-server/`, que guarda as preferências pessoais do utilizador; o
   Legere Bot as busca em `GET /api/bot/preferences` em até ~20 segundos (veja [Servidor de login opcional](#servidor-de-login-opcional-auth-server)).
2. **Comandos `/set`** — em qualquer modo (inclusive no site estático, sem backend), o configurador continua montando comandos
   `/set` prontos para colar no canal do Discord do servidor, exibidos na aba **Avançados** (seção **Usar comandos `/set` no
   Discord**).

Detalhes:

- **Servidor:** o seletor lista somente servidores em que o utilizador pode aplicar configurações segundo `GET /users/@me/guilds`
  (proprietário do servidor, permissão **Administrador** ou **Gerenciar Servidor**). Sem o escopo `guilds` (por exemplo, quem só
  adicionou o bot pelo site), o seletor fica com a opção geral “Sem servidor” e o configurador continua gerando comandos pessoais.
- **Configurações do servidor:** `command_prefix` → `/set command_prefix prefix:<valor>`, `required_prefix` →
  `/set required_prefix tts_prefix:<valor>`, `server_mode` → `/set server_mode mode:<edge|gtts|espeak>`, `server_voice` →
  `/set server_voice voice:<valor>`, `xsaid`, `autojoin`, `botignore`, `require_voice`, `audience_ignore`, `text_in_voice`,
  `skip_emoji` e `translation` → `/set <nome> value:true|false`, `translation_lang` → `/set translation_lang target_lang:<valor>`
  (select com os idiomas do catálogo), `msg_length` → `/set msg_length seconds:<valor>`, `char_limit` / `queue_limit` →
  `/set <nome> value:<valor>` e `repeated_characters` → `/set repeated_characters value:<valor>`.
- **Preferências pessoais por modo:** o configurador mantém um preset separado para `edge`, `gtts` e `espeak` (voz/idioma,
  velocidade, e tom/volume só no `edge`). O seletor de modo pessoal (`mode`) tem a opção “Manter como está (padrão do servidor)”;
  cada modo mostra os seus próprios campos:
  - **Idioma/voz:** o filtro de idioma lista as localidades do modo (142 no Edge, 69 idiomas no gTTS, códigos do eSpeak); no Edge
    ele escolhe a primeira voz daquela localidade (ou a padrão `en-US-AriaNeural` se for a localidade dela) e depois você pode
    trocar a voz no select; no gTTS/eSpeak o filtro define a própria voz (código do idioma). A primeira opção é sempre
    “Usar padrão do servidor (voz padrão do modo)”.
  - **Velocidade (`speaking_rate`):** campo de texto + slider com a faixa do modo (`edge`/`gtts`: 0.25 a 4.0, passo 0.05,
    1 = normal; `espeak`: 80 a 450 palavras por minuto, passo 5).
  - **Tom (`pitch`):** inteiro de −50 a 50 Hz, só no modo `edge` (some e desabilita em `gtts`/`espeak`).
  - **Volume (`volume`):** inteiro de −90 a 100%, só no modo `edge`.
  - **Apelido:** `nick` → `/set nick nickname:<valor>`.
  - Os campos pessoais geram `/set mode mode:<valor>`, `/set voice voice:<valor>`, `/set speaking_rate speaking_rate:<valor>`,
    `/set voice_tuning pitch value:<valor>`, `/set voice_tuning volume value:<valor>` (somente `edge`) e `/set nick nickname:<valor>`.
- **Aplicar pelo site:** o botão **Aplicar pelo site** (habilitado só no modo servidor de login com sessão ativa) valida os campos
  com as mesmas regras do `auth-server/` (voz existente no catálogo do modo, faixas, inteiros) e envia só o modo (se escolhido) e o
  preset do modo em edição em `PUT /api/me/preferences`. Campos vazios de um preset já gerenciado pelo servidor são enviados como
  `null` (reset); num preset ainda não definido no servidor só os campos preenchidos são enviados. Mensagens exibidas:
  `Preferências aplicadas pelo site (revisão N). O bot aplica em até ~20 segundos.`,
  `Preferências já estavam iguais no servidor (revisão N).`, `Nenhuma alteração para aplicar.` ou o erro retornado. Se a rota ainda
  não existir no servidor (404) o configurador continua funcionando para gerar `/set`. No modo estático, o botão fica desabilitado
  com a nota “Modo estático: o site não envia preferências ao bot...”. Ao carregar o perfil no modo servidor de login, o site busca
  `GET /api/me/preferences` e sobrepõe o preset de cada modo que já tenha valores no servidor.
- Valores com espaço são colocados entre aspas (`"..."`) nos comandos gerados. Cada comando tem botão **Copiar** e há o botão
  **Copiar todos os comandos**.
- **Preferências locais:** os campos preenchidos podem ser salvos no `localStorage` (`legere.botconfig.v1`), separados por
  `${userId}|${guildId || "global"}`, junto com o mapa `config-presets` (presets por modo) e as chaves planas do modo em edição
  (compatibilidade). Na aba **Avançados**, trocar o servidor no seletor carrega as preferências salvas daquele contexto e
  **Limpar preferências** remove apenas as do contexto atual.
- **Limite honesto:** no modo estático o site não tem backend e **não altera o banco de dados do bot diretamente** — só gera os
  comandos `/set`, que o Legere Bot aplica quando o utilizador os envia no Discord (por isso as opções de servidor exigem permissão
  de Administrador/Gerenciar Servidor). Com o servidor de login conectado e `AUTH_SERVER_URL`/`BOT_SYNC_SECRET` no bot, o botão
  **Aplicar pelo site** envia as preferências pessoais de voz diretamente ao bot. Use `/settings` para conferir os valores atuais e
  `/setup` para escolher o canal de texto.
- **Catálogo do site:** `docs/voices-data.js` é gerado a partir de `ttsbot/catalog.py` e `ttsbot/data/edge_voices.json` por
  `python scripts/build_site_catalog.py` (use `--check` para falhar se estiver desatualizado; há teste em `tests/test_site_catalog.py`).
  Ao mudar limites ou a lista de vozes no bot, rode o script e faça commit do arquivo gerado.

### Escopos exibidos no painel admin

O painel mostra **somente as permissões realmente presentes nos dados** (mais `bot`, que sempre aparece e é obrigatório).
Cada permissão vira uma **aba**, dividida em duas colunas: **Utilizadores** (quem concedeu) e **Servidores** (servidores onde o bot
foi adicionado, vindos de `guild_id` no fluxo de convite). A aba `bot` lista todos os utilizadores/servidores que adicionaram o
Legere Bot. Os dados são filtrados pelo Client ID `1587907732684410983`: tokens e registros de outros aplicativos nunca aparecem.

Escopos reconhecidos (os mesmos do Gerador de URL OAuth2 do Discord): `bot`, `applications.commands`, `identify`, `email`,
`connections`, `guilds`, `guilds.join`, `guilds.members.read`, `gdm.join`, `rpc`, `rpc.notifications.read`, `rpc.voice.read`,
`rpc.voice.write`, `rpc.video.read`, `rpc.video.write`, `rpc.screenshare.read`, `rpc.screenshare.write`, `rpc.activities.write`,
`webhook.incoming`, `messages.read`, `applications.builds.read`, `applications.store.update`, `applications.entitlements`,
`role_connections.write`, `openid`, `applications.commands.permissions.update`.

O site pede apenas os escopos necessários nos dois botões (login e adicionar o bot). Se você gerar um convite manualmente pelo
Developer Portal com outros escopos e o utilizador autorizar pelo fluxo do site, o `/oauth2/@me` mostrará os escopos concedidos;
os demais escopos da lista ficam prontos para aparecer no painel caso existam registros com eles.

### Área administrativa criptografada

A área admin fica no rodapé do site (**Área administrativa**, link `#admin`) ou em
<https://mundumignotum.github.io/ttsbot-free/#admin>. Ela é separada do portão de demonstração e funciona assim:

- **Credenciais nunca em texto claro:** `docs/admin.js` e `docs/admin-config.js` não contêm o usuário nem a senha admin.
  A partir de `usuario + "\0" + senha`, o navegador deriva 64 bytes com **PBKDF2-HMAC-SHA256** (sal aleatório de 16 bytes,
  210.000 iterações). Os primeiros 32 bytes são a chave **AES-256-GCM**; os últimos 32 bytes são o verificador salvo em
  `docs/admin-config.js`.
- **Dados cifrados:** `docs/admin-data.enc.json` contém `iv` (12 bytes), `salt` e `ciphertext||tag` (AES-256-GCM, AAD
  `legere-admin-v1:<iterações>`). Sem a senha correta o conteúdo é ilegível; a senha errada falha antes mesmo de tentar descriptografar.
- **Painel:** após o login, o painel combina o blob criptografado, os registros do servidor de login (quando
  `docs/auth-config.js` tem `apiBase`) e os registros locais deste navegador, mostra o resumo, as abas por permissão
  (`bot` primeiro, `applications.commands`, `identify`, `email`, `guilds`, ...), as colunas de utilizadores e servidores e a
  aba **logins** (última, marcada como `histórico`), que lista **todos os logins e convites** do mais recente para o mais
  antigo com data, `verify_key`, e-mail, escopos, servidores, servidor/permissões do bot (no convite), User-Agent e método
  (`servidor de login` ou `navegador (estático)`). A linha **Fonte** mostra `blob criptografado: N`, `local deste navegador: N`,
  `servidor de login: N registro(s)` (ou `não configurado`, ou `falha ao carregar (...)`) e registros ignorados. O botão
  **Atualizar servidor** recarrega `/api/admin/records` reutilizando o token administrativo de 8h (renovando-o se expirar), e
  **Baixar registros (JSON)** exporta todos os registros visíveis (blob + servidor + locais) em `legere-admin-registros.json`
  (pronto para `scripts/build_admin_data.mjs --input`). Também há **Limpar registros locais**.
- **Dados completos do perfil (admin):** cada cartão de utilizador tem um bloco expansível `<details>` com ID, nome de usuário,
  nome de exibição, discriminador, e-mail, e-mail verificado, idioma (locale), MFA ativo, assinatura (Nitro), avatar/banner (hash),
  cor de destaque, flags públicas, flags, conta do sistema, chips dos servidores visíveis pelo escopo `guilds` (até 30 + “+N
  outro(s)”) e, em `<details>` aninhados, as respostas completas de `GET /users/@me` e `GET /oauth2/@me`. Os campos de perfil são
  agregados dos registros do utilizador (o mais novo sobrescreve campos não nulos; campos que só existem em registros antigos,
  como o e-mail vindo do login, são preservados). Registros antigos sem esses dados mostram “Sem dados detalhados neste registro”.
- **Limite honesto do site estático:** o GitHub Pages não tem backend. O blob em `docs/` é público (cifrado) e só é atualizado
  quando você roda o gerador e faz push. Registros feitos por visitantes ficam no `localStorage` de cada navegador; a agregação
  entre navegadores **não é automática**. Para agregação automática de verdade, publique o servidor de login opcional
  [`auth-server/`](auth-server/README.md) e preencha `apiBase` em `docs/auth-config.js`: o servidor faz a troca de código OAuth
  com o Client Secret guardado só nele (nunca no frontend), guarda login/servidores/autorizações/`verify_key` e o painel admin
  carrega tudo ao desbloquear. Com `GITHUB_TOKEN` no servidor, ele também **criptografa os registros e commita o novo
  `docs/admin-data.enc.json` de volta no GitHub** (um commit por sincronização, sem alterar `docs/admin-config.js`), então o
  site publicado passa a mostrar os novos registros sem rodar o gerador à mão. Sem o servidor, cada pessoa exporta o JSON
  pelo painel (`legere-admin-registros.json`) e você consolida com o script.
- **Aviso:** como o blob e o verificador são públicos, use uma senha admin **forte e exclusiva**; a criptografia protege contra
  visitantes casuais sem a senha, mas não substitui autenticação de servidor. Se a senha admin for exposta (por exemplo, compartilhada
  em chat), troque-a rodando novamente o gerador e fazendo push.

#### Gerando/atualizando os dados admin

Pré-requisito: Node.js 18+ (testado com Node 24). O gerador usa apenas módulos nativos (`node:crypto`, `node:fs`), sem dependências extras.

```powershell
cd D:\BOT
$env:ADMIN_USERNAME = "seu_usuario_admin"
$env:ADMIN_PASSWORD = "sua_senha_admin_forte"
# opcional: --input legere-admin-registros.json (exportado pelo painel admin)
node scripts/build_admin_data.mjs --input legere-admin-registros.json
Remove-Item Env:ADMIN_USERNAME, Env:ADMIN_PASSWORD
```

- Sem `--input`, o script gera um blob válido com lista vazia (é o estado inicial versionado).
- Com `--input`, aceita `{ "records": [...] }` (formato exportado pelo painel), a resposta de `GET /api/admin/records` do
  `auth-server/` (`{ application, records, users }`) ou uma lista `[...]`; normaliza os campos (incluindo `id`, `email`,
  `verifyKey`/`verify_key`, `permissions`, `guildsFromCache`, `loginAt`, `authorizedAt`, `userAgent`, `authMethod`), força `bot`
  em registros de convite e ignora registros inválidos ou de outros aplicativos (o Client ID precisa ser `1587907732684410983`).
  Os dados detalhados do perfil (`profile`, `rawUser` e `rawAuth`) são preservados no blob cifrado; se `profile` não existir, os
  campos são derivados de `rawUser` quando possível. O script também aceita o JSON de `--input` com registros `login` do servidor.
- Saídas: `docs/admin-config.js` (novo sal + verificador) e `docs/admin-data.enc.json` (novo blob cifrado). Como o sal muda a cada
  execução, rodar o gerador invalida o blob anterior — sempre faça commit dos dois arquivos juntos e use as mesmas credenciais.
- O script imprime apenas contagens; nunca grava o usuário ou a senha em arquivo.

### Servidor de login opcional (`auth-server/`)

Para guardar os logins no servidor e enviá-los automaticamente ao painel admin (login, servidores, autorizações, escopos,
perfil e `verify_key`), use a pasta [`auth-server/`](auth-server/README.md):

- **Node.js 18.17+**, zero dependências externas (`node:http`, `node:crypto`, `fetch`; não precisa de `npm install`).
- Fluxo: `GET /oauth/login` (gera `state` de 32 bytes + PKCE S256 e redireciona ao Discord) → `GET /oauth/callback`
  (valida `state` de uso único com 10 min de validade e `iss === "https://discord.com"`, troca o código em
  `https://discord.com/api/oauth2/token` com `client_id` + `client_secret` + `code_verifier`, consulta `/users/@me`,
  `/oauth2/@me` e `/users/@me/guilds` se `guilds` foi concedido, gera `verify_key` estável e grava no banco JSON) → redireciona ao
  site com `?auth=ok&handoff=...` (código de uso único válido por 2 minutos).
- API do site: `POST /api/handoff` (código → sessão de 12h), `GET /api/me`, `POST /api/logout` e
  `GET`/`PUT /api/me/preferences` (preferências de voz do utilizador: `mode`, `presets.edge`, `presets.gtts`, `presets.espeak`).
- API do bot: `GET /api/bot/preferences?since=<rev>` com o cabeçalho `X-Bot-Secret` igual a `BOT_SYNC_SECRET` (16 a 512
  caracteres, o mesmo valor no bot e no servidor). Devolve só as preferências alteradas desde `rev`; sem `BOT_SYNC_SECRET`
  configurado responde `503` (`/health` mostra `botSync: { enabled }`). CORS libera também `PUT` para permitir o botão
  **Aplicar pelo site**.
- API admin: `POST /api/admin/login` (mesmas credenciais admin do site, token de 8h), `GET /api/admin/records`
  (inclui o status `github`) e `POST /api/admin/sync` (força a sincronização imediata com o GitHub).
- **GitHub sync (opcional):** com `GITHUB_TOKEN` (PAT fine-grained com **Contents: Read and write** neste repositório),
  o servidor lê `docs/admin-config.js` do repositório, confere `ADMIN_USERNAME`/`ADMIN_PASSWORD` contra o verificador,
  compara os registros do banco com o blob remoto descriptografado e, se mudou, criptografa tudo com AES-256-GCM (mesmo
  sal/iterações/verificador, IV novo) e cria **um único commit** alterando apenas `docs/admin-data.enc.json`
  (`chore(admin): sincroniza blob criptografado (N registro(s))`). Roda no boot, após cada login/convite (debounce de
  `GITHUB_SYNC_DEBOUNCE_SECONDS`, padrão 20 s) e pelo botão **Sincronizar GitHub** do painel admin. Variáveis opcionais:
  `GITHUB_TOKEN`, `GITHUB_REPO` (padrão `MundumIgnotum/ttsbot-free`), `GITHUB_BRANCH` (padrão `main`),
  `GITHUB_SYNC_DEBOUNCE_SECONDS` (0–3600, padrão 20). Sem `GITHUB_TOKEN`, o sync fica desativado (`state: disabled`) e o
  restante do servidor funciona igual. Detalhes em [`auth-server/README.md`](auth-server/README.md).
- Banco JSON (`DB_PATH`, padrão `auth-server/data/store.json`): grava login, servidores, autorizações, escopos, perfil,
  `verify_key` e metadados; **tokens do Discord não são gravados** e `state`, handoffs e tokens de sessão/admin só ficam como hash
  SHA-256. O Client Secret fica apenas em variável de ambiente (`DISCORD_CLIENT_SECRET`). O `server.mjs` também lê
  automaticamente `auth-server/.env` (ou `./.env`), sem sobrescrever variáveis já definidas no host; o `.env` é ignorado pelo Git.
- CORS restrito a `ALLOWED_ORIGINS` (mais a origem de `PUBLIC_SITE_URL`); `return_to` só aceita origens permitidas.
- **Ativar no site:** publique o servidor (ex.: segundo servidor Node no Wispbyte, Railway, Render, Fly.io ou VPS), cadastre
  `https://SEU_BACKEND/oauth/callback` em **OAuth2 → Redirects**, copie `.env.example` para `.env`/variáveis do host
  (`DISCORD_CLIENT_SECRET`, `DISCORD_REDIRECT_URI`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `PUBLIC_SITE_URL`, `ALLOWED_ORIGINS`,
  `DB_PATH`, `PORT`/`SERVER_PORT`, e opcionalmente `BOT_SYNC_SECRET`) e coloque a URL pública em `docs/auth-config.js`
  (`apiBase`, sem barra no final). Para usar **vários servidores de login**, liste as URLs em `apiBases` (ex.:
  `apiBases: ["https://auth1.exemplo.com", "https://auth2.exemplo.com"]`): o site testa `GET /health` em cada um,
  escolhe o de menor ping e mantém o escolhido no retorno do OAuth. Cada servidor precisa da origem do site em
  `PUBLIC_SITE_URL`/`ALLOWED_ORIGINS` (para o ping e a API passarem no CORS) e do respetivo `/oauth/callback` cadastrado
  no Discord. Para voltar ao modo estático, deixe `apiBase: ""` e não defina `apiBases`.
- **Preferências de voz pelo site (bot → auth-server):** cada utilizador logado pode usar **Aplicar pelo site**; o `auth-server/`
  guarda as preferências no banco JSON (`preferences[userId]` + `meta.prefsRevision`) e o bot as busca a cada
  `AUTH_SYNC_INTERVAL_SECONDS` (padrão 20 s) com `AUTH_SERVER_URL` + `BOT_SYNC_SECRET` (o mesmo `BOT_SYNC_SECRET` do servidor).
  O bot aplica no SQLite local (`user_voice`/`userinfo.voice_mode`) com as mesmas regras de `resolve_profile`; o cursor fica em
  `meta.prefs_sync_revision` e não avança em erro de rede/HTTP. Sem essas variáveis no bot, a sincronização fica desligada e os
  comandos `/set` continuam sendo a forma de aplicar.
- **Nunca** faça commit do `.env` nem do Client Secret. Se o host apagar arquivos a cada reinício, use disco/volume persistente
  para o banco. Guia completo: [`auth-server/README.md`](auth-server/README.md).

### URIs de redirecionamento (adicione em **OAuth2 → Redirects**)

O site calcula a URI sozinho (`origem + caminho da pasta`, sempre com barra no final) e mostra na tela. Cadastre no Developer Portal:

- `https://mundumignotum.github.io/ttsbot-free/` — URL pública do GitHub Pages (cadastre exatamente assim, com a barra no final)
- `http://localhost:8000/` — para testar localmente com `python -m http.server 8000 --directory docs`
- Se você abrir o site por outro endereço/domínio personalizado, cadastre também a URI exibida na tela (`Copiar URI`).
- **No modo servidor de login:** cadastre também `https://SEU_BACKEND/oauth/callback` (a mesma URL de `DISCORD_REDIRECT_URI`).
  Nesse modo a tela de login mostra a URI do servidor (`<apiBase>/oauth/callback`) em vez da URI do site.

Sem a URI exata cadastrada, o Discord mostra o erro `Invalid OAuth2 redirect_uri` (tanto no login quanto no botão de adicionar o bot).

### Publicando o site (GitHub Pages)

O Pages deste repositório está configurado com origem no branch `main`, pasta `/docs`. O arquivo `docs/.nojekyll` evita o processamento Jekyll e permite que o Pages publique os arquivos estáticos **diretamente**, sem depender do GitHub Actions, quando o Actions está desabilitado ou indisponível.

> **Observação sobre o GitHub Actions neste repositório:** no momento da publicação, os runners hospedados do GitHub ficaram presos em fila (degradação do Actions e fila presa também em outro repositório da mesma conta). Por isso o Actions foi temporariamente desativado em **Settings → Actions → General** para o Pages publicar direto via `.nojekyll`. Os testes foram rodados localmente (`224 passed, 4 skipped`) e o workflow [`.github/workflows/tests.yml`](.github/workflows/tests.yml) continua no repositório para quando o Actions for reativado.

1. Envie o repositório para o GitHub (veja [Publicando no GitHub](#publicando-no-github)).
2. No repositório: **Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `main` / pasta `/docs` → Save** (o script `scripts/publish.ps1` já tenta configurar isso pela API).
3. O site fica em `https://mundumignotum.github.io/ttsbot-free/`; qualquer push para `main` que altere `docs/` republica o site.
4. Volte em **OAuth2 → Redirects** e adicione exatamente essa URL (com a barra no final).
5. Abra o site, faça o login de demonstração (`Utilizauser` / `PassFuckingHard123`) e clique em **Entrar com Discord** ou em **Adicionar o Legere Bot ao meu servidor**.
6. Para o painel admin, abra **Área administrativa** (`#admin`) e entre com as credenciais definidas no gerador.

### Testando localmente

```powershell
D:\BOT\.venv\Scripts\python.exe -m http.server 8000 --directory D:\BOT\docs
# abra http://localhost:8000/ e cadastre http://localhost:8000/ em OAuth2 -> Redirects
```

> O login admin usa WebCrypto (PBKDF2/AES-GCM), que funciona em `https://` e em `http://localhost`; em `http://` com outro host o navegador pode bloquear o `crypto.subtle`.

---

## Comandos

Todos os comandos funcionam como **slash** (`/join`) e como **prefixo** (`-join`, com o prefixo configurado no servidor).

### Principais

| Comando | Descrição |
| --- | --- |
| `/join` (`-join`) | Entra no canal de voz em que você está. |
| `/leave` (`-leave`) | Sai do canal de voz. |
| `/clear` (`-clear`, `-skip`) | Limpa a fila de mensagens. |
| `/setup [canal]` (`-setup [#canal]`) | Define o canal de texto que o bot lê (precisa de Gerenciar Servidor). |
| `/settings` (`-settings`) | Mostra as configurações atuais do servidor. |
| `/help [comando]` (`-help`, `-set`, `-set voice_tuning`) | Ajuda no estilo do bot original. |

### Extras

| Comando | Descrição |
| --- | --- |
| `/voices` (`-voices`, `-langs`, `-languages`) | Lista paginada de vozes do modo atual (com botões de navegação). |
| `/tts <mensagem>` (`-tts <texto>`) | Gera o áudio TTS e envia como arquivo no canal. |
| `/uptime` | Há quanto tempo o bot está online. |
| `/botstats` | Estatísticas do bot (servidores, latência, etc.). |
| `/channel` | Mostra o canal configurado. |
| `/ping` (`-ping`, `-lag`) | Latência atual. |
| `/invite` | Link para convidar o bot / servidor de suporte. |
| `/setserverviaping` (`-setserverviaping`) | **Administrador.** Mostra cada servidor do bot com o status/ping e abre um menu para escolher um servidor fixo ou voltar ao **Automático** (menor ping, com failover). Veja [Vários servidores do bot](#vários-servidores-do-bot-pool-de-tts). |
| `/premium` (`-premium`, `-purchase`, `-donate`) | Explica que tudo é grátis (subcomandos `info`, `list`, `activate`, `deactivate` mantidos por compatibilidade). |

### Menus de contexto (clique com o botão direito em uma mensagem → Apps)

- **Speak with their voice!** — fala a mensagem usando a voz de quem a enviou.
- **Speak with your voice!** — fala a mensagem usando a sua voz.

### Dono do bot (ocultos)

- `-sync` — força a sincronização global dos comandos slash.
- `-set bot_ban <user> <true|false>` — bane/desbane um usuário do bot.
- `-set gtts_disabled <true|false>` — desliga/liga o modo gTTS temporariamente.

---

## Configurações por servidor (`/set`) e limites

Use `/set <configuração> <valor>` (ou `-set ...`). Deixar o valor em branco geralmente reseta para o padrão.
Algumas configurações exigem permissão de **Administrador** (limites, canal, papel requerido, prefixo, avatar, etc.).

| Configuração | Descrição | Padrão |
| --- | --- | --- |
| `channel` | Canal de texto lido pelo bot (use `/setup`). | — |
| `required_role` | Cargo necessário para usar o bot. | — |
| `xsaid` | Falar `<nome> said` antes de cada mensagem. | `True` |
| `autojoin` | Entrar no canal de voz automaticamente quando alguém fala. | `False` |
| `botignore` | Ignorar mensagens de bots e webhooks. | `True` |
| `skip_emoji` | Remover emojis das mensagens. | `False` |
| `text_in_voice` | Ler mensagens enviadas no chat de canais de voz. | `False` |
| `require_voice` | Exigir que quem fala esteja no mesmo canal de voz do bot. | `True` |
| `audience_ignore` | Ignorar a plateia de canais de palco (Stage). | `True` |
| `translation` | Traduzir as mensagens antes de falar. | `False` |
| `translation_lang` | Idioma de destino da tradução (ex.: `pt`, `en`, `ja`). | — |
| `command_prefix` | Prefixo dos comandos de texto no servidor (até 5 caracteres, no máx. 1 espaço). | `-` |
| `required_prefix` | Prefixo obrigatório para uma mensagem ser lida (ex.: `tts`). | — |
| `mode` | Seu modo de voz pessoal (`edge`, `gtts`, `espeak`; em branco = padrão do servidor). | padrão do servidor |
| `server_mode` | Modo de voz padrão do servidor. | — |
| `voice` | Sua voz pessoal no modo atual (em branco = padrão do servidor). | — |
| `server_voice` | Voz padrão do servidor para o modo atual. | — |
| `speaking_rate` | Velocidade da fala (`edge`/`gtts`: 0.25–4.0; `espeak`: 80–450 wpm). | `1.0` / `150` |
| `voice_tuning pitch [valor]` | Ajuste de tom em Hz (-50 a 50), somente modo Edge; em branco reseta. Atalhos de prefixo: `-set pitch [valor]`. | `0` |
| `voice_tuning volume [valor]` | Ajuste de volume em % (-90 a 100), somente modo Edge; em branco reseta. Atalhos de prefixo: `-set volume [valor]`. | `0` |
| `nick [user] [apelido]` | Substitui seu nome na fala (`<apelido> said`); em branco reseta. | — |
| `avatar [imagem]` | Define o avatar do bot **neste servidor** (PNG/JPEG, grátis; requer Gerenciar Apelidos). Em branco reseta. | — |
| `msg_length` | Duração máxima de cada áudio em segundos. | `30` |
| `char_limit` | Limite de caracteres da mensagem (antes de virar TTS). | `1500` |
| `queue_limit` | Máximo de mensagens aguardando na fila. | `20` |
| `repeated_characters` | Máximo de letras repetidas seguidas (ex.: `heeeeello` → `heeello`). `0` desliga. | `0` (desligado) |

> **Limite de subcomandos do Discord:** o Discord permite no máximo 25 subcomandos por grupo. Por isso
> `pitch` e `volume` ficam em `/set voice_tuning pitch|volume` no slash, enquanto `-set pitch 5` e
> `-set volume 20` continuam funcionando como atalhos ocultos de prefixo.

### Valores ilimitados

Os limites `msg_length`, `char_limit`, `queue_limit` e `repeated_characters` aceitam **ilimitado**:

- Palavras aceitas: `unlimited`, `ilimitado`, `ilimitada`, `ilimitados`, `ilimitadas`, `inf`, `infinite`, `infinity`, `none`, `off`, `disabled`, `no`, `nolimit`, `no_limit`, `no-limit`, `max`, `semlimite`, `sem_limite`, `sem-limite`, `sem limite`, `∞`.
- O número **`0`** também significa **sem limite** (em `repeated_characters`, `0` = recurso desligado).
- `msg_length` também aceita durações: `30`, `90s`, `2m`, `1h`, `1h30m`, `1m 30s`, `1,5m`, `2 horas`, `5 minutos`, `15 segundos`.

Exemplos:

```
/set char_limit unlimited
/set queue_limit ilimitado
/set msg_length 0
/set msg_length 2m
/set repeated_characters 3
/set repeated_characters unlimited
```

Quando `msg_length` é `0`/ilimitado, o FFmpeg não recebe `-t` e o áudio toca até o fim.
Quando `char_limit` é `0`/ilimitado, mensagens de qualquer tamanho são aceitas (o texto é dividido em
pedaços para a síntese e concatenado). `queue_limit` `0`/ilimitado remove o limite da fila — use com
consciência, pois mensagens muito longas ficam em cache/uso de rede.

---

## Vários servidores do bot (pool de TTS)

O Legere Bot pode ser servido por **várias instâncias dele mesmo**: um único bot conectado ao Discord (o
**bot principal**) e N instâncias extras rodando o mesmo código em **modo servidor/worker**, que só geram o
áudio TTS via HTTP. Se uma instância cair ou falhar, o bot principal troca para outra na hora; no modo
automático escolhe sempre a de **menor ping**; e se nenhuma responder, gera o áudio localmente como antes.

> Se você **não quer um bot principal fixo** (qualquer servidor pode hospedar o bot e assumir se o atual cair),
> use o [modo cluster](#5-modo-cluster-sem-servidor-chefe) da seção 5.

```text
Discord  <-->  Bot principal (DISCORD_TOKEN, BOT_SERVERS=...)  --HTTP-->  Worker 1 (BOT_SERVER_MODE=worker)
                         |  (cache local + fallback)            --HTTP-->  Worker 2 (BOT_SERVER_MODE=worker)
                         +--> síntese local (se todos falharem)  --HTTP-->  ...
```

### 1. Rodar uma instância como servidor (worker)

Na instância extra (outro servidor/host com o repositório clonado), configure:

```env
BOT_SERVER_MODE=worker
BOT_SERVER_SECRET=um-segredo-forte-com-16-ou-mais-caracteres
BOT_SERVER_NAME=worker-2
BOT_SERVER_PORT=8080            # opcional; no Wispbyte/Pterodactyl usa SERVER_PORT automaticamente
BOT_SERVER_CONCURRENCY=2        # sínteses simultâneas (1 a 16)
```

- **Não precisa de `DISCORD_TOKEN`** (o worker não conecta no Discord; o `bot.py` desvia para o servidor HTTP).
- Sem `BOT_SERVER_SECRET` (ou com menos de 16 caracteres) o worker se recusa a iniciar e sai com erro no log.
- `BOT_SERVER_NAME` é o nome exibido no `/setserverviaping` e em `GET /health` (padrão: hostname).
- Endpoints expostos (todos exigem o cabeçalho `X-Bot-Server-Secret` igual a `BOT_SERVER_SECRET`; sem ele ou
  com valor errado respondem `401`):
  - `GET /health` → `{"ok": true, "service": "legere-tts-server", "protocol": 1, "name": "...", "uptime_seconds": ...}`
  - `POST /synth` com JSON `{"text": "...", "mode": "edge|gtts|espeak", "voice": "...", "rate": 1.0, "pitch": 0, "volume": 0}`
    → devolve os bytes do áudio (`audio/mpeg` ou `audio/wav`, cabeçalhos `X-Cache-Hit` e `X-File-Ext`). O worker usa o
    cache de áudio local dele; textos inválidos dão `400` e falha do motor TTS dá `502`.
  - `GET/POST /settings/changes` → diário de configurações usado pelo compartilhamento automático entre os
    servidores (veja [Configurações compartilhadas entre os servidores](#6-configurações-compartilhadas-entre-os-servidores)).
- Use **HTTPS** (ex.: o domínio público do Wispbyte/reverse proxy) e não exponha o worker sem o segredo.

### 2. Apontar o bot principal para os workers

No **bot principal** (o que tem `DISCORD_TOKEN`), configure:

```env
BOT_SERVERS=worker-2=https://legere-2.wispbyte.app,worker-3=https://legere-3.wispbyte.app
BOT_SERVER_SECRET=um-segredo-forte-com-16-ou-mais-caracteres   # o MESMO dos workers
BOT_SERVER_PING_INTERVAL_SECONDS=15   # 5 a 3600 (padrão 15)
BOT_SERVER_PING_TIMEOUT_SECONDS=3     # 0,5 a 60 (padrão 3)
BOT_SERVER_SYNTH_TIMEOUT_SECONDS=45   # 5 a 300 (padrão 45)
```

- `BOT_SERVERS` aceita `nome=https://url` ou só `https://url`, separados por vírgula, ponto e vírgula ou quebra de
  linha (até 24 servidores; sem `https://` o bot completa com `https://`; URLs repetidas/inválidas são ignoradas;
  nomes repetidos ganham ` (2)`). Sem nome, o bot deriva do host (ex.: `legere-2`).
- Se `BOT_SERVERS` estiver preenchido mas `BOT_SERVER_SECRET` faltar/for curto, o pool fica **desligado** (aviso no
  log) e o bot usa somente a síntese local — o resto continua funcionando.

### 3. Como a escolha e o failover funcionam

- **Ping periódico:** a cada `BOT_SERVER_PING_INTERVAL_SECONDS` o bot chama `GET /health` em todos os servidores ao
  mesmo tempo e mede o tempo de resposta (status `online`, `offline`, `unauthorized` ou `error`).
- **Automático (padrão):** cada mensagem vai para o servidor **online de menor ping**.
- **Manual (`/setserverviaping`):** cada mensagem vai para o servidor fixado, mesmo que outro tenha ping menor.
- **Failover na hora:** se o servidor escolhido falhar em `POST /synth` (erro HTTP, timeout, conexão recusada ou
  áudio vazio), o bot o coloca em descanso por 30 s e tenta o próximo servidor online **na mesma mensagem**. No modo
  manual o servidor continua fixado; quando o ping/cooldown confirmar que ele voltou, o bot volta a usá-lo.
- **Fallback local:** se nenhum servidor estiver online ou todos falharem, o bot gera o áudio localmente (mesmos
  motores `edge`/`gtts`/`espeak`), com aviso no log no máximo a cada 60 s.
- **Cache local primeiro:** o cache de áudio do bot principal (`DATA_DIR/cache`) é consultado antes de qualquer
  servidor; o áudio recebido de um worker também é gravado nesse cache, então mensagens repetidas não saem do host.
- A escolha (automático ou servidor fixado) fica salva no SQLite do bot (`meta.bot_servers_mode` e
  `meta.bot_servers_pinned`) e é restaurada ao reiniciar; se a URL fixada deixar de existir, volta ao automático.

### 4. `/setserverviaping` (escolher manualmente ou automático)

Comando híbrido `/setserverviaping` (ou `-setserverviaping`), **somente em servidor e para quem tem permissão de
Administrador** (igual ao `/setup`):

1. O bot faz um ping novo em todos os servidores e mostra o embed **Bot Servers** com o modo atual, qual servidor
   está em uso e um campo por servidor: status, ping em ms, URL, marca `pinned`, descanso após erro e último erro.
2. Abre um menu com **Automatic (lowest ping)** e uma opção por servidor (ex.: `worker-2 — 42 ms`, `worker-3 — offline`).
3. Ao escolher, o bot salva a preferência, atualiza o embed/menu e passa a usar o servidor escolhido. No slash a
   mensagem é efêmera (só você vê); só quem rodou o comando pode usar o menu; após 5 minutos o menu é desativado.
4. Servidores offline ou `unauthorized` continuam aparecendo no menu para você ver o status e também podem ser
   fixados; enquanto estiverem offline, o bot faz failover automático para outro servidor online.

> **Wispbyte:** o plano grátis permite **1 servidor por conta**. Para ter workers, use outras contas/servidores
> (o servidor de login já usa a 2ª conta) ou outro host/VPS. Em cada worker do Wispbyte use o mesmo repositório com
> `PY_FILE=Wispbyte/bot.py`, `REQUIREMENTS_FILE=Wispbyte/requirements.txt`, `BOT_SERVER_MODE=worker` e
> `BOT_SERVER_SECRET` (sem `DISCORD_TOKEN`); a porta HTTP sai de `SERVER_PORT`. Detalhes em
> [`Wispbyte/README.md`](Wispbyte/README.md).

### 5. Modo cluster (sem servidor chefe)

No modo `worker` (seções 1–4) existe um **bot principal fixo**: se o servidor onde ele roda cair, o bot fica fora do
ar até ele voltar. No **modo cluster** (`BOT_SERVER_MODE=cluster`) não existe servidor chefe: **todas as instâncias
são iguais**, rodam o mesmo código e uma delas é escolhida por votação para conectar o bot no Discord. Se quem
estiver rodando o bot cair, **outra assume sozinha** em poucos segundos.

```text
Nó 1 (cluster)  <--HTTP /peer/*-->  Nó 2 (cluster)  <--HTTP /peer/*-->  Nó 3 (cluster)
      |                                    |                                    |
      +-- todos expõem GET /health e POST /synth (TTS) -----------------------+
      +-- votação por maioria: 1 vira líder (conecta no Discord) e usa os outros como workers de TTS
      +-- o líder replica o SQLite (snapshots) nos seguidores; se ele cair, outro assume e restaura o banco
```

Em **cada nó** (repositório completo, o mesmo `BOT_SERVER_SECRET` e a lista completa em `BOT_SERVERS`, **incluindo
o próprio nó**):

```env
BOT_SERVER_MODE=cluster
BOT_SERVER_NAME=wisp            # nome DESTE nó; mude para o nome dele em cada nó (wisp / acl / nex)
BOT_SERVERS=wisp=https://legere-1.wispbyte.app,acl=https://acl-exemplo.aclclouds.online,nex=http://n6.nexcloud.in:2009
BOT_SERVER_SECRET=um-segredo-forte-com-16-ou-mais-caracteres   # o MESMO nos três nós
DISCORD_TOKEN=seu_token_aqui    # em todo nó que pode hospedar o bot (veja BOT_CLUSTER_CAN_LEAD)
# Opcionais (padrões entre parênteses):
# BOT_CLUSTER_CAN_LEAD=1                    # 1 = pode hospedar o bot; 0 = só vota, gera TTS e guarda snapshots (não precisa de DISCORD_TOKEN)
# BOT_CLUSTER_HEARTBEAT_SECONDS=2           # 0,5 a 30: intervalo do batimento cardíaco do líder
# BOT_CLUSTER_LEASE_SECONDS=6               # 3 a 120: validade do líder sem batimento (fica sempre >= 3x o batimento)
# BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS=5   # 2 a 300: intervalo dos snapshots do SQLite
# BOT_CLUSTER_SOLO_FALLBACK=1               # 1 = sozinho por 2,5x o aluguel (~15 s) o no hospeda o bot; 0 = exige maioria sempre
# BOT_SETTINGS_SYNC_INTERVAL_SECONDS=20     # 5 a 3600: troca das configuracoes salvas com os outros nos
```

- **`BOT_SERVER_NAME`** precisa ser exatamente um dos nomes de `BOT_SERVERS` (sem diferenciar maiúsculas/minúsculas).
- **`BOT_SERVERS`** lista **todos** os nós do cluster, inclusive o próprio; cada URL precisa ser alcançável pelos
  outros nós (HTTPS recomendado; use `http://` explícito quando for HTTP puro, como no NexCloud).
- **Quórum:** o líder precisa da maioria dos nós (`N // 2 + 1`): com **3 nós**, 2 confirmam o líder e o bot continua
  no ar se **1** nó cair. Com 2 nós, os dois precisam estar no ar para eleger normalmente; se um cair, o outro só
  assume pelo fallback solo (abaixo) depois da carência — por isso use **pelo menos 3 nós** para sobreviver a uma
  queda sem depender dele.
- **Fallback solo (um nó só):** se **nenhum** outro nó de `BOT_SERVERS` responder por `2,5 ×
  BOT_CLUSTER_LEASE_SECONDS` (≈ 15 s com o padrão de 6 s), o nó sozinho se declara líder solo e hospeda o bot, em
  vez de ficar repetindo eleições perdidas (`did not win the election ... (1/2 votes)`). Enquanto estiver sozinho
  ele renova o próprio aluguel; quando qualquer outro nó voltar a responder, confirma o quórum e sai do modo solo
  automaticamente (o nó que volta entra como seguidor e recebe os snapshots). Se um nó ficar isolado por uma
  partição de rede por mais que a carência, ele também assume — nesse caso podem existir dois bots conectados até a
  rede voltar; quando voltar, vale o termo mais alto e só um continua. Para nunca arriscar isso, use
  `BOT_CLUSTER_SOLO_FALLBACK=0`: aí o bot só roda com maioria e fica offline enquanto não houver quórum.
- **Quem pode hospedar o bot:** em cada nó que pode virar líder é preciso ter `DISCORD_TOKEN` e o restante do `.env`
  (as mesmas configurações do bot: `AUTH_SERVER_URL`, `BOT_SYNC_SECRET`, etc.), porque qualquer um deles pode
  assumir. Em nós mais fracos (pouca RAM), use `BOT_CLUSTER_CAN_LEAD=0` e dispense `DISCORD_TOKEN`: esse nó só vota,
  gera TTS e guarda snapshots. Mantenha pelo menos **2 nós** com `DISCORD_TOKEN` (idealmente todos os 3).
- **Eleição e failover:** os nós trocam batimentos (`POST /peer/lease`) e votos (`POST /peer/vote`) protegidos por
  `X-Bot-Server-Secret`; só o líder confirmado no quórum conecta o bot no Discord (os seguidores **não** carregam
  `discord.py`, então ficam leves). Sem votos suficientes o líder **se desliga sozinho** (não existe "bot duplicado"
  durante a troca) e os seguidores elegem outro em cerca de `BOT_CLUSTER_LEASE_SECONDS` + alguns décimos de segundo
  (padrão ~6–8 s); se nenhum outro nó responder por mais que a carência, ele volta a assumir sozinho pelo fallback
  solo.
- **Estabilidade em servidores lentos/instáveis:** o aluguel padrão (6 s) é curto para hosts grátis atrás de proxy; se
  o bot ficar trocando de nó toda hora (`stopped being the bot host`, `term` subindo rápido), aumente
  `BOT_CLUSTER_HEARTBEAT_SECONDS=3` e `BOT_CLUSTER_LEASE_SECONDS=15` em todos os nós (o failover passa a levar
  ~15–17 s, mas há bem menos trocas por engasgos) e use `BOT_CLUSTER_CAN_LEAD=0` no nó mais fraco (ex.: ACLClouds
  grátis) para o bot não ir parar nele. `Settings sync request ... failed` e envios de snapshot abortados
  (`/peer/snapshot`) são só o outro nó fora do ar ou lento: o bot continua funcionando e tenta de novo sozinho.
- **Banco replicado:** o líder envia snapshots consistentes do SQLite (`DATA_DIR/ttsbot.db`) aos seguidores quando o
  banco muda e ao assumir um novo mandato; quem ganhar a eleição restaura o snapshot mais novo **antes** de conectar
  o bot. Alterações feitas nos últimos segundos antes de uma queda brusca (entre dois snapshots) podem se perder;
  reduza `BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS` se isso importar.
- **TTS:** o nó que está hospedando o bot sintetiza localmente e usa os outros nós como workers (ping, menor ping e
  failover das seções 3 e 4). O `/setserverviaping` no líder mostra os outros nós (o próprio nó não aparece).
- **Voz nos nós:** o nó que hospeda o bot precisa de uma `libopus` para tocar áudio no Discord. Em Linux x86_64
  (inclusive Alpine/musl) o bot usa a cópia embutida em `ttsbot/libs/linux-x86_64-musl/libopus.so.0` quando não há
  `libopus` no sistema; em imagens glibc instale o pacote (`apt install libopus0`) ou defina `OPUS_PATH`. O log de
  inicialização mostra `Loaded libopus from ...` ou um aviso `Could not load libopus (OpusNotLoaded)` com os caminhos
  tentados. Seguidores e workers de TTS não precisam dela.
- **Endpoints internos** (todos exigem `X-Bot-Server-Secret`): além de `GET /health` e `POST /synth`, cada nó expõe
  `GET /peer/status`, `POST /peer/lease`, `POST /peer/vote` e `POST /peer/snapshot`. Para conferir um nó:
  `GET https://<url-do-no>/peer/status` com o cabeçalho `X-Bot-Server-Secret` → mostra `role`
  (`follower`/`candidate`/`leader`), `term`, `leader`, `active_leader`, `quorum`, `solo` (hospedando sozinho pelo
  fallback), `solo_fallback`, `snapshot` e `bot_running`.
- O nó que caiu e voltou entra como seguidor e recebe o snapshot atual do líder automaticamente; não é preciso
  reconfigurar nada.
- **Configurações compartilhadas:** além do snapshot, todos os nós mantêm uma réplica das configurações no próprio
  `DATA_DIR/ttsbot.db` (via `GET/POST /settings/changes`); ao virar líder, o nó reaplica por cima do snapshot as
  configurações locais que ele ainda não tinha. Veja
  [Configurações compartilhadas entre os servidores](#6-configurações-compartilhadas-entre-os-servidores).

### 6. Configurações compartilhadas entre os servidores

Com `BOT_SERVERS` e `BOT_SERVER_SECRET` configurados (no bot principal + workers, ou em todos os nós do cluster),
os servidores **compartilham automaticamente as configurações salvas**: canal de setup, cargo e prefixo obrigatórios,
prefixo de comandos, idioma de tradução, modo de voz do servidor, vozes por servidor e por usuário
(`speaking_rate`, `pitch`, `volume`), usuários banidos do bot, modo de voz do usuário e apelidos (`/set nick`).

- **Quem não tem, recebe:** se um servidor não tem um valor (banco novo, resetado ou que nunca foi configurado),
  ele copia o valor de um servidor que tem.
- **Mais recente vence:** quando mais de um servidor tem valores diferentes para o mesmo campo, vale a alteração
  **mais recente** — cada campo é comparado separadamente (ex.: um servidor tem o canal de setup mais novo e outro
  tem a voz mais nova; os dois valores são combinados). Em empate de horário, o nome do servidor decide, então
  mantenha os relógios dos servidores razoavelmente sincronizados. Remoções e resets (ex.: `/set nick` sem nome,
  voz removida) também são replicados e não "ressuscitam" a partir de outro servidor.
- **Valores antigos:** configurações que já existiam antes desta versão (ou antes de ativar o compartilhamento) são
  semeadas como as mais antigas: servem para preencher quem não tem o dado, mas perdem para qualquer alteração
  feita depois em qualquer servidor.
- **Como funciona:** cada servidor grava um diário de alterações no próprio `DATA_DIR/ttsbot.db` (o relógio lógico
  fica em `DATA_DIR/sync_clock.json`; o nome do servidor é `BOT_SERVER_NAME` ou um nome aleatório salvo em
  `DATA_DIR/sync_origin.txt`). A cada `BOT_SETTINGS_SYNC_INTERVAL_SECONDS` o servidor que está rodando o bot troca
  esse diário com cada peer de `BOT_SERVERS` via `GET/POST /settings/changes` (protegido por `X-Bot-Server-Secret`,
  o mesmo de `/health` e `/synth`); os workers/nós do cluster guardam uma réplica completa das configurações no
  próprio `DATA_DIR/ttsbot.db`. Não é preciso configurar nada além de `BOT_SERVERS` e `BOT_SERVER_SECRET`.
- **Acompanhar no log:** o bot mostra `Settings sync: applied N change(s) from server '<nome>'` quando aplica
  novidades e um aviso (no máximo a cada 60 s) se algum servidor estiver inacessível; os workers mostram
  `Settings replica applied N change(s) received from '<nome>'`. Sem `BOT_SERVERS` ou sem um `BOT_SERVER_SECRET`
  válido o compartilhamento fica desligado (o resto continua funcionando igual).
- Use `BOT_SETTINGS_SYNC_INTERVAL_SECONDS` (5 a 3600, padrão `20`) para mudar a frequência da troca.

---

## Modos de voz e ajustes de voz

| Modo | Nome | Como funciona | Voz padrão |
| --- | --- | --- | --- |
| `edge` | Edge Neural TTS (padrão) | Online, grátis, sem chave (`edge-tts`), ~309 vozes neurais em 142 localidades. Suporta `speaking_rate`, `pitch` e `volume`. Textos longos são divididos em pedaços de 1200 caracteres e concatenados via FFmpeg. | `en-US-AriaNeural` |
| `gtts` | Google Translate TTS | Online, grátis, sem chave (`gTTS`), 69 idiomas. Suporta `speaking_rate` (aplicado com o filtro `atempo` do FFmpeg). | `en` |
| `espeak` | eSpeak NG | Local, offline, requer o binário `espeak-ng` instalado. Suporta `speaking_rate` em palavras por minuto (80–450). | `en` |

- Nomes antigos `polly` e `gcloud` são aceitos e mapeiam para `edge`.
- `/voices` mostra as vozes do seu modo efetivo; `/set voice` e `/set server_voice` têm autocomplete.
- As vozes podem ser buscadas por ID exato (`en-US-AriaNeural`), parcial (`AriaNeural`, `en-US-Ari`) ou nome amigável (`Hollie Online`).
- **Tradução:** `/set translation True` + `/set translation_lang pt` traduz cada mensagem antes do TTS usando o endpoint público do Google Translate (com retry e endpoint alternativo automáticos). Nenhuma chave de API é necessária.
- **Cache:** os áudios são guardados em `data/cache/` com chave SHA-256 de `modo|voz|velocidade|tom|volume|texto`, limitado por `CACHE_MAX_MB`.

---

## Docker

```bash
cp .env.example .env   # preencha o DISCORD_TOKEN
docker compose up -d --build
```

A imagem instala `ffmpeg` e `espeak-ng`, e o volume `ttsbot-data` persiste o SQLite e o cache em `/app/data`.

### Wispbyte (plano grátis, sem root)

O Wispbyte não tem `ffmpeg` nem `apt` na imagem Python. A pasta [`Wispbyte/`](Wispbyte/README.md) traz o ponto de
entrada e o `requirements.txt` específicos para lá — com `imageio-ffmpeg` (binário do FFmpeg embutido) e detecção
automática em `Wispbyte/bot.py` — sem alterar o código normal do bot. No painel, use `PY_FILE=Wispbyte/bot.py`,
`REQUIREMENTS_FILE=Wispbyte/requirements.txt` e clone o repositório inteiro. A mesma pasta também serve para rodar
um worker do pool de servidores (`BOT_SERVER_MODE=worker`, veja
[Vários servidores do bot](#vários-servidores-do-bot-pool-de-tts)). Guia completo:
[`Wispbyte/README.md`](Wispbyte/README.md).

---

## Testes

```powershell
# testes offline (rápidos, sem rede)
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q

# inclui testes online (Edge TTS, gTTS, tradução)
$env:TTSBOT_ONLINE_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest -q
```

A suíte cobre: limpeza de texto (emojis, menções, spoilers, URLs, anexos, forwards, `xsaid`, letras repetidas), limites e valores ilimitados, divisão de textos longos, SQLite, catálogo de vozes idiomas, perfis/resolução de modo, síntese/cache/FFmpeg, pipeline de mensagens, árvore de comandos slash, validação do payload, help e autocomplete, pool de servidores do bot (worker HTTP `GET /health` + `POST /synth`, ping/failover/cooldown, seleção manual/automática e `/setserverviaping`), modo cluster (eleição por quórum, aluguel do líder, snapshots do SQLite, failover com 3 nós, retorno do nó antigo como seguidor e fallback solo quando só um nó responde) e a marca `Legere Bot` (`BOT_NAME` e rodapés).

Servidor de login opcional (Node.js 18+; não usa rede nem credenciais reais):

```powershell
cd D:\BOT\auth-server
npm test        # ou: node --test test/*.test.mjs
```

---

## Publicando no GitHub

O projeto já está publicado em **<https://github.com/MundumIgnotum/ttsbot-free>** (branch `main`), com o site em **<https://mundumignotum.github.io/ttsbot-free/>**. O `.env`, o `.venv` e `data/` ficam de fora pelo `.gitignore`; apenas `.env.example` (modelo sem segredos) é versionado.

Para publicar ou atualizar, use `scripts/publish.ps1`. Ele aceita um **Personal Access Token (PAT)** digitado de forma segura (classic com escopos `repo` + `workflow`, ou fine-grained com Contents/Administration/Pages/Workflows), a variável `GITHUB_TOKEN`, ou `-UseStoredCredential` para reaproveitar a credencial do GitHub já salva no Windows (GitHub Desktop / Git Credential Manager), sem nunca imprimir nem gravar o token:

```powershell
cd D:\BOT
# Reaproveita a credencial salva no Windows (conta MundumIgnotum):
.\scripts\publish.ps1 -UseStoredCredential

# Se a politica de execucao do PowerShell bloquear scripts:
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -UseStoredCredential

# Ou informe um PAT manualmente (entrada oculta):
.\scripts\publish.ps1
```

O script:

1. verifica se `.env`, `data/` ou `.venv/` não estão rastreados pelo git (`.env.example` é permitido) — mantenha também Client Secret, token do bot, chave pública e credenciais admin fora de `docs/` e de qualquer arquivo versionado;
2. autentica em `GET /user`;
3. cria o repositório público (padrão `ttsbot-free`) se ainda não existir, ou reaproveita o existente;
4. configura o remote `origin` e envia a branch `main` usando o token apenas no cabeçalho temporário do push;
5. configura o GitHub Pages com origem no branch `main`, pasta `/docs`, via API (o `docs/.nojekyll` faz o deploy estático direto quando o Actions está desabilitado e evita Jekyll; com o Actions disponível, o Pages usa o build interno);
6. define a homepage do repositório e mostra as URLs do repositório e do site.

Se o PAT não tiver permissão de Pages, ative manualmente em **Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `main` / pasta `/docs` → Save**. Se o site ficar preso em "building" por causa de runners do Actions em fila, desative o Actions em **Settings → Actions → General** e faça um novo push (ou aguarde o incidente do GitHub normalizar).

Para publicar manualmente: crie um repositório público vazio no GitHub e rode

```powershell
git remote add origin https://github.com/<USUARIO>/<REPO>.git
git push -u origin main
```

Depois ative o Pages em **Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `main` / pasta `/docs` → Save`. O arquivo `docs/.nojekyll` já está incluído no repositório.

---

## Estrutura do projeto

```
D:\BOT
├─ bot.py                      # ponto de entrada
├─ requirements.txt            # dependências de execução
├─ requirements-dev.txt        # + pytest
├─ Dockerfile / docker-compose.yml / .dockerignore
├─ start.bat / start.ps1       # inicialização no Windows
├─ .env.example                # modelo de configuração (copie para .env)
├─ pytest.ini
├─ ttsbot/
│  ├─ bot_core.py              # TTSBot: checks, sync, erros
│  ├─ config.py / constants.py / limits.py / text.py / chunking.py
│  ├─ database.py              # SQLite (aiosqlite)
│  ├─ catalog.py               # vozes Edge/gTTS/eSpeak e idiomas
│  ├─ data/edge_voices.json    # catálogo embutido de vozes Edge
│  ├─ profiles.py              # modo/voz/velocidade efetivos
│  ├─ pipeline.py              # decide se a mensagem vira TTS e enfileira
│  ├─ player.py                # fila, prefetch na RAM e reprodução por servidor
│  ├─ server_pool.py           # pool de servidores do bot: ping, menor ping, failover, escolha manual
│  ├─ settings_sync.py         # compartilhamento das configurações salvas entre os servidores (LWW por campo)
│  ├─ worker_server.py         # modo worker: servidor HTTP (GET /health, POST /synth, GET/POST /settings/changes)
│  ├─ cluster.py               # modo cluster (sem servidor chefe): eleição, snapshots do SQLite e supervisor do bot
│  ├─ prefs_sync.py            # busca preferências de voz aplicadas pelo site
│  ├─ tts/
│  │  ├─ engines.py            # síntese Edge/gTTS/eSpeak + cache
│  │  └─ translate.py          # tradução gratuita
│  ├─ ui.py / help.py / autocomplete.py
│  └─ cogs/
│     ├─ main.py               # join, leave, clear
│     ├─ other.py              # help, tts, voices, uptime, botstats, ping, menus
│     ├─ settings.py           # settings, setup e grupo /set
│     ├─ servers.py            # /setserverviaping (menu de servidores do bot com ping)
│     ├─ premium.py            # compatibilidade (tudo grátis)
│     └─ owner.py              # comandos de dono
├─ docs/                       # site (GitHub Pages): index.html, style.css, app.js, auth-config.js, admin.js, admin-config.js, admin-data.enc.json, .nojekyll
├─ auth-server/                # servidor de login opcional (Node 18+, zero deps): server.mjs, db.mjs, github-sync.mjs, package.json, .env.example, README.md, test/
├─ Wispbyte/                   # implantação no Wispbyte: bot.py (FFmpeg via imageio-ffmpeg), requirements.txt, .env.example, README.md
├─ scripts/
│  ├─ publish.ps1              # publica no GitHub + configura Pages em main:/docs
│  └─ build_admin_data.mjs     # gera admin-config.js + admin-data.enc.json (PBKDF2 + AES-256-GCM)
├─ tests/                      # suíte pytest (inclui test_branding.py, test_bot_servers.py e test_cluster.py)
└─ .github/workflows/tests.yml # CI (pytest; requer GitHub Actions habilitado)
```

---

## Créditos e licença

- Inspirado e portado de [Discord-TTS/Bot](https://github.com/Discord-TTS/Bot) (AGPL-3.0).
- Vozes neurais via [edge-tts](https://github.com/rany2/edge-tts); Google Translate TTS via [gTTS](https://gtts.readthedocs.io/); [discord.py](https://github.com/Rapptz/discord.py); FFmpeg.
- Este projeto é distribuído sob a **GNU Affero General Public License v3.0** — veja [LICENSE](LICENSE).
