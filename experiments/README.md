# experiments/

Scripts d'essai (phases, injection `tc`, charge, export), analyse (percentiles, bootstrap par essai), données brutes dans `runs/` (un dossier par essai), liste des vidéos de test dans `videos.md` (empreintes SHA-256 ; les vidéos elles-mêmes sont stockées hors Git).

Protocole : `docs/PROTOCOLE.md`, section « Essais de S6 ». Les numéros de point ci-dessous renvoient à cette section.

## Analyse (S6-1)

```bash
uv sync --all-extras    # groupe « experiences » : numpy, jiwer, num2words
uv run python -m experiments.analyseur nominal experiments/runs
uv run python -m experiments.analyseur complet experiments/runs --slo-segment 15 --slo-sous-titre 120 \
    --machines observability/energie/machines.toml
```

Deux étapes, comme le veut le point 7 :

1. **`nominal`** : seulement les régimes nominaux. Statistiques par configuration (mode et perturbation), par Edge et par type d'événement (360p, 480p, sous-titre final, brouillon), puis **SLO proposés** à partir des essais HY. Les SLO sont inscrits dans le protocole par une PR, puis figés.
2. **`complet`** : avec les SLO figés. Pour chaque essai : temps de reprise, pertes, finales manquantes, part de 480p remplacé, WER par boucle, extraits utiles, épisodes de violation, backlog, CPU, WSS, octets WAN, énergie par résultat utile, décomposition du retard. Ensuite : statistiques par phase et sur la fenêtre mesurée, volume évité, décomposition du retard par configuration, et règle de décision de D5 (point 11).

**Décomposition du retard** (point 6, à la place du témoin `edge-b`) : pour chaque segment 360p et chaque version finale de `edge-a`, le retard est découpé en trois parts, avec leur médiane et leur p95 par phase.
- **Edge** = `produit` de l'élément envoyé − instant de capture ;
- **attente et WAN** = son `recu` au Cloud − son `produit` ;
- **Cloud** = `recu` de l'événement − `recu` du dernier élément dont le Cloud avait besoin.

L'élément envoyé dépend du cas :
- en EF et HY : le segment lui-même (pas de part Cloud), ou l'audio Opus du bloc pour une version finale ;
- en CO : les morceaux de l'original qui couvrent l'événement, pris à leur dernier `produit` et à leur dernier `recu`.

Les trois parts s'additionnent en la latence. La part qui monte pendant la perturbation désigne l'étape qui limite. Les valeurs viennent des tables du Cloud : `produit` y est l'horodatage de l'Edge, envoyé avec l'élément (`X-VidP-Produit`). La part « attente et WAN » mêle les deux horloges, donc l'incertitude d'horloge s'y applique.

Les résultats vont dans `experiments/analyse/` par défaut, comme le prévoit le point 10 (`<étape>.json` et un résumé `<étape>.txt`) : les données brutes ne sont jamais réécrites. Les essais marqués `INVALIDE` sont comptés et exclus.

