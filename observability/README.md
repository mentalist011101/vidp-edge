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
