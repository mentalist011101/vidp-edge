# experiments/

Scripts d'essai (phases, injection `tc`, charge, export), analyse (percentiles, bootstrap par essai), données brutes dans `runs/` (un dossier par essai), liste des vidéos de test dans `videos.md` (empreintes SHA-256 ; les vidéos elles-mêmes sont stockées hors Git).

Protocole : `docs/PROTOCOLE.md`, section « Essais de S6 ». Les numéros de point ci-dessous renvoient à cette section.

## Analyse (S6-1)

```bash
uv sync --all-extras    # groupe « experiences » : numpy, jiwer, num2words, matplotlib
uv run python -m experiments.analyseur nominal experiments/runs
uv run python -m experiments.analyseur complet experiments/runs --slo-segment 15 --slo-sous-titre 120 \
    --machines observability/energie/machines.toml
```

Deux étapes, comme le veut le point 7 :

1. **`nominal`** : seulement les régimes nominaux. Statistiques par configuration (mode et perturbation), par Edge et par type d'événement (360p, 480p, sous-titre final, brouillon), puis **SLO proposés** à partir des essais HY. Les SLO sont inscrits dans le protocole par une PR, puis figés.
2. **`complet`** : avec les SLO figés. Pour chaque essai : temps de reprise, pertes, finales manquantes, part de 480p remplacé, WER par boucle, extraits utiles, épisodes de violation, backlog, CPU, WSS, octets WAN, énergie par résultat utile, décomposition du retard. Ensuite : statistiques par phase et sur la fenêtre mesurée, volume évité, décomposition du retard par configuration, et règle de décision de D5 (point 11).

### Test de charge du Cloud à deux flux (T5)

```bash
uv run python -m experiments.analyseur charge experiments/runs
```

