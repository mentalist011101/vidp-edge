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

# Code : seulement le paquet commun et celui du rôle.
COPY common ./common
COPY edge ./edge
RUN python -m compileall -q common edge

# Dossier du buffer : monté comme volume dédié (D4), seul endroit où le service écrit.
# /modeles : modèle faster-whisper, téléchargé au premier bloc avec de la voix puis gardé
# dans son propre volume (hors du buffer). HF_HOME y met aussi le cache de Hugging Face,
# le système de fichiers de l'image étant en lecture seule.
# /data/imports : fichiers importés (S1-1), volume à part du buffer plafonné.
RUN mkdir -p /data/buffer /data/imports /modeles \
    && chown 10001:10001 /data/buffer /data/imports /modeles
ENV EDGE_WHISPER_DOSSIER=/modeles \
    HF_HOME=/modeles/hf

# Utilisateur non-root (D9) ; le système de fichiers peut être monté en lecture seule.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
CMD ["python", "-m", "edge"]
