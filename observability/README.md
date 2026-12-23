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

## Horloges : chrony (S4-2, partie c)

Un délai Edge → Cloud se calcule avec deux horloges : celle de l'Edge, qui horodate le départ, et celle du Cloud, qui horodate l'arrivée. D8 demande donc de synchroniser les horloges avec chrony et de reporter l'écart restant comme une incertitude.

| Fichier | Rôle |
|---|---|
| `chrony/observation.conf` | chrony de la machine d'observation. Il suit les serveurs d'Ubuntu quand Internet est là ; sinon il sert lui-même de référence (`local stratum 10 orphan`, D12 : pas d'Internet à la démo). Il répond aux adresses privées. |
| `chrony/noeud.conf` | chrony des Edge et du Cloud : l'heure vient de `observation`. |
| `chrony/Dockerfile`, service `chrony-exporter` | chrony_exporter 0.16.0, le binaire officiel vérifié par son empreinte SHA-256. Il lit chronyd sur `127.0.0.1:323` et expose ses métriques sur le port 9123. |
| `prometheus/regles.yml` | Règles du Prometheus d'observation, testées par `prometheus/regles_test.yml` (`promtool test rules`). |

Règles :

- **`vidp:horloge_erreur_max_secondes{node}` :** erreur maximale de l'horloge d'une machine, soit `|écart actuel| + dispersion + délai jusqu'à la référence / 2`. C'est la borne que donne la documentation de chrony pour `chronyc tracking`.
- **`vidp:incertitude_delai_edge_cloud_secondes{node}` :** somme des erreurs maximales d'un Edge et du Cloud. C'est l'incertitude à reporter avec chaque délai Edge → Cloud (D10).

Points à connaître :

- **chrony tourne sur l'hôte** (`/etc/chrony/chrony.conf`), pas dans un conteneur : seul l'hôte règle l'horloge du noyau. Ces fichiers seront posés par Ansible (S5-4), avec l'entrée `observation` dans `/etc/hosts`.
- **L'exporteur est sur le réseau de l'hôte**, sans privilège : il parle à chronyd par la boucle locale. Les agents l'atteignent par `host.docker.internal:9123`. Sans chronyd sur l'hôte, il répond `chrony_up 0`.
- **Développement :** une seule machine, donc une seule horloge. L'agent de edge-a la collecte, et l'incertitude Edge → Cloud n'a pas de sens tant qu'il n'y a pas de série `node="cloud"`. Elle n'en prendra que sur les VM.
- **Pendant une coupure du WAN**, l'Edge ne joint plus `observation`. Son horloge dérive lentement, et la dispersion relevée par chrony augmente l'erreur maximale. C'est voulu : l'incertitude grandit avec la coupure.

**Vérification de fonctionnement** (2026-12-23, chrony 4.5, hors Docker, en mode `-x` qui ne touche pas à l'horloge) :
- un chronyd servait de référence et un second le suivait ;
- chrony_exporter et Prometheus 3.17.0, avec `regles.yml`, ont donné `vidp:horloge_erreur_max_secondes{node="edge-a"}` = 13,8 µs ;
- chronyc donnait au même moment 1,7 + 5,0 + 15,8 / 2 ≈ 14,6 µs, ce qui est cohérent (relevés à des instants proches mais différents).

C'est un contrôle, pas une mesure : l'écart réel entre les VM sera mesuré en S6.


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


## Énergie selon SCI (S4-4)

`energie/energie.py` estime l'énergie E de chaque machine avec deux modèles reconnus (D8), la répartit entre ses conteneurs et calcule l'énergie par résultat utile E/R de la norme SCI (ISO/IEC 21031:2024), sur le périmètre Edge + Cloud.

```bash
# 1. Séries de CPU de l'essai, depuis le Prometheus de l'observation (données brutes de l'essai)
uv run python observability/energie/energie.py collecter --prometheus http://localhost:9090 \
  --debut 2026-12-23T08:00:00Z --fin 2026-12-23T08:30:00Z -o cpu.json
# 2. Énergie par modèle, par machine, par conteneur, et par résultat utile
uv run python observability/energie/energie.py calculer \
  --machines observability/energie/machines.exemple.toml --cpu cpu.json --resultats 1200 -o energie.json
```

| Modèle | Puissance d'une VM | Source (version figée) |
|---|---|---|
| Cloud Carbon Footprint | vCPU × (min + u × (max − min)) + 0,392 W par Go ; min et max par microarchitecture (SPECpower) | `cloud-carbon-footprint@f584c54`, `AwsFootprintEstimationConstants.ts` |
| Boavizta | processeur physique a·ln(b·(100u + c)) + d, multiplié par vCPU / fils du processeur ; mémoire (3 + 0,055 × 32) W par barrette DDR4 de 32 Go, au prorata, × (0,7 + 0,3u) | `boaviztapi` 3.0.0 (`Boavizta/boaviztapi@33ece6b`), `consumption_profile.py` |

- **u** est l'utilisation du CPU de la VM, mesurée par node_exporter ; les cœurs utilisés par chaque conteneur viennent de cAdvisor. E = Σ P(u) × pas ; la part d'un conteneur est sa part du CPU utilisé à chaque pas. Le reste (repos, processus hors conteneurs) est compté à part, si bien que la somme retombe sur l'énergie de la machine.
- **Paramètres de Boavizta** : ils sont ajustés par Boavizta sur le TDP du processeur (scipy). On ne refait pas l'ajustement : `profil_boavizta.py` appelle leur paquet dans un environnement isolé, parce qu'il fixe une version de FastAPI incompatible avec le projet :

  ```bash
  uvx --from boaviztapi==3.0.0 python observability/energie/profil_boavizta.py "AMD EPYC 7763"
  ```

  On recopie sa sortie dans le fichier des machines. Notre formule rend les mêmes puissances que leur paquet (vérifié de 0 à 100 % ; test `tests/test_energie.py`).
- **Fichier des machines** : `machines.exemple.toml` contient des **valeurs d'exemple** (2 vCPU, 4 Go, processeur supposé). Il faut les remplacer par celles des VM de mesure (`lscpu`, `free -g`) quand elles seront connues (S5). Dans une VM, le nom du processeur est souvent masqué (« Intel Xeon Processor ») : CCF passe alors à ses coefficients moyens (`moyenne`), et pour Boavizta il faut demander le vrai processeur à l'hébergeur.
- **Périmètre** : machines `edge` et `cloud`. La machine d'observation est calculée mais exclue de E/R (PROTOCOLE.md). Le PUE vaut 1 par défaut (énergie des serveurs seuls, `--pue` sinon). Avec `--intensite` (gCO2e/kWh), le rapport donne aussi (E × I) / R ; la part fabrication M de SCI n'est pas comptée.
- **Limites, à déclarer dans le rapport** : c'est une **estimation**, pas une mesure (pas de RAPL dans une VM, D8). Boavizta suppose le processeur physique chargé comme la VM, et l'énergie du réseau n'est pas comptée. Les deux modèles servent d'encadrement : une conclusion n'est retenue que s'ils classent les configurations dans le même ordre (D8). Le rapport donne aussi le rapport Boavizta / CCF.
- **Pas manquants** : quand une donnée manque (agent coupé, rétention dépassée), le pas n'est pas compté, et le rapport donne leur nombre par machine pour qu'on voie la couverture.
