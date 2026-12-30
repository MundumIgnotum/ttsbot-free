FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# ffmpeg: obrigatorio para tocar/limitar o audio e para o filtro atempo do gTTS.
# espeak-ng: opcional, habilita o modo de voz local "espeak".
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg espeak-ng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY bot.py ./
COPY ttsbot ./ttsbot

# Pasta de dados (SQLite + cache de audio). Monte um volume aqui para persistir.
RUN mkdir -p /app/data
VOLUME ["/app/data"]

CMD ["python", "bot.py"]
