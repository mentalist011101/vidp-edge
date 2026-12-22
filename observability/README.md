# observability/

Prometheus (mode agent sur les Edge), node_exporter, cAdvisor, exporteur eBPF (octets par destination, retransmissions TCP), Fluent Bit → Loki, tableaux de bord Grafana, estimation d'énergie (SCI, Cloud Carbon Footprint, Boavizta).

Décision : D8. Sprint 4.

## Métriques (S4-2, partie a)

```bash
docker compose -f docker-compose.dev.yml --profile observation up --build
```

Puis Prometheus sur http://localhost:9090 ; par exemple `vidp_edge_blocs_transcrits_total` ou `up`.

| Service | Rôle | Configuration |
|---|---|---|
| `prometheus-agent-a`, `prometheus-agent-b` | Prometheus en **mode agent**, un par Edge : collecte sur place, journal sur disque, envoi différé (remote write) vers `prometheus` | `prometheus/agent-edge-a.yml`, `prometheus/agent-edge-b.yml` |
| `prometheus` | Prometheus de la machine d'observation : reçoit les agents (`--web.enable-remote-write-receiver`) et interroge le Cloud (API et worker) | `prometheus/observation.yml` |
| `node-exporter` | CPU, mémoire, disque, réseau de la machine | — |
| `cadvisor` | CPU et mémoire (working set) par conteneur | — |

Points à connaître :

- **Coupure du WAN :** l'agent garde les échantillons non envoyés dans son journal et les envoie au retour du lien. La rétention est de 24 h (`--storage.agent.retention.max-time`, 4 h par défaut) ; une coupure plus longue perdrait des métriques.
- **Libellé `node` :** chaque agent ajoute `node=edge-a` ou `node=edge-b` à tout ce qu'il envoie ; le Cloud et l'observation portent `node=cloud` et `node=observation`.
- **Débit d'envoi limité (D8) :** un seul envoi à la fois (`max_shards: 1`), par lots de 500 échantillons au plus. Ce sont des valeurs de départ ; le coût en octets sur le WAN sera mesuré avec l'exporteur eBPF (partie b).
- **Développement, une seule machine :** node_exporter et cAdvisor ne sont collectés que par l'agent de edge-a, pour ne pas compter deux fois la même machine. Sur les VM, chaque Edge aura les siens (Ansible, S5-4).
- **Profil `observation` :** ces services ne démarrent qu'avec `--profile observation`. Le test de bout en bout et le `docker compose up` habituel s'en passent.
- **Outils de mesure :** ces services sont hors du durcissement D9 du système. cAdvisor est privilégié, parce qu'il lit Docker et le système de l'hôte ; node_exporter lit `/` en lecture seule.

Restent à faire dans S4-2 (#25) : l'exporteur eBPF (octets par destination, partie b) et chrony avec l'écart d'horloge mesuré (partie c).

## Journaux (S4-3)

Avec le même profil `observation`, Fluent Bit lit les journaux de tous les conteneurs et les envoie à Loki (http://localhost:3100).

| Service | Rôle | Configuration |
|---|---|---|
| `fluent-bit` | Lit les fichiers de journaux de Docker, garde ce qui n'est pas parti dans un **buffer sur disque**, envoie à Loki | `fluent-bit/fluent-bit.conf`, `fluent-bit/parsers.conf` |
| `loki` | Stocke les journaux de la machine d'observation et les sert aux requêtes (LogQL) | `loki/loki.yml` |

Retrouver tous les journaux d'un événement, Edge et Cloud confondus, par son identifiant (critère de S4-3) :

```bash
curl -s -G localhost:3100/loki/api/v1/query_range \
  --data-urlencode 'query={job="vidp"} | json | event="edge-a/cam1-20261222-150000/7/480p"'
```

Points à connaître :

- **Identifiant d'événement :** chaque journal lié à un événement porte le champ `event` (`nœud/vidéo/segment/variante`, `common/ids.py`), avec `node`, `video`, `segment` et `variant`. Les journaux sans événement décrivent le processus (démarrage, palier, décision par flux).
- **Libellés Loki :** `job=vidp`, `service` (edge, cloud, cloud-worker), `node` (la machine qui écrit, champ `host` de `common/logs.py`, comme le libellé `node` de Prometheus) et `level`. L'identifiant d'événement **n'est pas un libellé** : une valeur par segment ferait des milliers de flux dans Loki. On le filtre dans la ligne avec `| json | event="…"`.
- **`host` et `node` :** un journal du Cloud sur un segment d'edge-a porte `host=cloud` (libellé `node=cloud`) et le champ `node=edge-a` (l'Edge d'origine du segment).
- **Coupure du WAN :** Fluent Bit garde sur disque (`storage.type filesystem`) ce que Loki n'a pas confirmé, réessaie sans limite et l'envoie au retour du lien. Au-delà de 512 Mo en attente, les morceaux les plus anciens sont abandonnés. Chaque ligne garde sa date d'écriture (champ `ts`), et Loki accepte les lignes anciennes (`reject_old_samples: false`).
- **Filtrage :** seules les lignes de nos services (champ `service`) partent ; PostgreSQL, MediaMTX et les outils d'observation restent dans `docker logs`.
- **Rétention :** 30 jours dans Loki (durée des campagnes de mesure et de la démo).
- **Outil de mesure :** Fluent Bit lit `/var/lib/docker/containers` en lecture seule ; il est hors du durcissement D9, comme cAdvisor.

Test avec un vrai Loki et un vrai Fluent Bit (Docker requis), dont une coupure de Loki :

```bash
VIDP_E2E=1 uv run pytest tests/e2e/test_journaux.py -v
```

