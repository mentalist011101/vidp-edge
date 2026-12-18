# Image du rôle « edge » : n'installe que les dépendances communes et le groupe « edge ».
# Construire depuis la racine du dépôt :
#   docker build -f edge/Dockerfile -t vidp-edge .
FROM python:3.12.16-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1

WORKDIR /app

# ffmpeg et ffprobe pour le découpeur (S1-2) : version de Debian bookworm.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Dépendances d'abord (couche mise en cache tant que le verrou ne change pas).
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --extra edge

# Modèle faster-whisper inclus dans l'image (D6 ; D12 : pas d'Internet à la démo), téléchargé
# à la construction, à la révision mesurée par S0-1 (spikes/s0-1b-whisper-corrections).
# Couche placée avant le code : elle reste en cache tant que le modèle ne change pas.
ARG WHISPER_MODELE=small
ARG WHISPER_DEPOT=Systran/faster-whisper-small
ARG WHISPER_REVISION=536b0662742c02347bc0e980a01041f333bce120
RUN python -c "import sys; from huggingface_hub import snapshot_download as d; \
d(sys.argv[1], revision=sys.argv[2], local_dir=sys.argv[3])" \
        "$WHISPER_DEPOT" "$WHISPER_REVISION" "/opt/whisper/$WHISPER_MODELE" \
    && rm -rf "/opt/whisper/$WHISPER_MODELE/.cache" \
    && test -s "/opt/whisper/$WHISPER_MODELE/model.bin"

# Code : seulement le paquet commun et celui du rôle.
COPY common ./common
COPY edge ./edge
RUN python -m compileall -q common edge

# Dossier du buffer : monté comme volume dédié (D4), seul endroit où le service écrit.
# /data/imports : fichiers importés (S1-1), volume à part du buffer plafonné.
RUN mkdir -p /data/buffer /data/imports && chown 10001:10001 /data/buffer /data/imports
# Modèle lu dans l'image ; aucun accès à Hugging Face à l'exécution.
ENV EDGE_WHISPER_DOSSIER=/opt/whisper \
    HF_HUB_OFFLINE=1

# Utilisateur non-root (D9) ; le système de fichiers peut être monté en lecture seule.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
CMD ["python", "-m", "edge"]
