# VidP-Edge

Pipeline vidéo adaptatif entre l'Edge et le Cloud — projet du cours Cloud Computing (ENSPY, 2026/2027, Djob Mvondo), projet 1 de l'énoncé `Projet_Cloud_Edge_dark_v4.pdf`.

Des vidéos arrivent en flux continu sur deux nœuds Edge aux ressources limitées. Chaque Edge les analyse sur place (langue, sous-titres, versions 360p et 480p), garde l'original, et n'envoie au Cloud que l'utile. Le Cloud agrège, stocke et expose le tout sur une page web publique. Le système doit rester utile quand le lien WAN ralentit ou coupe.

```
 Edge A ─┐                                   ┌─► page web publique
 Edge B ─┼── WAN (bridé par tc, mTLS) ──► Cloud
         │                                   └─► stockage + workers
 Observation (Prometheus, Grafana, eBPF) ◄── chemin non bridé
```

## État du projet

| Phase | État |
|---|---|
| Conception (11 débats d'architecture) | Terminée — voir [`docs/JOURNAL.md`](docs/JOURNAL.md) |
| Levée des risques (sprint 0) | En cours |
| Implémentation, mesures, rapport | Mesures à venir ; squelette du rapport dans [`docs/rapport/RAPPORT.md`](docs/rapport/RAPPORT.md) — voir [`docs/SPRINTS.md`](docs/SPRINTS.md) |

## Énoncé

- Dépôt du cours : https://github.com/djobiii2078/cloud_course_resources
- Énoncé du projet (PDF officiel) : https://github.com/djobiii2078/cloud_course_resources/blob/main/projet/Projet_Cloud_Edge_dark_v4.pdf
- Copie, résumé des exigences et notes de l'explication orale : [`docs/enonce/`](docs/enonce/README.md)

## Documentation

| Document | Contenu |
|---|---|
| [`docs/enonce/`](docs/enonce/README.md) | Énoncé, barème, livrables, notes de l'explication orale du professeur |
| [`docs/JOURNAL.md`](docs/JOURNAL.md) | Journal de suivi : toutes les décisions, les options écartées et leurs raisons, le glossaire des notions |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Vue d'ensemble de l'architecture retenue |
| [`docs/PROTOCOLE.md`](docs/PROTOCOLE.md) | Protocole expérimental : comment on mesure et on prouve |
| [`docs/SPRINTS.md`](docs/SPRINTS.md) | Plan de travail par sprint, avec les responsables |
| [`docs/rapport/RAPPORT.md`](docs/rapport/RAPPORT.md) | Rapport technique (squelette ; résultats après les mesures) |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Méthode de travail : branches, PR, relecture, commits |
| [`CLAUDE.md`](CLAUDE.md) | Instructions pour l'assistant de code (contexte, règles, conventions) |

## Arborescence

```
common/            Code partagé : identifiants d'événement, horodatages UTC, journaux JSON, santé
edge/              Services du nœud Edge (ingestion, transcodage, transcription, buffer, envoi, politique)
cloud/             Services du Cloud (API de réception, workers, page web)
deploy/ansible/    Configuration et déploiement des machines
deploy/terraform/  Création de l'infrastructure
observability/     Prometheus, Grafana, eBPF, Fluent Bit, Loki
experiments/       Scripts d'essai, injection de pannes, analyse, données brutes
spikes/            Tests rapides du sprint 0 (levée des risques)
tests/             Tests automatisés
docs/              Documentation et journal de décisions
```

## Développement

Un seul `pyproject.toml` à la racine, avec un groupe de dépendances optionnel par rôle (`edge`, `cloud`) et un groupe `dev` (ruff, pytest). Les versions exactes sont verrouillées par [uv](https://docs.astral.sh/uv/) dans `uv.lock`, versionné.

```bash
pip install "uv==0.13.9"          # une fois
uv sync --all-extras              # crée .venv avec Python 3.12 et les versions du verrou
uv run ruff check .               # style
uv run pytest                     # tests
uv lock                           # après un changement de dépendances dans pyproject.toml
```

Chaque service se configure **uniquement par variables d'environnement** (préfixes `EDGE_` et `CLOUD_`, voir `edge/settings.py` et `cloud/settings.py`), expose `/healthz` (le processus est vivant) et `/readyz` (il est prêt : buffer accessible pour l'Edge, base joignable pour le Cloud), et écrit ses journaux en JSON sur la sortie standard.

Conteneurs de développement (Codespace ou poste) : un Edge, le Cloud et PostgreSQL.

```bash
docker compose -f docker-compose.dev.yml up --build
curl localhost:8000/readyz        # Edge
curl localhost:8001/readyz        # Cloud
docker compose -f docker-compose.dev.yml down -v
```

**Compose sert au développement seulement.** L'orchestrateur de déploiement est en cours de débat (D6 : Compose, k3s ou KubeEdge, choisi par banc d'essai) ; les services n'en dépendent pas. Un `Dockerfile` par rôle (`edge/Dockerfile`, `cloud/Dockerfile`) n'installe que le groupe de ce rôle et tourne avec un utilisateur non-root.

## Redéploiement

Le README de redéploiement (depuis une machine vierge, sur des adresses IP fournies) sera écrit au sprint 5. Il doit permettre un redéploiement complet en quelques minutes.

## Équipe

| Membre | GitHub |
|---|---|
| FOKOUO SAADIE Luciano | [mentalist011101](https://github.com/mentalist011101) |
| Binôme | [esmirida](https://github.com/esmirida) |