| Module | Rôle |
|---|---|
| `analyseur/essai.py` | Lecture d'un dossier d'essai (point 10) ; format de `phases.json` |
| `analyseur/grandeurs.py` | Latences, rattachement aux phases, pertes, retard, temps de reprise, finales manquantes, épisodes de violation, décomposition du retard (points 6 et 7) |
| `analyseur/utile.py` | WER par boucle (normalisation et écoute de S0-1 ter), segments, blocs et extraits utiles (point 6) |
| `analyseur/metriques.py` | Exports Prometheus (`REQUETES`, partagé avec le script d'essai) : backlog, CPU, WSS, octets WAN, changements de décision |
| `analyseur/stats.py` | Percentiles, bootstrap par essai, différences par bloc, SLO, règle de D5 (points 7, 8 et 11) |
| `analyseur/rapport.py` | Commande en deux étapes |

Notions :
- **Bootstrap par essai entier** : pour estimer l'incertitude d'un percentile, on retire au hasard (avec remise) des essais entiers parmi ceux qu'on a, on recalcule le percentile, et on recommence 10 000 fois ; l'intervalle à 95 % est l'étendue des 95 % de valeurs centrales. Tirer des essais entiers, et non des segments, respecte le fait que les segments d'un même essai se ressemblent.
- **Différence par bloc** : HY et EF du même bloc de répétition ont tourné l'un après l'autre, dans les mêmes conditions ; on tire donc les blocs, et on compare les deux modes sur les mêmes blocs.

### Fichiers attendus du script d'essai

En plus du point 10 :
- `phases.json` : format dans la docstring de `analyseur/essai.py` ;
- `plan.json` : `mode`, `perturbation`, `bloc`, et `cameras` (`{"edge-a": {"video": "C1", "duree_s": …}}`, fichier diffusé et sa durée, pour le WER par boucle) ;
- `cloud/decodage.csv` : `node,video,variante,numero,decodable,duree_s` ;
- `metriques/<nom>.json` : une réponse `query_range` par entrée de `REQUETES` ;
- `energie_cpu.json` : sortie de `energie.py collecter`, du début de la chauffe à la fin de la vidange.

## Script d'essai (S6-1)

Un essai se lance en une commande ; il produit le dossier du point 10 dans `experiments/runs/`.

```bash
# Développement (Compose de dev, une seule machine) : durées raccourcies, jamais une mesure.
uv run python -m experiments.essai --pilote compose --echelle 0.15 lancer --mode HY --perturbation P1

# VM (déploiement k3s de #175), aux durées du protocole : un essai, ou une campagne dans l'ordre tiré.
uv run python -m experiments.essai --pilote k3s --config experiments/essai/k3s.json lancer --mode HY --perturbation P1 --bloc 1
uv run python -m experiments.essai --pilote k3s --config experiments/essai/k3s.json campagne --priorite 1
```

Déroulé (points 3 et 4) :
1. **Remise à zéro** : services arrêtés, volumes vidés (buffers, base et fichiers du Cloud), variables du mode appliquées (point 2), services relancés. Le script relit ensuite l'environnement réel des Edge, et s'arrête si les variables du mode n'y sont pas.
2. Vérification des empreintes des vidéos (`videos.md`) ; heure de démarrage des caméras.
3. **Chauffe**, puis **régime nominal**.
4. **Perturbation** sur `edge-a` : le retrait est d'abord **planifié sur l'Edge lui-même** (`systemd-run`), puis la perturbation est appliquée. Chaque commande est journalisée dans `phases.json`, avec son heure UTC à la milliseconde et l'état lu juste après (`nft list`, `tc qdisc show`).
5. **Récupération** : toutes les 15 s, le script lit les segments reçus au Cloud et calcule la reprise de `edge-a`, avec la règle du point 6 (même code que l'analyse). La phase finit à la fin de la première fenêtre de 60 s qui tient le seuil, ou au bout de 15 min (« non repris »).
6. **Retour au nominal**, puis arrêt des caméras : leurs ffmpeg sont gelés par `SIGSTOP`, si bien que MediaMTX ne relance pas la diffusion.
7. **Vidange**, jusqu'à ce que plus rien n'attende dans les buffers ni au Cloud, ou 30 min (« non vidé »).
8. **Export** des données brutes du point 10 : tables du Cloud, décodage des segments, buffers, `politique.json`, configuration des services, machines, métriques Prometheus (`REQUETES`), séries de l'énergie, journaux Loki.

Contrôles du point 9 : quand l'un d'eux échoue, le script écrit `INVALIDE` avec la raison. En campagne, un essai invalide est relancé juste après son bloc.
- perturbation appliquée à plus de 2 s de l'heure prévue, ou non retirée ;
- incertitude d'horloge > 0,1 s ;
- données de l'observation absentes plus de 60 s avant la fin ;
- empreinte des vidéos différente.

| Module (`essai/`) | Rôle |
|---|---|
| `plan.py` | Modes, perturbations, durées, ordre tiré (vérifié contre `random.Random(20261223)` par un test) |
| `perturbations.py` | Commandes nft, tc et stress-ng, et le retrait planifié (`systemd-run`) |
| `pilote.py` | `PiloteCompose` (dev) et `PiloteK3s` (VM, SSH et `k3s kubectl`) |
| `lancer.py` | Déroulé, reprise en direct, export, contrôles de validité, campagne |
| `verifier_segments.py` | Décodage et durée de chaque segment, exécuté dans le conteneur du worker |
| `k3s.exemple.json` | Adresses des machines (inventaire de Terraform : `edge-a`, `cloud`, `observation`), carte réseau de l'Edge, commande Ansible du mode |

**Un seul Edge mesuré** (protocole, point 1, révisé par #207) : un essai n'utilise que `edge-a` par défaut. Pour une **répétition à deux Edge** (vérifier le fonctionnement ; chiffres non comptés), ajouter `edge-b` à `hotes` et à `cartes` dans la configuration k3s, ou passer `--deux-edges` au Compose de dev. `plan.json` liste alors les deux Edge et porte `"repetition_deux_edges": true` ; l'analyseur écarte ces essais de ses statistiques et les liste à part. La perturbation ne porte toujours que sur `edge-a`.

Notions :
- **Espace de noms réseau** : la vue du réseau d'un processus (cartes, règles, routes). Dans le Compose de dev, chaque conteneur a le sien. `nsenter -n` exécute `nft` ou `tc` dans celui de `edge-a`, sans toucher au réseau de la machine.
- **Minuteur `systemd-run --on-active`** : une tâche que systemd lance seul après un délai. Le retrait d'une coupure ne dépend donc pas du réseau qu'elle coupe.

Sur les VM (`--pilote k3s`, procédure convenue avec A sur #187) :
- **variables du mode** : la commande `remettre_variables` est relancée avec `-e '{"edge_env_essai": {…}}'` (#196), ce qui rejoue aussi la vérification des images ;
- **remise à zéro** : Cloud, worker et Edge à 0 réplique ; tables du Cloud vidées (`TRUNCATE`) ; PVC des buffers et des médias supprimés (le fournisseur `local-path` efface lui-même leurs dossiers) ; manifeste `vidp.yaml` réappliqué ; attente de chaque Deployment ;
- **Prometheus et Loki** n'écoutent que les machines de l'inventaire : le script les lit par un **tunnel SSH** vers l'observation (`ssh -L`), ouvert le temps de l'export.

Notion : un **tunnel SSH** (`ssh -L port_local:127.0.0.1:9090 observation`) fait suivre les connexions d'un port du poste de contrôle vers un port de l'observation, à travers la connexion SSH déjà autorisée. Rien n'est ouvert de plus sur le pare-feu.

Le Compose de dev n'est jamais une mesure (D12) : une seule machine, une seule caméra pour tous les Edge, coupure restreinte à l'adresse du Cloud. Un test de bout en bout (`tests/e2e/test_essai_compose.py`, job « script d'essai ») y lance un essai raccourci, puis l'analyse.
