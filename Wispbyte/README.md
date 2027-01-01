# Legere Bot no Wispbyte

Esta pasta guarda a versão de implantação do Legere Bot para o **Wispbyte** (plano grátis, imagem Python),
sem mexer no código normal do repositório. O `Wispbyte/bot.py` reaproveita o `bot.py` e o pacote `ttsbot/`
da raiz e cuida só do que o Wispbyte precisa:

- carrega `Wispbyte/.env` (se existir) e depois o `.env` da raiz, sem sobrescrever variáveis definidas no painel;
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

Escolha **uma** das formas (se usar as duas, o painel tem prioridade):

- **Painel (recomendado):** em **Startup → Server Configuration / Environment Variables**, cadastre
  `DISCORD_TOKEN` com o token do bot.
- **Arquivo:** em **Files**, copie `Wispbyte/.env.example` para `Wispbyte/.env` e edite o token. Esse arquivo
  não é versionado (está no `.gitignore`); nunca faça commit dele.

Variáveis mais importantes:

| Variável | Valor recomendado no Wispbyte | Observação |
| --- | --- | --- |
| `DISCORD_TOKEN` | token do Developer Portal | Obrigatório. Se o token já foi exposto em chat/log, faça **Reset Token** antes. |
| `FFMPEG_PATH` | vazio | Vazio (ou `ffmpeg`) faz o `Wispbyte/bot.py` achar o binário do `imageio-ffmpeg`. Só preencha para usar outro binário. |
| `ESPEAK_PATH` | vazio | O `espeak-ng` não existe na imagem do Wispbyte; o modo `espeak` fica indisponível. |
| `DATA_DIR` | `Wispbyte/data` | SQLite, cache e temporários. Se ficar vazio, o ponto de entrada usa `Wispbyte/data`. |
| `CACHE_MAX_MB` | `64` | O padrão é 256 MB; no plano grátis (1 GB de disco) 64 MB é mais seguro. |
| `BOT_NAME` | `Legere Bot` | Opcional. |
| `LOG_LEVEL` | `INFO` | Opcional (`DEBUG` para investigar problemas). |
| `AUTH_SERVER_URL` | `https://legere-auth.wispbyte.app` | Opcional. URL pública do `auth-server/` (sem barra no final). Ativa a busca das preferências aplicadas pelo botão **Aplicar pelo site**. |
| `BOT_SYNC_SECRET` | segredo de 16 a 512 caracteres | Opcional, porém **obrigatório** para o site enviar preferências ao bot. Use exatamente o mesmo valor cadastrado no `.env` do `auth-server/` (ex.: `openssl rand -hex 32`). Vazio ou com menos de 16 caracteres desliga a sincronização. |
| `AUTH_SYNC_INTERVAL_SECONDS` | `20` | Opcional. De quantos em quantos segundos o bot consulta o servidor de login (5 a 3600; padrão 20). |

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

## Limites do plano grátis do Wispbyte

- **512 MB de RAM**, **1 GB de disco** e **35% de CPU** (o servidor pode ser parado se a média de CPU ficar
  acima de ~15% por muito tempo). Para servidores pequenos/médios com `edge`/`gtts` costuma caber; uso pesado
  de voz/áudio pode esbarrar no limite.
- **Um bot por servidor** (não rode duas instâncias do Legere Bot no mesmo servidor).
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
| `No space left on device` | Disco de 1 GB cheio (dependências + FFmpeg + cache). | Reduza `CACHE_MAX_MB` (ex.: `32`), limpe `Wispbyte/data/cache` e reinstale. |
| `PrivilegedIntentsRequired` | Message Content Intent desativada no Developer Portal. | Ative a intent em **Bot → Privileged Gateway Intents** e reinicie. |
| `espeak` indisponível | Esperado no Wispbyte. | Use `edge` ou `gtts` nas configurações de voz. |
| Servidor parado por CPU | Média de CPU acima do limite do plano grátis. | Reduza o uso simultâneo de voz, use mensagens mais curtas ou migre para plano pago/VPS. |

## Testar localmente

Com o repositório completo e as dependências do Wispbyte instaladas em um ambiente de teste:

```bash
pip install -r Wispbyte/requirements.txt
python Wispbyte/bot.py
```

Localmente, se já existir `ffmpeg` no `PATH`, ele é usado; senão, o ponto de entrada cai para o binário do
`imageio-ffmpeg`. As variáveis de ambiente do sistema continuam tendo prioridade sobre os arquivos `.env`.
