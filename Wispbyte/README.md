# Legere Bot no Wispbyte

Esta pasta guarda a versão de implantação do Legere Bot para o **Wispbyte** (plano grátis, imagem Python),
sem mexer no código normal do repositório. O `Wispbyte/bot.py` reaproveita o `bot.py` e o pacote `ttsbot/`
da raiz e cuida só do que o Wispbyte precisa:

- carrega `Wispbyte/.env` (se existir) e depois o `.env` da raiz, sem sobrescrever variáveis não vazias definidas no painel (variáveis vazias são preenchidas pelo `.env`);
- usa automaticamente o FFmpeg embutido no pacote **`imageio-ffmpeg`** quando `FFMPEG_PATH` não aponta para
  um binário disponível (a imagem Python do Wispbyte não tem `ffmpeg` nem `apt`/root);
- guarda SQLite, cache de áudio e temporários em `Wispbyte/data` por padrão.

| Arquivo | Para que serve |
| --- | --- |
| `Wispbyte/bot.py` | Ponto de entrada (`PY_FILE`): resolve o FFmpeg e executa o `bot.py` da raiz. |
| `Wispbyte/requirements.txt` | Dependências do Wispbyte (`REQUIREMENTS_FILE`): as mesmas do bot + `imageio-ffmpeg`. |
| `Wispbyte/.env.example` | Modelo de variáveis (copie para `Wispbyte/.env` ou cadastre no painel). |
| `Wispbyte/README.md` | Este guia. |

> **Importante:** conecte/clone o **repositório inteiro** no Wispbyte. O `Wispbyte/bot.py` precisa do `bot.py`
> e da pasta `ttsbot/` na raiz (`/home/container`). Não suba apenas o conteúdo desta pasta.

---

## Passo a passo no Wispbyte

### 1. Criar o servidor

1. Em <https://wispbyte.com/client>, clique em **Create Server** e escolha o plano grátis.
2. Em **O que ele deve rodar?**, escolha **Python** (não escolha Node.js, Bun, banco de dados etc.).
3. Dê um nome (ex.: `Legere Bot`) e crie o servidor.

### 2. Enviar o código pelo GitHub

1. No painel do servidor, abra a página **GitHub** (GitHub Integration).
2. Informe o repositório `https://github.com/MundumIgnotum/ttsbot-free` e a branch `main`.
3. Faça o **Clone** e confira em **Files** se a raiz `/home/container` ficou com `bot.py`, `ttsbot/`,
   `requirements.txt` e a pasta `Wispbyte/`.
4. Se o seu painel tiver atualização automática, ative; para atualizar manualmente depois, use **Pull** na mesma
   página e reinicie o servidor.

### 3. Configurar o Startup

Abra **Startup** e ajuste os campos (os nomes podem variar um pouco conforme a versão do painel):

| Campo | Valor |
| --- | --- |
| Docker image / Runtime | **Python** (3.11 ou mais recente) |
| App py file / Python startup file (`PY_FILE`) | `Wispbyte/bot.py` |
| Requirements file (`REQUIREMENTS_FILE`) | `Wispbyte/requirements.txt` |
| Additional Python packages (`PY_PACKAGES`) | deixe vazio |

Use os caminhos **relativos à raiz**, sem `./` e sem `/home/container/` na frente. Se você tiver alterado o
comando de início, clique em **Reset to Default**: o comando padrão do Wispbyte instala o arquivo indicado em
`REQUIREMENTS_FILE` (com `pip install -U --prefix .local -r`) e executa `/usr/local/bin/python /home/container/${PY_FILE}`.

### 4. Configurar o token e as variáveis

Escolha **uma** das formas (se usar as duas, valores não vazios do painel têm prioridade):

- **Painel (recomendado):** em **Startup → Server Configuration / Environment Variables**, cadastre
  `DISCORD_TOKEN` com o token do bot.
- **Arquivo:** em **Files**, copie `Wispbyte/.env.example` para `Wispbyte/.env` e edite o token. Esse arquivo
  não é versionado (está no `.gitignore`); nunca faça commit dele.

Variáveis cadastradas no painel **sem valor** (vazias) são preenchidas pelo `.env`. No console, as linhas
`[wispbyte] Env file: ...` e `[wispbyte] Env sources: ...` mostram qual arquivo foi lido e a origem das principais
variáveis (sem imprimir valores de segredos).

