# Bibliotecas embutidas

## `linux-x86_64-musl/libopus.so.0`

Copia da `libopus` para **Linux x86_64 com musl** (Alpine e imagens semelhantes),
usada pelo `ttsbot/opus_support.py` quando o sistema/container nao tem `libopus`
instalada e o `discord.py` nao consegue carrega-la sozinho (o erro aparece como
`OpusNotLoaded`, com mensagem vazia, ao tocar audio no Discord).

- **Origem:** pacote `opus-1.6.1-r0` (`main/x86_64`) do Alpine Linux `latest-stable`
  (`https://dl-cdn.alpinelinux.org/alpine/latest-stable/main/x86_64/opus-1.6.1-r0.apk`),
  arquivo `usr/lib/libopus.so.0.11.1`.
- **Tamanho:** 472768 bytes.
- **SHA-256:** `349b248acbed868db36644816fe2704112bccfbcc57c5946920c596783c5ced8`.
- **Dependencias dinamicas:** apenas `libc.musl-x86_64.so.1` (musl).
- **Licenca:** BSD-3-Clause (Xiph.Org, Skype Limited, Octasic e outros); veja
  [`LICENSE-libopus.txt`](LICENSE-libopus.txt).

Em Linux com **glibc** (Debian/Ubuntu) instale o pacote do sistema
(`sudo apt install libopus0`). Em qualquer sistema e possivel apontar outra
biblioteca com a variavel `OPUS_PATH`. O carregamento e feito apenas no processo
que hospeda o bot no Discord (nos seguidores do cluster e workers de TTS nao usam
voz).
