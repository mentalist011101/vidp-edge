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
- **Débit d'envoi limité (D8) :** un seul envoi à la fois (`max_shards: 1`), par lots de 500 échantillons au plus. Ce sont des valeurs de départ ; le coût en octets sur le WAN se lit avec l'exporteur eBPF ci-dessous (`destination="prometheus"`), à mesurer en S6.
- **Développement, une seule machine :** node_exporter et cAdvisor ne sont collectés que par l'agent de edge-a, pour ne pas compter deux fois la même machine. Sur les VM, chaque Edge aura les siens (Ansible, S5-4).
- **Profil `observation` :** ces services ne démarrent qu'avec `--profile observation`. Le test de bout en bout et le `docker compose up` habituel s'en passent.
- **Outils de mesure :** ces services sont hors du durcissement D9 du système. cAdvisor est privilégié, parce qu'il lit Docker et le système de l'hôte ; node_exporter lit `/` en lecture seule.

## Réseau par eBPF (S4-2, partie b)

Service `ebpf-exporter` (profil `observation`), collecté par l'agent de edge-a. `bpftrace` exécute `ebpf/reseau.bt` dans le noyau, et `ebpf/exporteur.py` expose le résultat sur le port 9435 :

| Métrique | Sens |
|---|---|
| `vidp_reseau_octets_envoyes_total{interface,source,destination}` | octets remis à la carte réseau, au niveau IP, en-têtes compris |
| `vidp_reseau_retransmissions_total{source,destination}` | segments TCP renvoyés |
| `vidp_reseau_srtt_secondes{source,destination}` | temps d'aller-retour lissé de TCP, pour les connexions actives |

Points à connaître :

- **Noms de nœuds :** `EBPF_NOEUDS` liste les nœuds, résolus par DNS (`cloud,edge-a`) ou donnés par adresse (`cloud=10.0.0.5`). Toute autre adresse est comptée sous `autre`. Les octets vers `cloud` (le WAN) se lisent ainsi à part de ceux vers `prometheus` (l'observation), comme le demande D8.
- **Interfaces comptées (`EBPF_INTERFACES`, `eth0` par défaut) :** un paquet traverse plusieurs cartes (conteneur, pont, carte de la machine). On ne compte donc que celles listées. En développement, chaque conteneur a sa carte `eth0`, et chaque paquet est compté une fois à la sortie de son émetteur. Sur une VM, il faudra mettre le nom de la carte WAN (par exemple `ens3`), et vérifier qu'elle ne double pas un comptage.
- **Tracepoints seulement, pas de kprobe :** ce sont des points d'observation stables d'une version du noyau à l'autre (`net:net_dev_start_xmit`, `tcp:tcp_retransmit_skb`, `tcp:tcp_probe`). IPv4 seulement.
- **Précision :** les octets utiles sont exacts. Avec la segmentation déléguée à la carte (GSO/TSO), les en-têtes ne sont comptés qu'une fois par gros paquet, donc sous-comptés de quelques pour cent.
- **Droits :** le conteneur est privilégié et lit `/sys/kernel/tracing` et `/sys/kernel/btf` de l'hôte. C'est le seul conteneur qui charge du code dans le noyau (D9).

**Vérification de fonctionnement** (2026-12-22, noyau 6.18, bpftrace 0.20.2, hors Docker) :
- 10 Mio envoyés par TCP vers un espace de noms réseau de test, par une paire veth ;
- l'exporteur a compté 10 497 120 octets, `source=edge-a`, `destination=cloud` : les données utiles et leurs en-têtes ;
- les retransmissions n'ont pas été provoquées : il faudrait des pertes, donc `tc` dans le netns.

C'est un contrôle, pas une mesure.

Reste à faire dans S4-2 (#25) : chrony et l'écart d'horloge mesuré (partie c).
