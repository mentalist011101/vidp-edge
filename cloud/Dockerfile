# Images du rôle « cloud » : n'installent que les dépendances communes et le groupe « cloud ».
# Construire depuis la racine du dépôt :
#   docker build -f cloud/Dockerfile -t vidp-cloud .                          # API (par défaut)
#   docker build -f cloud/Dockerfile --target worker -t vidp-cloud-worker .   # worker (D11)
# L'API n'a ni ffmpeg ni modèle ; le worker a les deux (retranscription, S3-1).
FROM python:3.12.16-slim-bookworm AS deps

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dépendances d'abord (couche mise en cache tant que le verrou ne change pas).
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --extra cloud

# Utilisateur non-root (D9) ; le système de fichiers peut être monté en lecture seule : le code
# est compilé à la construction (compileall) et rien n'est écrit hors des volumes et de /tmp.
# Droits vérifiés sur les conteneurs lancés : python -m cloud.verifier_droits (cloud/README.md).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app


# --- Worker : vide la file de travaux (python -m cloud.worker) ---------------------------
FROM deps AS worker

# ffmpeg : décodage des blocs audio (Opus, WAV) ; version de Debian bookworm.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Modèle de la retranscription inclus dans l'image (D6 ; D12 : pas d'Internet à la démo), à la
# révision mesurée par S0-1 ter (spikes/s0-1b-whisper-corrections/run_cloud.sh). Couche placée
# avant le code : elle reste en cache tant que le modèle ne change pas.
ARG WHISPER_MODELE=large-v3-turbo
ARG WHISPER_DEPOT=dropbox-dash/faster-whisper-large-v3-turbo
ARG WHISPER_REVISION=0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf
RUN python -c "import sys; from huggingface_hub import snapshot_download as d; \
d(sys.argv[1], revision=sys.argv[2], local_dir=sys.argv[3])" \
        "$WHISPER_DEPOT" "$WHISPER_REVISION" "/opt/whisper/$WHISPER_MODELE" \
    && rm -rf "/opt/whisper/$WHISPER_MODELE/.cache" \
    && test -s "/opt/whisper/$WHISPER_MODELE/model.bin"

COPY common ./common
COPY cloud ./cloud
RUN python -m compileall -q common cloud

# Volumes créés ici pour appartenir à l'utilisateur 10001, quel que soit le conteneur qui les
# monte le premier : éléments reçus (lus) et segments publiés par le mode Cloud-only (écrits).
RUN mkdir -p /data/media /data/travail && chown 10001:10001 /data/media /data/travail
# Modèle lu dans l'image ; aucun accès à Hugging Face à l'exécution.
ENV CLOUD_WHISPER_MODELE=$WHISPER_MODELE \
    CLOUD_WHISPER_DOSSIER=/opt/whisper \
    HF_HUB_OFFLINE=1
USER 10001

EXPOSE 8000
CMD ["python", "-m", "cloud.worker"]


# --- API (dernière étape : image construite par défaut) ----------------------------------
FROM deps AS api

# Code : seulement le paquet commun et celui du rôle.
COPY common ./common
COPY cloud ./cloud
RUN python -m compileall -q common cloud

# Volumes créés ici pour appartenir à l'utilisateur 10001 : segments et listes HLS (F6) ;
# éléments reçus pour traitement (blocs Opus, morceaux de l'original), lus par le worker.
RUN mkdir -p /data/media /data/travail && chown 10001:10001 /data/media /data/travail
USER 10001

EXPOSE 8000
CMD ["python", "-m", "cloud"]
