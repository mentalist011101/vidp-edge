# Grafana (S4-5, D8)

Tableau de bord de la démo, **VidP-Edge — démo** (`tableaux/vidp-demo.json`). Il est fait pour montrer une perturbation du WAN (`tc`) puis la récupération. Sources de données : le Prometheus et le Loki de l'observation.

| Ligne | Ce qu'on y voit | Métriques |
|---|---|---|
| État de chaque Edge | palier de dégradation, lien coupé, décision de la politique par flux | `vidp_edge_palier`, `vidp_edge_lien_coupe`, `vidp_edge_decision` |
| Retard par flux | p95 de la publication, du séjour dans le buffer, de la réception au Cloud et de la retranscription ; file du worker ; incertitude des horloges | histogrammes `vidp_edge_*_secondes`, `vidp_cloud_reception_delai_secondes`, `vidp_cloud_travaux`, `vidp:incertitude_delai_edge_cloud_secondes` |
| Buffer de l'Edge | octets et éléments en attente, originaux, pertes | `vidp_edge_attente_*`, `vidp_edge_originaux_octets`, `vidp_edge_pertes` |
| WAN | débit par destination (eBPF), octets confirmés par variante, issues des envois, aller-retour et retransmissions TCP | `vidp_reseau_*`, `vidp_edge_octets_confirmes`, `vidp_edge_envois` |
| Énergie | puissance estimée par machine, utilisation du CPU | `node_cpu_seconds_total`, `node_memory_MemTotal_bytes` |
| Journaux | avertissements et erreurs des services (Loki) | `{job="vidp"}` |

## Points à savoir

- **Variable `Edge` :** elle filtre les Edge affichés (toutes par défaut).
- **L'énergie est une estimation en direct, pas une mesure.** Elle applique la formule de Cloud Carbon Footprint d'`observability/energie/energie.py`, avec les coefficients du processeur moyen : 0,74 à 3,5 W par vCPU selon la charge, et 0,392 W par Go de mémoire. Le chiffre d'un essai vient de `energie.py`, avec les coefficients des vraies machines (SCI, D8). Un test vérifie que les coefficients du tableau restent ceux d'`energie.py`.
- **Les p95 sont calculés sur 2 minutes glissantes.** Ils réagissent avec ce décalage ; un essai se juge sur les horodatages bruts (D10), pas sur ce tableau.
- **Modification :** le tableau est provisionné en lecture seule. Le modifier dans Grafana ne sert à rien : on change le JSON par une PR.

## Lancer en développement

```bash
docker compose -f docker-compose.dev.yml --profile observation up --build
```

Puis ouvrir http://localhost:3000, en accès anonyme en lecture seule.
