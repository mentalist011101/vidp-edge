# cloud/

Services du Cloud : API de réception des Edge (FastAPI, mTLS via Nginx en S5), PostgreSQL (métadonnées, idempotence, file de travaux), listes HLS, API de lecture pour le front React (F5), workers qui vident la file (S3).

Décisions : D3, D5, D9, D11 ; contrat : [`docs/INTERFACES.md`](../docs/INTERFACES.md), sections 7 à 9.

| Fichier | Rôle |
|---|---|
| `settings.py` | Configuration par variables d'environnement `CLOUD_*` |
| `app.py` | Application : `/healthz`, `/readyz`, réception, fichiers sous `/media`, documentation `/docs` |
| `lecture.py` | F5 : `GET /api/v1/videos` et `GET /api/v1/videos/{node}/{video}` (JSON pour le front React) |
| `export.py` | Sous-titres en SRT et WebVTT : `GET /api/v1/videos/{node}/{video}/sous-titres.srt` (ou `.vtt`) |
| `reception.py` | F4 : `PUT` idempotents (vidéo, segments, sous-titres, fin, blocs audio Opus, morceaux de l'original), codes du contrat ; met en file le travail d'un élément reçu pour traitement |
| `hls.py` | F6 : listes par variante (EVENT, suite continue, discontinuités, fin), liste maîtresse, bascule 360p/480p (S3-3) |
| `stockage.py` | Couche d'accès aux fichiers : `<media>/<node>/<video>/…` (publié) et volume de travail (`DepotTravail`, jamais servi), écritures atomiques |
| `verifier_droits.py` | Vérification des droits réels des conteneurs lancés (D9, S5-2) : `python -m cloud.verifier_droits` |
| `metriques.py` | Métriques Prometheus (D8, S4-1) : réception, file de travaux, durées des traitements ; `GET /metrics` |
| `travaux.py` | File de travaux dans PostgreSQL : `FOR UPDATE SKIP LOCKED`, durée limite, reprise après échec |
| `worker.py` | Worker (`python -m cloud.worker`) : vide la file, à part de l'API ; `/healthz`, `/readyz` |
| `cloud_only.py` | Traitement `cloud-only` : transcode chaque morceau de l'original en 360p et 480p, prépare les blocs audio de 30 s comme sur l'Edge |
| `retranscription.py` | Traitement `retranscription` : version finale des sous-titres d'un bloc audio (D7 révisé), idempotente |
| `db.py` | Migrations numérotées et réserve de connexions PostgreSQL |
| `migrations/NNNN_*.sql` | Schéma de la base, une migration par fichier, jamais modifiée une fois appliquée |

## Variables d'environnement

| Variable | Défaut | Rôle |
|---|---|---|
| `CLOUD_DATABASE_URL` | aucune | Base PostgreSQL ; absente : pas prêt, réception en 503 |
| `CLOUD_MIGRATE_ON_START` | `true` | Applique les migrations manquantes au démarrage |
| `CLOUD_MEDIA_DIR` | `/data/media` | Volume des segments et des listes HLS |
| `CLOUD_HLS_AVANCE_SUBSTITUTION` | `2` | Bascule 360p/480p (S3-3) : un 480p en retard est remplacé par le 360p dans la liste 480p quand le 360p a au moins ce nombre de segments d'avance ; `0` : jamais. Valeur de départ, non mesurée |
| `CLOUD_MAX_SEGMENT_OCTETS` | `20000000` | Taille maximale d'un segment reçu (422 `trop_gros` au-delà) |
| `CLOUD_CORS_ORIGINS` | vide | Origines autorisées depuis un navigateur, séparées par des virgules (dev : `http://localhost:5173`) |
| `CLOUD_DB_POOL_MAX` | `8` | Connexions PostgreSQL ouvertes au plus |
| `CLOUD_WORKER_TYPES` | vide | Worker : types de travaux traités, séparés par des virgules ; vide : inactif ; type inconnu : arrêt au démarrage |
| `CLOUD_WORKER_NAME` | nom de la machine | Worker : nom dans la file et les journaux |
| `CLOUD_WORKER_DUREE_LIMITE_S` | `300` | Worker : au-delà, un travail pris est remis en file (worker tué ou bloqué) |
| `CLOUD_WORKER_ATTENTE_S` | `2` | Worker : attente quand la file est vide |
| `CLOUD_WORKER_REPRISE_BASE_S` / `_PLAFOND_S` | `30` / `600` | Worker : attente avant de reprendre un travail échoué, doublée à chaque prise |
| `CLOUD_TRAVAIL_DIR` | `/data/travail` | Volume de travail : blocs Opus et morceaux de l'original reçus, écrits par l'API, lus par les workers ; jamais servi |
| `CLOUD_WHISPER_MODELE` | `large-v3-turbo` | Modèle de la retranscription (S0-1 ter ; pire cas : débat #58) |
| `CLOUD_WHISPER_DOSSIER` | `/opt/whisper` | Modèles inclus dans l'image worker (`<dossier>/<modèle>/model.bin`) |
| `CLOUD_WHISPER_THREADS` / `_FAISCEAU` | `0` / `5` | Fils de calcul (0 : choix de CTranslate2) ; taille du faisceau (D7) |

## Métriques (D8, S4-1)

`GET /metrics` sur l'API (port 8000) et sur le port de santé de chaque worker, au format de Prometheus. Une mesure par étape du parcours d'un élément au Cloud :

| Métrique | Type | Étiquettes | Ce qu'elle mesure | Exposée par |
|---|---|---|---|---|
| `vidp_cloud_recus_total` | compteur | `variante`, `issue` | Envois reçus (F4) : `cree`, `deja_recu`, ou le code d'erreur du contrat (`conflit`, `video_inconnue`, `invalide`…) | API |
| `vidp_cloud_octets_recus_total` | compteur | `variante` | Octets acceptés (première réception) | API |
| `vidp_cloud_reception_delai_secondes` | histogramme | `variante` | `produit` (horloge de l'Edge) → réception (horloge du Cloud) ; dépend de la synchronisation des horloges | API |
| `vidp_cloud_travaux` | jauge | `type`, `etat` | Travaux dans la file, lus dans PostgreSQL à chaque collecte (visibles même sans worker) | API |
| `vidp_cloud_travail_attente_secondes` | histogramme | `type` | Disponible dans la file → pris par un worker | worker |
| `vidp_cloud_travail_duree_secondes` | histogramme | `type`, `issue` | Pris → fini (`fait`, `echec`, `ignore`) | worker |

`variante` vaut `360p`, `480p`, `original`, `opus`, `st`, `video` ou `fin`. La réception et la mise en file se font dans la même transaction : aucune durée entre les deux. La collecte par Prometheus (mode agent, Grafana) relève de S4-2 et S4-5.

## Base de données

Schéma dans `migrations/` (SQL écrit à la main, psycopg, sans ORM : décision du 2026-12-15). Pour changer le schéma, ajouter `migrations/NNNN_description.sql` (numéro suivant) ; `python -m cloud` et `python -m cloud.worker` l'appliquent au démarrage, dans une transaction, sous un verrou PostgreSQL.

## File de travaux et workers

Table `travaux` (migration 0002). Un travail est identifié par `(type, cle)` : l'enfiler deux fois n'en crée qu'un. Un worker le prend avec `FOR UPDATE SKIP LOCKED` (les autres workers sautent la ligne verrouillée), avec une échéance. Il rend `fait` ou un échec ; un échec est réessayé après une attente qui double, puis passe en `echec` après `max_tentatives` prises. Un travail dont l'échéance passe (worker tué ou bloqué) est remis en file par le prochain worker qui regarde la file. Le nombre de prises sert de jeton : le résultat d'un worker qui a perdu son travail est ignoré.

La file garantit « au moins une fois » : un traitement doit être idempotent (écrire par la clé).

Types de travaux :

| Type | Traitement | Clé |
|---|---|---|
| `retranscription` | Retranscrit un bloc audio du volume de travail avec large-v3-turbo (faisceau 5, langue fr/en, VAD) et inscrit la version `finale` des sous-titres ; ne refait rien si elle existe déjà | `edge-a/<video>/<bloc>/opus` |

| `cloud-only` | Transcode le morceau *n* de l'original en segments 360p et 480p numérotés *n* (réglages du découpeur de l'Edge) et les publie ; puis extrait en WAV et met en file pour la `retranscription` chaque bloc audio de 30 s déterminé (voir plus bas) | `edge-a/<video>/<n>/original` ; `edge-a/<video>/-/-` pour celui mis en file par `PUT …/fin` (derniers blocs seulement) |

Éléments reçus pour traitement (contrat F4 du 2026-12-22) : un bloc Opus (`PUT /api/v1/audio/{node}/{video}/{bloc}`) ou un morceau de l'original d'une vidéo en traitement `cloud` (`PUT /api/v1/segments/…/original/{n}`) est écrit dans le volume de travail (`<travail>/<node>/<video>/opus/blk_000003.opus`, `…/original/orig_000017.ts`), inscrit dans la table `recus` (migration 0003), et son travail est mis en file dans la même transaction. Il n'entre jamais dans `segments` ni dans les listes HLS. Un morceau de l'original pour une vidéo en traitement `edge` reçoit 422 `traitement_edge`.

**Blocs audio en mode Cloud-only** (décision de Luciano du 2026-12-22) : découpés comme sur l'Edge (INTERFACES.md, section 3), de 30 s (`bloc_audio_s`), alignés sur le début de chaque reprise, plus courts en fin de reprise, numérotés à la suite. Un bloc n'est préparé que si tous les morceaux depuis le numéro 0 jusqu'à sa fin sont arrivés : un morceau en retard retarde les blocs suivants, sans rien perdre. Le dernier bloc, plus court, l'est à la réception de `PUT …/fin`. Fichiers : `<travail>/<node>/<video>/blocs/blk_000003.wav`.

Deux images, depuis le même `Dockerfile` : l'API (par défaut) et le worker (`--target worker`), avec ffmpeg et le modèle inclus (D6, D12).

```bash
docker compose -f docker-compose.dev.yml up --build --scale cloud-worker=2
```

## Droits des conteneurs (D9, S5-2)

Chaque conteneur du Cloud tourne sans root, avec la racine en lecture seule, sans aucune capacité Linux, sans élévation de privilèges possible et avec un nombre de processus limité. Il n'écrit que dans ses volumes et dans `/tmp`, qui est un tmpfs (en mémoire). Dans le Compose de dev, ces réglages viennent de l'ancre `x-hardening` et des `pids_limit` des services du Cloud. Les images fixent l'utilisateur 10001 et créent leurs volumes à son nom.

| Service | Utilisateur | En écriture | Pourquoi |
|---|---|---|---|
| `postgres` | `postgres` (uid 70 de l'image) | `/var/lib/postgresql/data` (volume), `/var/run/postgresql` et `/tmp` (tmpfs) | Données ; socket Unix et fichier de verrou |
| `cloud` (API) | 10001 | `/data/media`, `/data/travail` (volumes), `/tmp` (tmpfs) | Segments et listes HLS ; éléments reçus pour traitement |
| `cloud-worker` | 10001 | `/data/media`, `/data/travail` (volumes), `/tmp` (tmpfs) | Segments du mode Cloud-only ; blocs audio extraits ; segment en cours de transcodage |

**Vérification sur les conteneurs lancés** : `python -m cloud.verifier_droits` lit la configuration de chaque conteneur (`docker inspect`). Il la confirme ensuite depuis l'intérieur (`docker exec`) : uid du conteneur et du processus 1, capacités effectives et limite (`/proc/1/status`), essai d'écriture à la racine (qui doit échouer) et contrôle que chaque volume en écriture l'est vraiment pour l'utilisateur. Il rend 1 si un contrôle échoue.

```bash
docker compose -f docker-compose.dev.yml up -d --build postgres cloud cloud-worker
```

```bash
uv run python -m cloud.verifier_droits    # projet Compose « vidp-edge » par défaut ; -p pour un autre
```

La CI « Droits des conteneurs du Cloud » (`.github/workflows/droits-cloud.yml`) fait la même chose sur chaque PR qui touche les images ou le Compose. Elle charge aussi le modèle dans le worker durci et écrit le tableau dans le résumé de l'exécution. Un contrôle statique (`tests/cloud/test_cloud_verifier_droits.py`) échoue si un service du Cloud perd son durcissement dans `docker-compose.dev.yml`.

Résultat de la CI du 2026-12-22 sur la PR #139 ([exécution 51078955800](https://github.com/mentalist011101/vidp-edge/actions/runs/51078955800)), images construites depuis le dépôt et modèle chargé dans le worker durci :

| Service | uid (utilisateur) | Racine en lecture seule | Capacités | no-new-privileges | Processus max | En écriture | Résultat |
|---|---|---|---|---|---|---|---|
| `postgres` | 70 (postgres) | oui | aucune | oui | 256 | `/var/lib/postgresql/data`, `/tmp (tmpfs)`, `/var/run/postgresql (tmpfs)` | conforme |
| `cloud` | 10001 (10001) | oui | aucune | oui | 256 | `/data/media`, `/data/travail`, `/tmp (tmpfs)` | conforme |
| `cloud-worker` | 10001 (10001) | oui | aucune | oui | 256 | `/data/media`, `/data/travail`, `/tmp (tmpfs)` | conforme |

## Tests

Les tests qui ont besoin de PostgreSQL sont dans `tests/cloud/` et lisent `CLOUD_TEST_DATABASE_URL` (sautés si elle manque) :

```bash
docker run -d --name vidp-pg-test -p 5432:5432 -e POSTGRES_USER=vidp -e POSTGRES_DB=vidp -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17.12-alpine
```

```bash
CLOUD_TEST_DATABASE_URL=postgresql://vidp@localhost:5432/vidp uv run pytest tests/cloud
```
