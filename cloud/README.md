# cloud/

Services du Cloud : API de réception des Edge (FastAPI, mTLS via Nginx en S5), PostgreSQL (métadonnées, idempotence, file de travaux en S3), listes HLS, API de lecture pour le front React (F5), workers (S3).

Décisions : D3, D5, D9, D11 ; contrat : [`docs/INTERFACES.md`](../docs/INTERFACES.md), sections 7 à 9.

| Fichier | Rôle |
|---|---|
| `settings.py` | Configuration par variables d'environnement `CLOUD_*` |
| `app.py` | Application : `/healthz`, `/readyz`, réception, fichiers sous `/media`, documentation `/docs` |
| `lecture.py` | F5 : `GET /api/v1/videos` et `GET /api/v1/videos/{node}/{video}` (JSON pour le front React) |
| `export.py` | Sous-titres en SRT et WebVTT : `GET /api/v1/videos/{node}/{video}/sous-titres.srt` (ou `.vtt`) |
| `reception.py` | F4 : `PUT` idempotents (vidéo, segments, sous-titres, fin), codes du contrat |
| `hls.py` | F6 : listes par variante (EVENT, suite continue, discontinuités, fin) et liste maîtresse |
| `stockage.py` | Couche d'accès aux fichiers (`<media>/<node>/<video>/…`), écritures atomiques |
| `db.py` | Migrations numérotées et réserve de connexions PostgreSQL |
| `migrations/NNNN_*.sql` | Schéma de la base, une migration par fichier, jamais modifiée une fois appliquée |

## Variables d'environnement

| Variable | Défaut | Rôle |
|---|---|---|
| `CLOUD_DATABASE_URL` | aucune | Base PostgreSQL ; absente : pas prêt, réception en 503 |
| `CLOUD_MIGRATE_ON_START` | `true` | Applique les migrations manquantes au démarrage |
| `CLOUD_MEDIA_DIR` | `/data/media` | Volume des segments et des listes HLS |
| `CLOUD_MAX_SEGMENT_OCTETS` | `20000000` | Taille maximale d'un segment reçu (422 `trop_gros` au-delà) |
| `CLOUD_CORS_ORIGINS` | vide | Origines autorisées depuis un navigateur, séparées par des virgules (dev : `http://localhost:5173`) |
| `CLOUD_DB_POOL_MAX` | `8` | Connexions PostgreSQL ouvertes au plus |

## Base de données

Schéma dans `migrations/` (SQL écrit à la main, psycopg, sans ORM : décision du 2026-12-15). Pour changer le schéma, ajouter `migrations/0002_description.sql` ; `python -m cloud` l'applique au démarrage, dans une transaction, sous un verrou PostgreSQL.

## Tests

Les tests qui ont besoin de PostgreSQL sont dans `tests/cloud/` et lisent `CLOUD_TEST_DATABASE_URL` (sautés si elle manque) :

```bash
docker run -d --name vidp-pg-test -p 5432:5432 -e POSTGRES_USER=vidp -e POSTGRES_DB=vidp -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17.12-alpine
```

```bash
CLOUD_TEST_DATABASE_URL=postgresql://vidp@localhost:5432/vidp uv run pytest tests/cloud
```
