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
2. **`complet`** : avec les SLO figés. Pour chaque essai : temps de reprise, pertes, finales manquantes, part de 480p remplacé, WER par boucle, extraits utiles, épisodes de violation, backlog, CPU, WSS, octets WAN, énergie par résultat utile. Ensuite : statistiques par phase et sur la fenêtre mesurée, volume évité, et règle de décision de D5 (point 11).

Les résultats vont dans `experiments/analyse/` par défaut, comme le prévoit le point 10 (`<étape>.json` et un résumé `<étape>.txt`) : les données brutes ne sont jamais réécrites. Les essais marqués `INVALIDE` sont comptés et exclus.

| Module | Rôle |
|---|---|
| `analyseur/essai.py` | Lecture d'un dossier d'essai (point 10) ; format de `phases.json` |
| `analyseur/grandeurs.py` | Latences, rattachement aux phases, pertes, retard, temps de reprise, finales manquantes, épisodes de violation (points 6 et 7) |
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