Variáveis mais importantes:

| Variável | Valor recomendado no Wispbyte | Observação |
| --- | --- | --- |
| `DISCORD_TOKEN` | token do Developer Portal | Obrigatório. Se o token já foi exposto em chat/log, faça **Reset Token** antes. |
| `FFMPEG_PATH` | vazio | Vazio (ou `ffmpeg`) faz o `Wispbyte/bot.py` achar o binário do `imageio-ffmpeg`. Só preencha para usar outro binário. |
| `ESPEAK_PATH` | vazio | O `espeak-ng` não existe na imagem do Wispbyte; o modo `espeak` fica indisponível. |
| `OPUS_PATH` | vazio | Opcional. Se vazio, o bot usa a `libopus` do sistema e, em Linux x86_64, a cópia embutida em `ttsbot/libs/linux-x86_64-musl/libopus.so.0`. Só preencha para apontar outra biblioteca. |
| `DATA_DIR` | `Wispbyte/data` | SQLite, cache e temporários. Se ficar vazio, o ponto de entrada usa `Wispbyte/data`. |
| `CACHE_MAX_MB` | `64` | O padrão é 256 MB; no plano grátis (1 GB de disco) 64 MB é mais seguro. |
| `BOT_NAME` | `Legere Bot` | Opcional. |
| `LOG_LEVEL` | `INFO` | Opcional (`DEBUG` para investigar problemas). |
| `AUTH_SERVER_URL` | `https://legere-auth.wispbyte.app` | Opcional. URL pública do `auth-server/` (sem barra no final). Ativa a busca das preferências aplicadas pelo botão **Aplicar pelo site**. |
| `BOT_SYNC_SECRET` | segredo de 16 a 512 caracteres | Opcional, porém **obrigatório** para o site enviar preferências ao bot. Use exatamente o mesmo valor cadastrado no `.env` do `auth-server/` (ex.: `openssl rand -hex 32`). Vazio ou com menos de 16 caracteres desliga a sincronização. |
| `AUTH_SYNC_INTERVAL_SECONDS` | `20` | Opcional. De quantos em quantos segundos o bot consulta o servidor de login (5 a 3600; padrão 20). |
| `BOT_SERVERS` | vazio | Opcional (bot principal). Lista dos workers de TTS: `nome=https://url` separados por `,`, `;` ou quebra de linha. Ex.: `BOT_SERVERS=extra1=https://legere-2.wispbyte.app`. Sem isso o bot usa só a síntese local. Com `BOT_SERVER_SECRET`, os servidores também **compartilham as configurações salvas** (canal de setup, vozes, prefixos, limites, apelidos...): quem não tem um dado recebe de quem tem e, quando mais de um tem, vale a alteração mais recente (comparada campo a campo). |
| `BOT_SERVER_SECRET` | vazio | Opcional, porém **obrigatório** para usar o pool. Segredo de 16+ caracteres, o **mesmo** no bot principal e em cada worker. |
| `BOT_SERVER_PING_INTERVAL_SECONDS` | `15` | Opcional (bot principal). Intervalo do ping `GET /health` nos workers (5 a 3600). |
| `BOT_SERVER_PING_TIMEOUT_SECONDS` | `3` | Opcional (bot principal). Timeout de cada ping (0,5 a 60). |
| `BOT_SERVER_SYNTH_TIMEOUT_SECONDS` | `45` | Opcional (bot principal). Timeout de cada `POST /synth` (5 a 300). |
| `BOT_SETTINGS_SYNC_INTERVAL_SECONDS` | `20` | Opcional. Intervalo entre as trocas das configurações salvas com os servidores de `BOT_SERVERS` (5 a 3600). |
| `BOT_SERVER_MODE` | vazio (`bot`) | **Só no worker:** `worker` faz esta instância gerar áudio via HTTP para o bot principal, sem conectar no Discord (não precisa de `DISCORD_TOKEN`). **Cluster (sem chefe):** `cluster` faz todos os nós serem iguais e elegerem quem conecta o bot (veja [Modo cluster](#modo-cluster-sem-servidor-chefe)). |
| `BOT_SERVER_NAME` | vazio | Opcional (worker/cluster). Nome exibido no `/setserverviaping` e em `GET /health` (padrão: hostname). No modo cluster é o nome **deste** nó e precisa existir em `BOT_SERVERS`. |
| `BOT_SERVER_CONCURRENCY` | `2` | Opcional (worker/cluster). Sínteses simultâneas (1 a 16). |
| `BOT_CLUSTER_CAN_LEAD` | `1` | Opcional (cluster). `1` permite que o nó hospede o bot (exige `DISCORD_TOKEN`); `0` faz o nó só votar, gerar TTS e guardar snapshots. |
| `BOT_CLUSTER_HEARTBEAT_SECONDS` | `2` | Opcional (cluster). Intervalo do batimento cardíaco do líder (0,5 a 30 s). |
| `BOT_CLUSTER_LEASE_SECONDS` | `6` | Opcional (cluster). Validade do líder sem batimento; se vencer, ele se desliga e outro é eleito (3 a 120 s, sempre pelo menos 3× o batimento). |
| `BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS` | `5` | Opcional (cluster). Intervalo mínimo entre snapshots do SQLite enviados aos seguidores (2 a 300 s). |
| `BOT_CLUSTER_SOLO_FALLBACK` | `1` | Opcional (cluster). `1` (padrão) faz o nó sozinho assumir e hospedar o bot se nenhum outro nó responder por 2,5× o aluguel (≈ 15 s no padrão); `0` exige maioria sempre (o bot fica offline sem quórum). |

Como o site chega ao bot: o botão **Aplicar pelo site** (configurador em `docs/`) grava as preferências pessoais de voz no
`auth-server/`; o bot consulta `GET /api/bot/preferences` a cada `AUTH_SYNC_INTERVAL_SECONDS` e aplica no SQLite local
(`Wispbyte/data/ttsbot.db`) sem precisar reiniciar. Os comandos `/set` no Discord continuam funcionando normalmente. Se
`AUTH_SERVER_URL` ou `BOT_SYNC_SECRET` estiverem vazios/ inválidos, o console mostra
`Preference sync disabled (set AUTH_SERVER_URL and BOT_SYNC_SECRET to enable)` e o resto do bot funciona igual. Ao aplicar
mudanças, aparece `Applied N voice preference update(s) from the site (revision R)`.

### 5. Iniciar e conferir o console

Clique em **Start** e acompanhe o **Console**. Na primeira vez o pip baixa o `imageio-ffmpeg` (~68 MB; o binário
descompactado tem ~170 MB), então pode demorar um pouco. O esperado é ver algo como:

```
[wispbyte] FFmpeg: /home/container/.local/lib/python3.11/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-...
...
Logged in as Legere Bot#0000
```

Se aparecer `PrivilegedIntentsRequired`, ative **Message Content Intent** em
<https://discord.com/developers/applications> → seu app → **Bot** → **Privileged Gateway Intents** e reinicie.

---

## Rodar como servidor de TTS (worker)

O Legere Bot suporta **um bot só no Discord** apoiado por várias instâncias extras que geram o áudio TTS (veja
[Vários servidores do bot](../README.md#vários-servidores-do-bot-pool-de-tts) no README principal). No Wispbyte,
cada worker é um **servidor separado no painel** (o plano grátis permite **1 servidor por conta**, então os workers
precisam de outras contas/hosts) rodando o **mesmo repositório**:

1. Crie o servidor Python no Wispbyte e clone `https://github.com/MundumIgnotum/ttsbot-free` (branch `main`) como
   no passo a passo acima, com `PY_FILE=Wispbyte/bot.py` e `REQUIREMENTS_FILE=Wispbyte/requirements.txt`.
2. Em **Startup → Server Configuration**, cadastre:
   - `BOT_SERVER_MODE=worker`
   - `BOT_SERVER_SECRET=<mesmo segredo do bot principal, 16+ caracteres>` (ex.: `openssl rand -hex 32`)
   - `BOT_SERVER_NAME=Legere Worker 2` (opcional; é o nome que aparece no `/setserverviaping`)
   - `BOT_SERVER_CONCURRENCY=2` (opcional, 1 a 16)
   - **Não precisa de `DISCORD_TOKEN`** (não conecta no Discord).
   - `DATA_DIR=Wispbyte/data` e `CACHE_MAX_MB=64` continuam recomendados (cache de áudio do worker).
3. A porta HTTP do worker é a variável **`SERVER_PORT`** que o próprio Wispbyte já define (se quiser fixar outra,
   use `BOT_SERVER_PORT`; a ordem é `BOT_SERVER_PORT` → `SERVER_PORT` → `PORT` → `8080`). O worker escuta em
   `0.0.0.0` e usa o domínio público do servidor (ex.: `https://legere-2.wispbyte.app`).
4. Inicie o worker: o console mostra
   `Legere Bot worker server 'Legere Worker 2' listening on http://0.0.0.0:<porta> (GET /health, POST /synth)`.
   Se `BOT_SERVER_SECRET` faltar ou tiver menos de 16 caracteres, ele mostra um erro e para.
5. No **bot principal** (outro servidor), cadastre `BOT_SERVERS=worker2=https://legere-2.wispbyte.app` (separe vários
   por vírgula) e o **mesmo** `BOT_SERVER_SECRET`, faça **Pull** e reinicie. No console do bot principal aparece o
   ping de cada worker online; no Discord, `/setserverviaping` (administrador) mostra os servidores e deixa escolher
   um manualmente ou voltar ao **Automático (menor ping)**. Com o pool ativo, o bot principal também envia as
   configurações salvas (setup, vozes, prefixos, limites, apelidos...) para os workers e recebe de volta o que
   mudou neles: quem não tem um dado recebe de quem tem e, quando mais de um tem, vale a alteração mais recente
   (veja [Configurações compartilhadas entre os servidores](../README.md#6-configurações-compartilhadas-entre-os-servidores)).

Os endpoints do worker (`GET /health`, `POST /synth` e `GET/POST /settings/changes`) exigem o cabeçalho
`X-Bot-Server-Secret`; quem não enviar o segredo certo recebe `401`. O worker não conecta em voz: sintetiza o texto
recebido, devolve `audio/mpeg` (ou `audio/wav` no modo `espeak`) e guarda no próprio `DATA_DIR/ttsbot.db` uma réplica
das configurações salvas do bot (por isso um bot novo ou com banco apagado recupera tudo ao reconectar). Se o worker
cair, o bot principal troca para outro online ou gera o áudio localmente — nenhuma configuração do Discord é perdida.

---

## Modo cluster (sem servidor chefe)

Se você **não quer um servidor chefe fixo** (em que o bot só funciona enquanto o Wispbyte está no ar), todas as
instâncias podem rodar como **nós iguais** no modo cluster (`BOT_SERVER_MODE=cluster`): elas elegem por maioria quem
conecta o bot no Discord e, se quem estiver hospedando o bot cair, outra assume sozinha em poucos segundos. Veja a
seção [Modo cluster](../README.md#5-modo-cluster-sem-servidor-chefe) do README principal.

Use **3 nós** (ex.: Wispbyte + NexCloud + ACLClouds) para sobreviver à queda de 1 nó. Em **cada um deles**:

1. Clone o repositório completo (`https://github.com/MundumIgnotum/ttsbot-free`, branch `main`).
2. Use o mesmo ponto de entrada do Wispbyte (`PY_FILE=Wispbyte/bot.py`, `REQUIREMENTS_FILE=Wispbyte/requirements.txt`)
   ou o `bot.py`/`requirements.txt` da raiz (ACLClouds).
3. Cadastre as variáveis (trocando só o `BOT_SERVER_NAME` de cada nó):

```env
BOT_SERVER_MODE=cluster
BOT_SERVER_NAME=wisp          # no outro nó use acl, no terceiro nex (o nome tem que existir em BOT_SERVERS)
BOT_SERVERS=wisp=https://<url-publica-do-wispbyte>,acl=https://<url-publica-do-aclclouds>,nex=http://n6.nexcloud.in:2009
BOT_SERVER_SECRET=<mesmo segredo de 16+ caracteres nos 3 nós>
DISCORD_TOKEN=<o mesmo token do bot>
# Opcionais:
# BOT_CLUSTER_CAN_LEAD=1                    # 0 = este nó só vota, gera TTS e guarda snapshots (não precisa de DISCORD_TOKEN)
# BOT_CLUSTER_HEARTBEAT_SECONDS=2           # 0,5 a 30 (padrão 2)
# BOT_CLUSTER_LEASE_SECONDS=6               # 3 a 120 (padrão 6; sempre >= 3x o batimento)
# BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS=5   # 2 a 300 (padrão 5)
# BOT_CLUSTER_SOLO_FALLBACK=1               # 1 = sozinho por 2,5x o aluguel (~15 s) hospeda o bot; 0 = exige maioria sempre
# BOT_SETTINGS_SYNC_INTERVAL_SECONDS=20     # 5 a 3600 (padrão 20): troca das configurações salvas entre os nós
```

- **`BOT_SERVERS`** precisa ter **todos os nós, inclusive o próprio** (o `BOT_SERVER_NAME` de cada nó é o nome dele
  nessa lista). Cada URL precisa ser alcançável pelos outros dois nós; use `https://` ou `http://` explícito.
- **`DISCORD_TOKEN` em todo nó que pode hospedar o bot:** como qualquer um pode assumir, cada nó líder em potencial
  precisa do `.env` completo do bot (token, `AUTH_SERVER_URL`, `BOT_SYNC_SECRET`, etc.). Em nós com pouca RAM
  (ex.: plano grátis do ACLClouds), use `BOT_CLUSTER_CAN_LEAD=0` — ele continua votando e gerando TTS, mas não
  carrega o `discord.py`. Mantenha pelo menos 2 nós com token (idealmente os 3).
- **Fallback solo:** se nenhum outro nó responder por `2,5 × BOT_CLUSTER_LEASE_SECONDS` (≈ 15 s com o padrão 6 s), o
  nó sozinho assume como líder solo e hospeda o bot em vez de ficar repetindo eleições perdidas (`(1/2 votes)`).
  Quando outro nó voltar a responder, ele confirma o quórum e sai do modo solo sozinho (o que voltou entra como
  seguidor e recebe os snapshots). Um nó isolado por partição de rede por mais que a carência também assume, podendo
  haver dois bots por alguns instantes até a rede voltar; use `BOT_CLUSTER_SOLO_FALLBACK=0` para exigir maioria sempre.
- **O que é replicado:** o líder envia snapshots do SQLite (`Wispbyte/data/ttsbot.db` ou `DATA_DIR/ttsbot.db`) aos
  seguidores a cada `BOT_CLUSTER_SNAPSHOT_INTERVAL_SECONDS` quando o banco muda; quem assumir restaura o snapshot
  antes de conectar o bot. Alterações dos últimos segundos antes de uma queda brusca podem se perder.
- **Configurações compartilhadas:** além do snapshot, os nós trocam o diário de configurações salvas (setup, vozes,
  prefixos, limites, apelidos...) via `GET/POST /settings/changes` e guardam uma réplica no próprio
  `DATA_DIR/ttsbot.db`; quem assume reaplica por cima do snapshot as configurações locais que ele ainda não tinha.
  Os detalhes (quem não tem recebe, mais recente vence) estão em
  [Configurações compartilhadas entre os servidores](../README.md#6-configurações-compartilhadas-entre-os-servidores).
- **Como conferir:** no console cada nó mostra `Legere Bot cluster node '<nome>' listening on ...`; o líder mostra
  `Cluster node '<nome>' was elected the bot host (term N)` (ou `is hosting the bot alone (term N)` quando está
  sozinho pelo fallback solo) e os seguidores recebem snapshots. Com o segredo,
  `GET https://<url-do-no>/peer/status` (cabeçalho `X-Bot-Server-Secret`) mostra `role`, `leader`, `term`,
  `quorum`, `solo` (hospedando sozinho pelo fallback), `bot_running` e `snapshot`. No Discord, `/setserverviaping`
  no líder lista os outros nós.
- **Sem `DISCORD_TOKEN` em nenhum nó com `BOT_CLUSTER_CAN_LEAD=1`** o nó nem inicia (erro explicando o que falta).

---

## Limites do plano grátis do Wispbyte

- **512 MB de RAM**, **1 GB de disco** e **35% de CPU** (o servidor pode ser parado se a média de CPU ficar
  acima de ~15% por muito tempo). Para servidores pequenos/médios com `edge`/`gtts` costuma caber; uso pesado
  de voz/áudio pode esbarrar no limite.
- **Um bot por servidor** (não rode duas instâncias do Legere Bot no mesmo servidor). Para usar o pool de TTS, cada
  worker extra precisa de outro servidor/conta (veja [Rodar como servidor de TTS (worker)](#rodar-como-servidor-de-tts-worker)).
- Faça login em <https://wispbyte.com/client> pelo menos a cada **14 dias** para o servidor grátis não ser parado.
- O `espeak` não funciona (sem `espeak-ng`); use os modos `edge` (padrão) ou `gtts`.
- O site e a área administrativa continuam no GitHub Pages (`docs/`); o Wispbyte roda somente o bot.
- `Wispbyte/data` fica no container. Em reinstalações completas do servidor o conteúdo pode ser perdido; guarde
  uma cópia de `Wispbyte/data/ttsbot.db` se quiser preservar configurações dos servidores.

---

## Diagnóstico de atraso (delay)

Cada mensagem lida em canal de voz gera uma linha de tempos no console:

```text
TTS timings in guild 123456: queue=0ms translate=0ms synth=1450ms (generated) play=210ms total=1660ms
```

- `queue`: tempo entre a mensagem entrar na fila e o bot começar a preparar (traduzir + sintetizar) essa mensagem.
- `translate`: tradução, quando `/set translation` está ligado.
- `synth`: síntese. `(generated)` é rede (Edge/gTTS) + FFmpeg; `(cache)` é áudio repetido com a mesma voz/velocidade/texto, sem rede.
- `play`: criação do processo FFmpeg que decodifica o MP3 para o Discord (depende da CPU).
- `total`: trabalho desta mensagem até o bot começar a enviar o áudio (`translate + synth + play`); o atraso percebido inclui ainda o buffer de voz do Discord (tipicamente ~0,2–0,5 s).

O bot faz **prefetch**: enquanto a mensagem atual toca, as próximas da fila já são traduzidas e
sintetizadas e o áudio fica guardado temporariamente na **RAM** (até 2 mensagens prontas além da
que está tocando). Quando a atual termina, a seguinte começa sem esperar de novo pela síntese.
Cada áudio em memória tem limite de 4 MB; acima disso o bot toca direto do arquivo de cache em
disco. Em rajadas longas (mais de 3 mensagens seguidas) as restantes continuam na fila e vão
sendo preparadas conforme as vagas do buffer abrem.

Como interpretar:

- **`queue` alto:** a fila está acumulada além do buffer de prefetch (mais mensagens seguidas do que as ~2 já preparadas), então essa mensagem esperou na fila. A síntese de cada mensagem ainda leva o tempo dela; o prefetch só evita a espera entre uma e outra enquanto houver vaga.
- **`synth` alto com `(generated)` e `play` baixo:** o tempo está na rede/TTS (Microsoft Edge ou Google). Compare `edge` e `gtts` e teste textos curtos.
- **`synth` baixo com `(cache)` e `play` alto:** o gargalo é CPU/FFmpeg do Wispbyte (a mensagem repetida não tem rede, mas ainda abre o FFmpeg para tocar).
- **Tudo baixo e ainda há atraso:** sobra o transporte de voz do Discord (UDP/jitter buffer e conexão do servidor). Use `/ping` para ver o tempo de ida e volta HTTP do bot ao Discord; se `/ping` também estiver alto, é a rede/host do Wispbyte.

---

## Problemas comuns

| Sintoma no console | Causa provável | Solução |
| --- | --- | --- |
| `Repositorio incompleto: /home/container/bot.py ...` | O repositório inteiro não foi clonado (ou os arquivos foram parar em subpasta). | Clone o repositório completo na raiz `/home/container`, mantendo `bot.py`, `ttsbot/` e `Wispbyte/`. |
| `Missing Main File` / `No such file` | `PY_FILE` ou `REQUIREMENTS_FILE` com prefixo errado. | Use exatamente `Wispbyte/bot.py` e `Wispbyte/requirements.txt`. |
| `No module named 'discord'` / `'imageio_ffmpeg'` | O requirements do Wispbyte não foi instalado. | Confirme `REQUIREMENTS_FILE=Wispbyte/requirements.txt` e reinicie com o comando padrão do Wispbyte. |
| Bot inicia mas fica mudo / `could not start ffmpeg` | `FFMPEG_PATH` aponta para um caminho inválido ou o `imageio-ffmpeg` não instalou. | Deixe `FFMPEG_PATH` vazio e confira no console a linha `[wispbyte] FFmpeg: ...`. Não instale o pacote pip chamado `ffmpeg` (ele não traz o binário). |
| Entra na call, o FFmpeg termina com código 0, mas ninguém ouve | `davey 0.2.x` é incompatível com o `discord.py 2.7.1` (transição de chaves DAVE). | Já fixado em `Wispbyte/requirements.txt` (`davey>=0.1.7,<0.2`). Faça Pull e reinicie; o pip troca para `davey 0.1.7`. |
| `Could not start playback ... OpusNotLoaded` / `Could not load libopus` | O container não tem `libopus` e o bot não conseguiu carregar a cópia embutida. | Em Linux x86_64 normalmente basta atualizar o repositório (a `libopus` musl vai embutida em `ttsbot/libs/linux-x86_64-musl/libopus.so.0`); se o erro persistir, instale o pacote `opus`/`libopus0` ou aponte `OPUS_PATH` para a biblioteca. |
| `No space left on device` | Disco de 1 GB cheio (dependências + FFmpeg + cache). | Reduza `CACHE_MAX_MB` (ex.: `32`), limpe `Wispbyte/data/cache` e reinstale. |
| `PrivilegedIntentsRequired` | Message Content Intent desativada no Developer Portal. | Ative a intent em **Bot → Privileged Gateway Intents** e reinicie. |
| `espeak` indisponível | Esperado no Wispbyte. | Use `edge` ou `gtts` nas configurações de voz. |
| Worker para com `BOT_SERVER_SECRET is missing or shorter than 16 characters` | `BOT_SERVER_MODE=worker` sem segredo válido. | Cadastre `BOT_SERVER_SECRET` com 16+ caracteres (o mesmo do bot principal) e reinicie. |
| `/setserverviaping` mostra `Unauthorized` em um servidor | O `BOT_SERVER_SECRET` do bot principal é diferente do worker. | Use exatamente o mesmo valor nos dois e reinicie ambos. |
| Cluster para com `BOT_SERVER_NAME '...' is not in BOT_SERVERS` | O nome deste nó não está na lista `BOT_SERVERS` (ou está com outro nome). | Use em `BOT_SERVER_NAME` exatamente um dos nomes de `BOT_SERVERS`; a lista precisa incluir todos os nós, inclusive este. |
| Cluster para com `DISCORD_TOKEN is required on every cluster node...` | O nó pode hospedar o bot (`BOT_CLUSTER_CAN_LEAD=1`, padrão) mas está sem `DISCORD_TOKEN`. | Cadastre o `DISCORD_TOKEN` (o mesmo bot nos 3 nós) ou use `BOT_CLUSTER_CAN_LEAD=0` em nós que só votam/geram TTS. |
| Bot não volta sozinho depois que um nó cai no modo cluster | Menos de 3 nós (com 2, os dois precisam estar no ar) ou os nós não se enxergam (URL errada/porta fechada). | Use 3 nós e teste `GET https://<url-do-no>/peer/status` com o cabeçalho `X-Bot-Server-Secret`; todos precisam se alcançar. |
| Cluster: `Settings sync request to ... failed` | Outro nó de `BOT_SERVERS` está fora do ar ou inacessível (o aviso repete no máximo a cada 60 s). | O bot continua funcionando e tenta de novo; confira o painel/URL do nó citado. |
| Cluster: `ConnectionResetError` / `Error handling request ... /peer/snapshot` | Outro nó desistiu de enviar o snapshot no meio (timeout, reinício ou queda de rede). | Faça Pull e reinicie: o envio abortado não gera mais traceback (fica só em DEBUG). Se repetir muito, verifique a rede do nó que envia. |
| Cluster: bot trocando de nó toda hora (`stopped being the bot host`, `term` alto) | Nó lento/instável perdeu o quórum (o aluguel de 6 s é curto para hosts grátis atrás de proxy). | Use `BOT_CLUSTER_HEARTBEAT_SECONDS=3` e `BOT_CLUSTER_LEASE_SECONDS=15` nos 3 nós (failover ~15–17 s) e `BOT_CLUSTER_CAN_LEAD=0` no nó mais fraco (ex.: ACLClouds grátis). |
| Servidor parado por CPU | Média de CPU acima do limite do plano grátis. | Reduza o uso simultâneo de voz, use mensagens mais curtas ou migre para plano pago/VPS. |

## Testar localmente

Com o repositório completo e as dependências do Wispbyte instaladas em um ambiente de teste:

```bash
pip install -r Wispbyte/requirements.txt
python Wispbyte/bot.py
```

Localmente, se já existir `ffmpeg` no `PATH`, ele é usado; senão, o ponto de entrada cai para o binário do
`imageio-ffmpeg`. As variáveis de ambiente do sistema continuam tendo prioridade sobre os arquivos `.env` quando não
estão vazias; variáveis vazias são preenchidas pelo `.env`.
