# Image du rôle « cloud » : n'installe que les dépendances communes et le groupe « cloud ».
# Construire depuis la racine du dépôt :
#   docker build -f cloud/Dockerfile -t vidp-cloud .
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

# Dépendances d'abord (couche mise en cache tant que le verrou ne change pas).
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --extra cloud

# Code : seulement le paquet commun et celui du rôle.
COPY common ./common
COPY cloud ./cloud
RUN python -m compileall -q common cloud

# Volume des segments et des listes HLS (F6) : créé ici pour appartenir à l'utilisateur 10001.
RUN mkdir -p /data/media && chown 10001:10001 /data/media



# Utilisateur non-root (D9) ; le système de fichiers peut être monté en lecture seule.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
CMD ["python", "-m", "cloud"]
