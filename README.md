# TTS Bot Free (Python) 🎙️

Recriação fiel em Python do [Discord-TTS/Bot](https://github.com/Discord-TTS/Bot) — mas **100% gratuita**.
Sem AWS Polly, sem Google Cloud, sem DeepL, sem PostgreSQL e sem Patreon: tudo o que era pago no
original agora funciona de graça, e os limites do servidor são configuráveis (inclusive **ilimitado**).

- **Modos de voz gratuitos:** Edge Neural TTS (`edge`, padrão, ~309 vozes neurais), Google Translate TTS (`gtts`) e eSpeak NG local (`espeak`, opcional).
- **Tradução gratuita:** endpoint público do Google Translate (sem chave de API).
- **Banco de dados:** SQLite local (substitui o PostgreSQL).
- **Paridade de comandos:** comandos híbridos (prefixo `-` + slash), menus de contexto, pipeline de limpeza de mensagens, embeds e mensagens iguais às do original.
- **Novo:** avatar do bot por servidor grátis, limites por servidor com `ilimitado`, ajustes de tom/volume da voz e um site estático de OAuth2 do Discord em `docs/` para GitHub Pages.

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
6. [Site de OAuth2 no GitHub Pages](#site-de-oauth2-no-github-pages)
7. [Comandos](#comandos)
8. [Configurações por servidor (`/set`) e limites](#configurações-por-servidor-set-e-limites)
9. [Modos de voz e ajustes de voz](#modos-de-voz-e-ajustes-de-voz)
10. [Docker](#docker)
11. [Testes](#testes)
12. [Publicando no GitHub](#publicando-no-github)
13. [Estrutura do projeto](#estrutura-do-projeto)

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
| — | Site estático de login OAuth2 do Discord em `docs/` (GitHub Pages) |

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

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `DISCORD_TOKEN` | — | **Obrigatório.** Token do bot (Developer Portal → Bot → Reset Token). |
| `PREFIX` | `-` | Prefixo global dos comandos de texto (pode ser mudado por servidor com `/set command_prefix`). |
| `OWNER_IDS` | vazio | IDs de donos do bot separados por vírgula (comandos ocultos, ex.: `-sync`). |
| `DEV_GUILD_ID` | vazio | ID de um servidor de testes: comandos slash são sincronizados nele (instantâneo). |
| `FFMPEG_PATH` | `ffmpeg` | Caminho do executável do FFmpeg. |
| `ESPEAK_PATH` | vazio | Caminho do `espeak-ng` (se vazio, procura no `PATH`). |
| `DATA_DIR` | `data` | Pasta de dados: banco SQLite, cache de áudio e temporários. |
| `CACHE_MAX_MB` | `256` | Tamanho máximo do cache de áudio em MB (mínimo 16). |
| `SUPPORT_SERVER_INVITE` | vazio | Convite do servidor de suporte exibido em rodapés. |
| `LOG_LEVEL` | `INFO` | Nível de log (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `EDGE_VOICES_REFRESH_HOURS` | `24` | A cada quantas horas atualizar a lista de vozes Edge (`0` = nunca, usa a lista embutida). |
| `DISCORD_CLIENT_ID` | vazio | Opcional — Client ID do aplicativo (usado só como referência; o site em `docs/` já tem o ID público embutido). |
| `DISCORD_CLIENT_SECRET` | vazio | Opcional — **secreto**, apenas para uso no servidor (troca de código OAuth). **Nunca** coloque no site/frontend. |
| `DISCORD_PUBLIC_KEY` | vazio | Opcional — chave pública do aplicativo (interações HTTP). |

---

## Configurando o bot no Discord Developer Portal

1. Acesse <https://discord.com/developers/applications> e crie (ou abra) seu aplicativo.
2. **Bot → Privileged Gateway Intents:** ative **Message Content Intent** (obrigatório para o bot ler mensagens). Salve.
3. **Bot → Token:** copie o token para `DISCORD_TOKEN` no `.env`.
4. **OAuth2 → Redirects:** adicione as URIs de redirecionamento do site (veja a seção seguinte).
5. **Convite do bot:** use o link abaixo (escopos `bot` + `applications.commands`):

   ```
   https://discord.com/oauth2/authorize?client_id=1587907732684410983&scope=bot+applications.commands&permissions=137743424
   ```

   Permissões incluídas: Ver Canais, Enviar Mensagens, Inserir Links, Anexar Arquivos, Adicionar Reações, Ler Histórico, Conectar, Falar, Gerenciar Apelidos e Usar Emojis Externos.

6. Inicie o bot: `python bot.py` (ou `.\.venv\Scripts\python.exe bot.py`). Os comandos slash são sincronizados automaticamente ao conectar (globalmente, ou no `DEV_GUILD_ID` se definido).
7. No servidor, entre em um canal de voz e rode `/setup` (ou `-setup #canal`) no canal de texto que o bot deve ler.

---

## Site de OAuth2 no GitHub Pages

O site está em [`docs/`](docs/) (`index.html`, `style.css`, `app.js`, `.nojekyll`) e é 100% estático. Ele é publicado no GitHub Pages (origem branch `main`, pasta `/docs`) em **<https://mundumignotum.github.io/ttsbot-free/>**.

### Como funciona

1. **Login de demonstração:** usuário `Utilizauser`, senha `PassFuckingHard123`.
   > ⚠️ **Aviso de segurança:** essa senha está escrita no `app.js` (código público) e roda só no navegador.
   > É apenas um portão visual de demonstração, **não é segurança real** — qualquer pessoa pode ler o código ou pular essa etapa.
2. **“Entrar com Discord”:** o site redireciona para o Discord usando o fluxo **Implicit Grant** (`response_type=token`, escopos `identify email`) com o Client ID público `1587907732684410983`.
3. O Discord devolve o token no **fragmento** da URL (`#access_token=...`), que não é enviado a nenhum servidor. O site valida o parâmetro `state`, guarda o token apenas em `sessionStorage` e limpa a URL.
4. O site chama `GET https://discord.com/api/v10/users/@me` com `Authorization: Bearer <token>` e exibe:
   avatar, nome de exibição, `@username`, ID, e-mail (se o escopo `email` for autorizado), e-mail verificado, locale, MFA, assinatura Nitro, hashes de avatar/banner, flags e o JSON completo da API.
5. **Nenhum Client Secret é usado no site.** O fluxo implícito dispensa segredo; o `DISCORD_CLIENT_SECRET` fica somente no `.env` local/servidor. Se um dia você migrar para o fluxo `authorization_code`, a troca de código precisa de um backend (ex.: Cloudflare Worker, Vercel Function) — nunca coloque o segredo no frontend.

### URIs de redirecionamento (adicione em **OAuth2 → Redirects**)

O site calcula a URI sozinho (`origem + caminho da pasta`, sempre com barra no final) e mostra na tela. Cadastre no Developer Portal:

- `https://mundumignotum.github.io/ttsbot-free/` — URL pública do GitHub Pages (cadastre exatamente assim, com a barra no final)
- `http://localhost:8000/` — para testar localmente com `python -m http.server 8000 --directory docs`
- Se você abrir o site por outro endereço/domínio personalizado, cadastre também a URI exibida na tela (`Copiar URI`).

Sem a URI exata cadastrada, o Discord mostra o erro `Invalid OAuth2 redirect_uri`.

### Publicando o site (GitHub Pages)

O Pages deste repositório está configurado com origem no branch `main`, pasta `/docs`. O arquivo `docs/.nojekyll` evita o processamento Jekyll e permite que o Pages publique os arquivos estáticos **diretamente**, sem depender do GitHub Actions, quando o Actions está desabilitado ou indisponível.

> **Observação sobre o GitHub Actions neste repositório:** no momento da publicação, os runners hospedados do GitHub ficaram presos em fila (degradação do Actions e fila presa também em outro repositório da mesma conta). Por isso o Actions foi temporariamente desativado em **Settings → Actions → General** para o Pages publicar direto via `.nojekyll`. Os testes foram rodados localmente (`219 passed, 4 skipped`) e o workflow [`.github/workflows/tests.yml`](.github/workflows/tests.yml) continua no repositório para quando o Actions for reativado.

1. Envie o repositório para o GitHub (veja [Publicando no GitHub](#publicando-no-github)).
2. No repositório: **Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `main` / pasta `/docs` → Save** (o script `scripts/publish.ps1` já tenta configurar isso pela API).
3. O site fica em `https://mundumignotum.github.io/ttsbot-free/`; qualquer push para `main` que altere `docs/` republica o site.
4. Volte em **OAuth2 → Redirects** e adicione exatamente essa URL (com a barra no final).
5. Abra o site, faça o login de demonstração (`Utilizauser` / `PassFuckingHard123`) e clique em **Entrar com Discord**.

### Testando localmente

```powershell
D:\BOT\.venv\Scripts\python.exe -m http.server 8000 --directory D:\BOT\docs
# abra http://localhost:8000/ e cadastre http://localhost:8000/ em OAuth2 -> Redirects
```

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

A suíte cobre: limpeza de texto (emojis, menções, spoilers, URLs, anexos, forwards, `xsaid`, letras repetidas), limites e valores ilimitados, divisão de textos longos, SQLite, catálogo de vozes idiomas, perfis/resolução de modo, síntese/cache/FFmpeg, pipeline de mensagens, árvore de comandos slash, validação do payload, help e autocomplete.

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

1. verifica se `.env`, `data/` ou `.venv/` não estão rastreados pelo git (`.env.example` é permitido);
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
│  ├─ player.py                # fila e reprodução por servidor
│  ├─ tts/
│  │  ├─ engines.py            # síntese Edge/gTTS/eSpeak + cache
│  │  └─ translate.py          # tradução gratuita
│  ├─ ui.py / help.py / autocomplete.py
│  └─ cogs/
│     ├─ main.py               # join, leave, clear
│     ├─ other.py              # help, tts, voices, uptime, botstats, ping, menus
│     ├─ settings.py           # settings, setup e grupo /set
│     ├─ premium.py            # compatibilidade (tudo grátis)
│     └─ owner.py              # comandos de dono
├─ docs/                       # site estático OAuth2 (GitHub Pages): index.html, style.css, app.js, .nojekyll
├─ scripts/publish.ps1         # publica no GitHub + configura Pages em main:/docs
├─ tests/                      # suíte pytest
└─ .github/workflows/tests.yml # CI (pytest; requer GitHub Actions habilitado)
```

---

## Créditos e licença

- Inspirado e portado de [Discord-TTS/Bot](https://github.com/Discord-TTS/Bot) (AGPL-3.0).
- Vozes neurais via [edge-tts](https://github.com/rany2/edge-tts); Google Translate TTS via [gTTS](https://gtts.readthedocs.io/); [discord.py](https://github.com/Rapptz/discord.py); FFmpeg.
- Este projeto é distribuído sob a **GNU Affero General Public License v3.0** — veja [LICENSE](LICENSE).