Règle : `docs/PROTOCOLE.md`, section « Test de charge du Cloud à deux flux » (#229). Les essais `charge-<1F|2F>_p<paire>` (`plan.json` avec `"test": "charge"`) sont lus à part et ignorés par `nominal` et `complet`. Sorties : `analyse/charge.json` et `analyse/charge.txt`.

- **Règle A** : pente de la file de retranscription sur les 20 min de charge, avec son intervalle à 95 % (bootstrap par essai), en 1F et en 2F. Si la file est instable, les vCPU qu'il faudrait sont extrapolés linéairement.
- **Règle B** : p95 de la durée d'envoi d'un segment 360p de C1, 2F − 1F, bootstrap par paire, marge max(1 s ; 10 % du p95 en 1F) : « protégée », « dégradée » ou « non concluant ». Le 480p est rapporté à côté, sans décider.
- **À côté** : débit de retranscription et médiane de `fini − pris`, délai d'inscription avec l'incertitude d'horloge, CPU et mémoire par conteneur, arrêts faute de mémoire (recommandation d'un Cloud de 6 Go s'il y en a en 2F).
- **Essai invalide** : fichier `INVALIDE`, ou un envoi parti plus de 1 s après le calendrier de l'injecteur.
- **Journal de l'injecteur** (`injecteur.csv`, une ligne par appel) : colonnes `cle`, `flux`, `variante`, `prevu`, `debut`, `fin`, `statut`. Le format complet est dans la docstring de `analyseur/charge.py`.

### Tableaux et figures du rapport

```bash
uv run python -m experiments.analyseur sorties experiments/runs
```

À lancer après `complet` (et `charge`, s'il a eu lieu) : la commande lit `analyse/complet.json` et `analyse/charge.json` et écrit dans `analyse/rapport/` :
- **`tableaux.md`** : tous les tableaux, prêts à coller dans le rapport, plus un CSV par tableau ;
- **les tableaux** : latences p50/p95/p99 avec leurs intervalles, p95 par phase, résilience (temps de reprise, pertes, finales manquantes, 480p remplacé, backlog et retour au nominal), réseau (octets WAN, volume évité), ressources et énergie par résultat utile, décomposition du retard, décision de D5, et règles A et B du test de charge ;
- **les figures** (PNG) :
  - p95 par scénario et par mode (`latence_p95.png`) ;
  - p95 du 360p par phase (`latence_par_phase_360p.png`) ;
  - temps de reprise et octets WAN par essai ;
  - décomposition du retard ;
  - test de charge (`charge.png`) ;
  - courbes de backlog de `edge-a` (`backlog.png`), lues dans les essais eux-mêmes.

Un scénario est une perturbation (P1 à P4) ; dans chaque scénario, une ligne par mode. Seul `edge-a` est rapporté (point 1). Les couleurs des modes sont les mêmes dans toutes les figures. Rien n'est saisi à la main : il suffit de relancer la commande après une nouvelle analyse.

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
| `analyseur/rapport.py` | Commande en deux étapes, plus `charge` et `sorties` |
| `analyseur/charge.py` | Test de charge du Cloud à deux flux (T5) : lecture, grandeurs, règles A et B ; format de `injecteur.csv` |
| `analyseur/sorties.py` | Tableaux (Markdown, CSV) et figures (PNG) du rapport, à partir des résultats de l'analyse |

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

# VM (déploiement k3s de #175), aux durées du protocole : un essai…
uv run python -m experiments.essai --pilote k3s --config experiments/essai/k3s.json lancer --mode HY --perturbation P1 --bloc 1
# … ou une session de la campagne, qui reprend là où la précédente s'est arrêtée (point 13).
uv run python -m experiments.essai --pilote k3s --config experiments/essai/k3s.json \
    --runs experiments/runs/campagne-s6 campagne --membre membre-1 \
    --fin-session 2026-12-24T05:00Z --epinglage "edge-a:0,1 cloud:2,3" --pousser campagne/s6
```

### Campagne en sessions (protocole, point 13)

Une session est un Codespace de 4 cœurs ouvert pour 4 à 5 h. La commande `campagne` en lance une ; on la relance telle quelle à chaque session. Il n'y a pas de fichier d'état : **l'état de la campagne, ce sont les dossiers d'essais** (module `essai/reprise.py`).

- **`TERMINE`** est écrit en dernier dans chaque dossier, une fois tout exporté, même pour un essai invalide. Au démarrage, un dossier qui n'a ni `TERMINE` ni `INVALIDE` vient d'un essai coupé (Codespace arrêté, quota épuisé) : il est marqué `INVALIDE` (« interrompu »).
- **Reprise** au premier bloc non fini, dans l'ordre du point 5 : priorité 1, puis 1 bis (`--priorite 1+1bis`, par défaut). Dans ce bloc, les essais jamais tentés d'abord, dans l'ordre, puis les invalides. Un bloc fini avec des invalides les voit donc relancés en tête de la session suivante. Aucun essai n'est sauté.
- **Arrêt de sécurité** : si le même essai est invalide deux fois dans la session, elle s'arrête. C'est l'expérience qui échoue, à examiner avant de relancer.
- **`--fin-session`** (UTC, avec « Z ») : aucun essai n'est lancé s'il peut dépasser cette heure. La marge vaut la durée maximale de l'essai (75 min), plus sa remise à zéro, plus 10 min d'export, soit 95 min par défaut. Un essai n'est jamais coupé volontairement.
- **`--remise-a-zero-min`** (10 par défaut) : la durée de la remise à zéro comptée dans cette marge (règle 4, complétée le 2026-12-24, #240). Après la répétition T6, on y met la plus longue remise à zéro relevée. La valeur est écrite dans `session.json`.
- **Démarrage refusé** (code de sortie 2, aucune mesure) dans trois cas :
  - un fichier a changé depuis le commit de la campagne (celui du premier essai, dans `version.json`), hors `docs/`, `experiments/analyseur/`, `experiments/runs/`, `spikes/`, `tests/` et les fichiers `.md`. À la première session, ce sont les modifications non commitées qui comptent ;
  - `--epinglage` diffère de celui de la première session. Le texte est libre, mais doit être le même à chaque session ;
  - la branche de `--pousser` contient des essais absents d'ici (`git pull` d'abord).
- **`session.json`** dans chaque dossier : identifiant de session, pseudonyme (`--membre membre-1`, jamais un nom de compte), fin prévue, machine hôte (`lscpu`, cœurs, mémoire ; pas le nom du Codespace, qui contient celui du compte), épinglage, rang de l'essai dans la session.
- **`--pousser BRANCHE`** : chaque dossier terminé ou invalide (y compris un interrompu) est commité (`exp: essai <dossier>`) et poussé sur la branche de la campagne, avec 4 essais. En cas d'échec, l'essai reste sur le disque, et un avertissement le signale : il faut le pousser à la main avant de supprimer le Codespace.
- Une campagne se fait avec `edge-a` seul. Une répétition à deux Edge se lance essai par essai (`lancer`).

Déroulé (points 3 et 4) :
1. **Remise à zéro** : services arrêtés, volumes vidés (buffers, base et fichiers du Cloud), variables du mode appliquées (point 2), services relancés. Le script relit ensuite l'environnement réel des Edge, et s'arrête si les variables du mode n'y sont pas.
2. Vérification des empreintes des vidéos (`videos.md`) ; heure de démarrage des caméras.
3. **Chauffe**, puis **régime nominal**.
4. **Perturbation** sur `edge-a` : le retrait est d'abord **planifié sur l'Edge lui-même** (`systemd-run`), puis la perturbation est appliquée. Chaque commande est journalisée dans `phases.json`, avec son heure UTC à la milliseconde et l'état lu juste après (`nft list`, `tc qdisc show`).
5. **Récupération** : toutes les 15 s, le script lit les segments reçus au Cloud et calcule la reprise de `edge-a`, avec la règle du point 6 (même code que l'analyse). La phase finit à la fin de la première fenêtre de 60 s qui tient le seuil, ou au bout de 15 min (« non repris »).
6. **Retour au nominal**, puis arrêt des caméras : leurs ffmpeg sont gelés par `SIGSTOP`, si bien que MediaMTX ne relance pas la diffusion.
7. **Vidange**, jusqu'à ce que plus rien n'attende dans les buffers ni au Cloud, ou 30 min (« non vidé »).
8. **Export** des données brutes du point 10 : tables du Cloud, décodage des segments, buffers, `politique.json`, configuration des services, machines, métriques Prometheus (`REQUETES`), séries de l'énergie, journaux Loki.

Contrôles du point 9 : quand l'un d'eux échoue, le script écrit `INVALIDE` avec la raison. En campagne, un essai invalide est relancé juste après son bloc (voir « Campagne en sessions »).
- perturbation appliquée à plus de 2 s de l'heure prévue, ou non retirée ;
- incertitude d'horloge > 0,1 s ;
- données de l'observation absentes plus de 60 s avant la fin ;
- empreinte des vidéos différente.

| Module (`essai/`) | Rôle |
|---|---|
| `plan.py` | Modes, perturbations, durées, ordre tiré (vérifié contre `random.Random(20261223)` par un test) |
| `perturbations.py` | Commandes nft, tc et stress-ng, et le retrait planifié (`systemd-run`) |
| `pilote.py` | `PiloteCompose` (dev) et `PiloteK3s` (VM, SSH et `k3s kubectl`) |
| `lancer.py` | Déroulé, reprise en direct, export, contrôles de validité, `TERMINE` |
| `reprise.py` | Campagne en sessions : état lu dans les dossiers, ordre de reprise, fin de session, refus de démarrer, `session.json`, envoi des dossiers |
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

## Test de charge du Cloud à deux flux (T5, #221)

Règle et définitions : `docs/PROTOCOLE.md`, section « Test de charge du Cloud à deux flux ». Le code est dans `experiments/charge/` :

- `corpus.py` extrait une fois, du buffer d'un Edge qui a tourné en mode EF, les sorties à rejouer : `video.json`, segments 360p et 480p, blocs Opus et brouillons, avec leurs empreintes (`corpus.json`). Bibliothèque standard seulement : il tourne aussi sur la VM de l'Edge.
- `injecteur.py` les rejoue en boucle au rythme d'un ou de deux flux, par le client F4 de l'Edge (`edge/envoyeur.py`) et le mTLS. Il écrit chaque appel dans `injecteur.csv` (format de l'analyseur, #247) et, avec le détail, dans `injecteur.jsonl`, puis un résumé (`injecteur.json`).
- `lancer.py` déroule un essai sur le déploiement k3s et enchaîne les 5 paires dans l'ordre tiré.

```bash
# 1. Une fois par vidéo : corpus de 10 blocs (5 min), déposé sur edge-a dans /var/lib/vidp/charge/corpus/.
#    edge-a a d'abord tourné en mode EF sur C1 ; C6 peut venir de edge-b (répétition à deux Edge, T4).
uv run python -m experiments.charge --config k3s.json enregistrer --flux C1
uv run python -m experiments.charge --config k3s.json enregistrer --flux C6 --source edge-b
# 2. Un essai…
uv run python -m experiments.charge --config k3s.json lancer --configuration 2F --paire 1
# … ou les 10, dans l'ordre du protocole, en reprenant les essais déjà faits.
uv run python -m experiments.charge --config k3s.json campagne
```

`k3s.json` est le fichier de la campagne (`experiments/essai/k3s.exemple.json`), avec `edge-b` dans `hotes` seulement pour enregistrer C6 depuis edge-b.

**Déroulé d'un essai.** Remise à zéro du Cloud (procédure de la campagne, mode EF) → déploiements des Edge à 0 → pod `charge-injecteur` sur `edge-a` (image, nœud, nom du Cloud, certificat et protections du conteneur de l'Edge, repris de son déploiement) → attente de la fin du pod (chauffe 5 min, charge 20 min, envois en vol 5 min) → export → `TERMINE`.

**Dossier** `experiments/runs/<AAAAMMJJ>T<hhmmss>Z_charge-<1F|2F>_p<paire>/` : `plan.json`, `version.json`, `injecteur.csv` (une ligne par appel : `cle, flux, variante, prevu, debut, fin, statut`, le format lu par l'analyseur de #247), `injecteur/` (journal détaillé, résumé, journal du pod), `corpus/<flux>.json` (manifeste et empreintes du contenu rejoué), `cloud/` (tables), `configuration/`, `machines.json`, `metriques/`, `journaux/`, `energie_cpu.json`, `phases.json` (chauffe, charge, vol), `INVALIDE` s'il y a lieu, `TERMINE` en dernier.

**Calendrier de l'injecteur.** `video.json` à t0, segment n à t0 + 6 (n + 1) s, bloc k à t0 + 30 (k + 1) s ; à un même instant : vidéo, sous-titres, 360p, Opus, 480p. Chaque envoi part à son heure dans un fil (16 par défaut) sans attendre les autres. La numérotation continue d'une boucle du corpus à l'autre. Un envoi non confirmé est réessayé comme par l'Edge (délai qui double), jusqu'à la fin des envois en vol ; une connexion fermée par le serveur pendant l'attente est refaite aussitôt, une fois (`reconnexion` dans le journal).

**Invalide** si un envoi part plus de 1 s après son heure (règle du protocole), si le pod échoue, si le résumé manque, si l'incertitude d'horloge dépasse 0,1 s pendant la charge, ou si l'observation n'est pas exportée. La campagne relance un essai invalide après sa paire, et s'arrête s'il est invalide deux fois.

**À la main, contre le Compose de dev** (vérification seulement, jamais une mesure) : `uv run python -m experiments.charge.injecteur --cloud-url http://localhost:8000 --node edge-a --prefixe essai --flux C1=<corpus> --sortie /tmp/charge --duree 60 --vol 10`.
