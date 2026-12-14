FROM python:3.12-slim

# FFmpeg handles media; Deno runs YouTube's player scripts for yt-dlp;
# libchromaprint-tools provides fpcalc for AcoustID.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends ffmpeg libchromaprint-tools \
    && rm -rf /var/lib/apt/lists/*
COPY --from=denoland/deno:bin-2.9.8 /deno /usr/local/bin/deno

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The Whisper model is part of the image, so nothing is downloaded at run time.
ARG WHISPER_MODEL=base
ENV HF_HOME=/opt/models HF_HUB_DISABLE_XET=1
RUN python -c "from faster_whisper import download_model; download_model('${WHISPER_MODEL}')" \
    && chmod -R a+rX /opt/models

COPY alembic.ini main.py ./
COPY bot ./bot

RUN useradd --create-home --uid 10001 bot
USER bot

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
CMD ["sh", "-c", "alembic upgrade head && exec python main.py"]
