# Image du processus de retranscription de la mesure S3-0 (README.md). Construire depuis ce
# dossier, avec les blocs audio dans ./blocs :
#   docker build -t vidp-s3-0-retranscription:mesure spikes/s3-0-memoire-cloud/retranscription
FROM python:3.12.16-slim-bookworm

# Versions de S0-1 ter (spikes/s0-1b-whisper-corrections, results/cloud/C1/large-v3-turbo_beam5.json).
RUN pip install --no-cache-dir faster-whisper==1.2.1 ctranslate2==4.9.1 huggingface_hub

# Modèle inclus dans l'image (D6), révision de S0-1 ter.
ARG DEPOT=dropbox-dash/faster-whisper-large-v3-turbo
ARG REVISION=0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf
RUN python -c "import sys; from huggingface_hub import snapshot_download as d; \
d(sys.argv[1], revision=sys.argv[2], local_dir=sys.argv[3])" \
        "$DEPOT" "$REVISION" /opt/whisper/large-v3-turbo \
    && rm -rf /opt/whisper/large-v3-turbo/.cache \
    && test -s /opt/whisper/large-v3-turbo/model.bin

COPY retranscrire.py /app/retranscrire.py
COPY blocs /blocs

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001
ENV PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1
CMD ["python", "/app/retranscrire.py"]
