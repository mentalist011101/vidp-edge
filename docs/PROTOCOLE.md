# Protocole expérimental

Ce document fixe **avant toute mesure** les définitions, le déroulé des essais et les règles d'analyse (décision D10 du [journal](JOURNAL.md)). Il ne doit pas être modifié après avoir vu les résultats ; toute modification est datée et justifiée.

## Définitions

Le calcul exact de chaque grandeur pour les essais de S6 est précisé plus bas, section « Essais de S6 », point 6 (2026-12-23, avant toute mesure).

| Grandeur | Définition |
|---|---|
| Événement | Un segment vidéo (6 s, par résolution) ou un bloc de sous-titres (~30 s) |
| Résultat utile | Événement arrivé au Cloud, une seule fois, conforme à la référence (sous-titres : WER ≤ 20 % ; vidéo : segment décodable) |
| Latence | Du moment de capture de l'événement à sa disponibilité sur la page web |
| Pertes | Événements produits − événements reçus une seule fois. Cible : 0 |
| Backlog | Taille du buffer au cours du temps, en octets et en nombre d'éléments |
| Temps de reprise | Du rétablissement du lien jusqu'au début de la première fenêtre de 60 s dont le retard maximal ne dépasse pas le seuil nominal : le p95 des retards maximaux des fenêtres de 60 s du régime nominal (règle révisée le 2026-12-23, avant toute mesure : voir « Essais de S6 », point 6) |
| Volume évité | Octets WAN du Cloud-only − octets WAN de la configuration testée, sur les mêmes vidéos |
| Énergie par résultat utile | E / R selon la norme SCI (ISO/IEC 21031:2024), E estimée par Cloud Carbon Footprint et Boavizta, R = nombre de résultats utiles ; Edge + Cloud, machine d'observation exclue |

## Déroulé d'un essai

```
| chauffe | régime nominal | perturbation | récupération | retour au nominal |
  exclue      mesuré           mesuré          mesuré          mesuré
```

- Lancement uniquement par script ; heures de chaque phase et de `tc` enregistrées.
- Horloges synchronisées par chrony ; écart résiduel mesuré et reporté.

## Perturbations

| Perturbation | Valeurs |
|---|---|
| Coupure WAN | 2 min |
| Débit limité | 10, 5, 3, 2, 1 Mbit/s |
| Délai | 100 ms |
| Pertes de paquets | 1 % |
| Combinaison | Délai + pertes + débit limité |

## Analyse

- Au moins **5 répétitions** indépendantes par configuration.
- p50, p95, p99 ; le p99 n'est rapporté que sur au moins ~1 000 événements, sinon c'est dit explicitement.
- Intervalles de confiance par **bootstrap par essai entier** (les événements d'un même essai sont corrélés).
- Comparaisons : mêmes vidéos, mêmes machines, essais **alternés** ; on rapporte l'intervalle de la **différence**.
- SLO fixés après la mesure du régime nominal, puis figés.

## Liste de contrôle d'une règle de décision (ajoutée le 2026-12-04)

Ajoutée après S0-1 ter, dont deux règles ont dû être complétées ou interprétées après une première mesure. Avant de mesurer, vérifier que la règle écrite dit :

- [ ] **Tolérance chiffrée** : à partir de quel écart une valeur est « plus rapide », « ne monte pas », etc. (ex. « +2 points de WER au plus »).
- [ ] **Nombre de passages et façon de les combiner** : combien de répétitions, et quel résumé décide (médiane, maximum, chaque passage…).
- [ ] **Version des références** : sur quelles références la valeur de décision est calculée (avant ou après écoute, quel fichier).
- [ ] **Toutes les vidéos regardées pour une dégradation**, même si une seule décide : une dégradation forte sur une autre vidéo est rapportée.
- [ ] **Cas non concluant** : ce qui se passe si la mesure ne permet pas de trancher, et le réglage gardé alors.

## Priorités

1. Les 5 scénarios obligatoires (Cloud-only, Edge-first, hybride, coupure de 2 min, 5 et 10 Mbit/s).
2. Balayage du débit, délai, pertes, combinaison.
3. Comparaisons : orchestrateurs, chiffrement, VAD et énergie, tailles de modèle et WER, politiques d'ordre d'envoi, coût du mTLS.

## Données brutes

Un dossier par essai dans `experiments/runs/` : horodatages par événement, export des métriques, journaux, configuration, version du code et empreintes des images.

## Essais de S6 (écrit le 2026-12-23, avant toute mesure, #166 ; campagne sur 2 VM mesurées et reprise entre sessions, #207)

Cette section dit comment se déroulent et s'analysent les essais de S6. Elle est écrite **avant tout essai**. Ce qu'elle laisse ouvert est listé au point 12 et doit être tranché avant la première campagne. Le script d'essai (S6-1) l'applique ; il ne la complète pas. Toute modification ultérieure est datée et justifiée, et ne peut pas s'appuyer sur un résultat déjà vu.

### 1. Machines et vidéos

**Révisé le 2026-12-23, avant toute mesure** (#207, décision de Luciano) : les machines du professeur ne servent qu'au test et à la démo, et aucun PC du groupe ne peut porter 3 ou 4 VM de 2 vCPU. La campagne se fait donc dans GitHub Codespaces (4 cœurs, 16 Go, 32 Go de disque), avec **un seul Edge mesuré**. L'énoncé n'impose ni deux Edge, ni une machine d'observation à part, ni une taille de machine (page 4 : « Conteneurs sur le nœud Edge ; VM ou services dans le Cloud »). Version précédente : 4 VM (`edge-a`, `edge-b`, `cloud`, `observation`), `edge-b` servant de témoin.

- **Machines** : 3 VM KVM créées par Terraform (#190) dans le Codespace. Seules `edge-a` et `cloud` sont mesurées.

  | VM | Rôle | vCPU | Mémoire |
  |---|---|---|---|
  | `edge-a` | Edge et sa caméra | 2 | 4 Go |
  | `cloud` | Cloud complet (D12) | 2 | 4 Go |
  | `observation` | Prometheus, Loki, Grafana, référence de temps chrony | 1 | 1,5 Go |

  Le processeur, le nombre de vCPU, la mémoire et le noyau de chaque VM sont relevés à chaque essai, ainsi que le processeur et la topologie du Codespace (`lscpu`).
- **Observation sur une petite VM, pas sur le Codespace lui-même** (option envisagée puis écartée le même jour, avant toute mesure). Le rôle Ansible de l'observation installe Prometheus comme service système, sert l'heure aux autres machines par chrony et pose un pare-feu nftables. Sur le Codespace, il faudrait systemd, le droit de servir l'heure et une modification du réseau du Codespace, que CLAUDE.md exclut. La petite VM est la forme que le job « VM » de la CI déploie déjà (`deploy/terraform/ci.tfvars`). Repli si la mémoire ou le disque manquent : observation sur la VM du Cloud (inventaire `exemple-2-machines.yml`), déclaré dans le rapport.
- **Cœurs partagés** : 5 vCPU de VM pour les 4 vCPU du Codespace, qui sont probablement 2 cœurs physiques (D12 : 2 vCPU de Codespace = 1 cœur). L'Edge et le Cloud se disputent donc les mêmes cœurs : la charge de l'un ralentit l'autre, et cette charge dépend du mode (en CO, le Cloud transcode tout). Cela peut biaiser les comparaisons entre modes. Limitation prévue, à vérifier à la répétition : si `lscpu` montre deux cœurs physiques à deux fils chacun, chaque VM mesurée est épinglée sur les deux fils d'un même cœur (`edge-a` sur l'un, `cloud` sur l'autre) ; l'observation et l'hôte restent libres. L'épinglage est le même pour toute la campagne et il est enregistré avec chaque essai. Si l'épinglage est impossible, la limite est déclarée.
- **Mémoire du Cloud : 4 Go**, comme D12. La campagne confirme donc aussi #58 (Cloud complet et un seul processus turbo en 4 Go) sur une vraie VM. Si la répétition montre un arrêt faute de mémoire, le Cloud passe à 6 Go (taille de la CI) avant le premier essai mesuré, et c'est déclaré.
- **Caméra simulée sur la machine de l'Edge** : chaque Edge lit une caméra qui tourne sur sa propre VM, par l'interface locale (loopback). La perturbation porte sur toute la carte réseau de l'Edge (D12). Si la caméra était sur une autre machine, une coupure WAN couperait aussi la source : l'Edge ne produirait plus rien, et l'essai ne mesurerait ni buffer ni reprise. La caméra simule un appareil du réseau local, pas un envoi par le WAN. Son conteneur est exclu du CPU, de la mémoire et de l'énergie de l'Edge, mais il est relevé à part.
- **Vidéo** : `edge-a` diffuse **C1** en boucle, une des deux vidéos dont le WER du modèle du Cloud est mesuré sous 20 % (S0-1 ter : 19,3 %). **C6** (15,2 %) ne sert plus qu'aux répétitions à deux Edge. Les fichiers sont préparés une fois par `camera/preparer_source.sh` (H.264, 720 pixels au plus, S1-a). Leurs empreintes SHA-256 sont listées dans `experiments/videos.md`, puis vérifiées au début de chaque essai.
- **Deux Edge, hors campagne** : la démo s'adapte au nombre de machines que fournit le professeur (deux Edge dès 3 machines). Des répétitions à deux Edge (C1 sur `edge-a`, C6 sur `edge-b`) sont faites de notre côté pour vérifier le fonctionnement. Leurs chiffres ne sont pas comptés et ne servent à aucune décision.

### 2. Configuration des trois modes

| Mode | Code | Variables de l'Edge | Remarque |
|---|---|---|---|
| Cloud-only (référence) | CO | `EDGE_TRAITEMENT=cloud` | L'Edge garde et envoie l'original ; le Cloud transcode et transcrit (#124, #128) |
| Edge-first | EF | `EDGE_TRAITEMENT=edge`, `EDGE_AUDIO_OPUS=true`, `EDGE_POLITIQUE_RETARD_HAUT_S=1000000000` | Le seuil inatteignable empêche tout déport : l'Edge traite toujours tout. Le Cloud retranscrit tous les blocs (D7) |
| Hybride adaptatif | HY | `EDGE_TRAITEMENT=edge`, `EDGE_AUDIO_OPUS=true`, seuils de D5 par défaut | Le système livré |

Les autres variables gardent leur valeur par défaut. La configuration complète de chaque service est enregistrée avec l'essai.

### 3. Perturbations

Une perturbation porte sur **`edge-a`**, le seul Edge mesuré. **Il n'y a plus de témoin** (révision du 2026-12-23, #207). Un second Edge non perturbé aurait montré si c'est le Cloud ou le lien qui limite. Cette attribution passe désormais par la **décomposition du retard par étape** (point 6) : capture, écriture dans le buffer de l'Edge, réception au Cloud, version finale. La variante « deux Edge perturbés ensemble » est retirée de la priorité 2.

| Code | Perturbation | Mise en œuvre | Durée |
|---|---|---|---|
| P1 | Coupure WAN | nftables : tout le trafic de la carte de `edge-a` est rejeté, dans les deux sens (D10, S2-4) | 2 min |
| P2 | Débit limité à 10 Mbit/s | `tc netem rate 10mbit` en sortie de la carte de `edge-a` | 10 min |
| P3 | Débit limité à 5 Mbit/s | `tc netem rate 5mbit`, de même | 10 min |
| P4 (validé par Luciano le 2026-12-23) | Edge surchargé, lien bon | `stress-ng --cpu 1` sur `edge-a`, dans un conteneur à part | 10 min |
| Priorité 2 | 3, 2, 1 Mbit/s ; délai de 100 ms ; 1 % de pertes ; combinaison 100 ms + 1 % + 2 Mbit/s | `tc netem` en sortie, de même | 10 min |

- **Rétablissement planifié sur l'Edge lui-même** : pendant une coupure, la machine d'observation ne joint plus `edge-a`. Le script programme donc le retrait de la perturbation **sur `edge-a`**, avant de l'appliquer (par exemple avec `systemd-run --on-active=120`). Il ne compte pas sur le réseau pour l'enlever.
- Chaque commande `tc` ou `nft` est enregistrée avec son heure UTC à la milliseconde, ainsi que l'état réel lu juste après (`tc qdisc show`, `nft list ruleset`).
- La limite de débit s'applique en sortie seulement, c'est-à-dire dans le sens Edge → Cloud, celui des envois. Le sens retour (réponses du Cloud) n'est pas bridé. C'est une limite déclarée.
- Les envois vers l'observation (Prometheus, Fluent Bit) passent par la même carte, donc par la même limite (D12). Leurs octets sont comptés à part (point 6).

### 4. Phases d'un essai

| Phase | Durée | Ce qui la termine |
|---|---|---|
| Remise à zéro | — | Services arrêtés ; buffers des Edge, tables et fichiers du Cloud vidés ; services relancés ; caméras redémarrées au début du fichier |
| Chauffe (exclue des statistiques) | 5 min | Durée fixe |
| Régime nominal | 10 min | Durée fixe |
| Perturbation | Selon le tableau du point 3 | Retrait planifié |
| Récupération | 15 min au plus | Critère de reprise atteint pour `edge-a` (point 6) : la phase finit à la fin de la première fenêtre de 60 s qui le remplit ; sinon la limite de 15 min. L'essai est alors noté « non repris » |
| Retour au nominal | 5 min | Durée fixe ; les caméras s'arrêtent à la fin de cette phase |
| Vidange (rien n'est produit) | 30 min au plus | Plus rien en attente dans les buffers des Edge, et plus aucun travail en attente ou en cours au Cloud ; sinon la limite de 30 min. L'essai est alors noté « non vidé » |

**Fenêtre mesurée** : du début du régime nominal à la fin du retour au nominal. Les événements sont rattachés à une phase selon leur instant de capture.

**Budget** : environ 35 min par essai pour une coupure et 45 min pour un débit limité, vidange comprise. Au pire, 75 min. La priorité 1 (45 essais) demande donc environ 30 h de machines attendues, et 56 h au pire. C'est plus que l'ordre de grandeur de D10 (19 h), qui ne comptait ni la récupération ni la vidange.

### 5. Campagnes et ordre des essais

- **Priorité 1** : 3 modes × 3 perturbations (P1, P2, P3) × 5 répétitions = **45 essais**. Le régime nominal de chaque essai donne la mesure nominale ; il n'y a pas d'essai nominal à part.
- **Priorité 1 bis** (P4 validé le 2026-12-23) : EF et HY × P4 × 5 = **10 essais**. Sans P4, Edge-first et hybride se comportent pareil sous une coupure ou un débit limité : le déport n'a lieu que si l'Edge est débordé avec un lien bon (règle de D5). La politique adaptative ne serait alors jamais mise à l'épreuve.
- **Priorité 2** : HY × les 6 perturbations de priorité 2 × 5 = **30 essais**. Ensuite, si le temps le permet : CO à 3 et 1 Mbit/s. La variante « deux Edge perturbés » est retirée (un seul Edge mesuré, #207).
- **Ordre tiré au hasard, par blocs** (D10, essais alternés) : un bloc contient chaque configuration une fois. Le tirage est fait ici, avant toute mesure (Python `random.Random(20261223)`, une permutation par bloc) :

| Bloc | Ordre de la priorité 1 |
|---|---|
| 1 | HY-P2 → CO-P3 → EF-P1 → HY-P1 → CO-P1 → EF-P3 → EF-P2 → CO-P2 → HY-P3 |
| 2 | EF-P1 → CO-P2 → HY-P1 → EF-P3 → CO-P3 → CO-P1 → HY-P2 → EF-P2 → HY-P3 |
| 3 | EF-P3 → CO-P2 → CO-P3 → HY-P1 → EF-P2 → EF-P1 → HY-P2 → CO-P1 → HY-P3 |
| 4 | CO-P1 → EF-P2 → EF-P1 → CO-P3 → HY-P2 → HY-P1 → HY-P3 → CO-P2 → EF-P3 |
| 5 | HY-P3 → CO-P2 → CO-P3 → HY-P1 → EF-P1 → EF-P3 → HY-P2 → CO-P1 → EF-P2 |

P4 (graine 202612231) : HY puis EF dans les blocs 1 et 2, EF puis HY dans les blocs 3 à 5. La priorité 2 sera tirée de la même façon, avec la graine 202612232, avant sa première mesure.

### 6. Calcul de chaque grandeur

Notations : `debut` est l'instant où le découpeur de l'Edge lance ffmpeg (schéma V, approximation déclarée dans INTERFACES, section 10). `debut_s` et `duree_s` sont les bornes de l'élément dans la vidéo, reprises comprises.

**Instant de capture d'un événement** = `debut + debut_s + duree_s`, c'est-à-dire la fin de l'événement : un segment ou un bloc ne peut pas exister avant sa dernière image. La latence « depuis la première image » vaut 6 s de plus pour un segment, et 30 s de plus pour un bloc.

| Grandeur | Calcul | Source |
|---|---|---|
| Latence d'un segment (360p, 480p) | `recu` (inscription dans `segments` au Cloud) − instant de capture. Calcul identique en CO, où le segment est produit au Cloud à partir de l'original | PostgreSQL du Cloud |
| Latence d'un sous-titre final | `recu` de la version `finale` dans `sous_titres` − instant de capture du bloc | PostgreSQL du Cloud |
| Décomposition du retard (ajoutée le 2026-12-23, #207, à la place du témoin) | Pour chaque segment 360p et chaque bloc : *part de l'Edge* = `produit` (écriture dans le buffer, horloge de l'Edge) − instant de capture ; *attente et WAN* = `recu` − `produit` ; *part du Cloud*, pour une version finale = son `recu` − `recu` du dernier élément dont le Cloud a besoin pour ce bloc (audio Opus en EF et HY ; dernier morceau de l'original qui couvre le bloc en CO). Médiane et p95 de chaque part, par phase. La part qui monte pendant la perturbation désigne le segment qui limite (Edge, WAN ou Cloud). L'incertitude d'horloge s'applique aux parts qui mêlent les deux horloges. **Précisé le 2026-12-24, avant toute mesure** (#232, #240) : en CO, les morceaux de l'original qui couvrent l'événement sont résumés par leur dernier `produit` et leur dernier `recu` (le dernier morceau dans la vidéo n'est pas toujours le dernier arrivé, après un réessai, et la part du Cloud pourrait alors être négative) ; la même découpe s'applique au segment 360p en CO, produit au Cloud ; les `produit` sont lus dans les tables du Cloud (valeur envoyée par l'Edge), pas dans la copie du buffer. La part de l'Edge et celle du Cloud tiennent chacune sur une seule horloge : seule la part « attente et WAN » porte l'incertitude d'horloge | PostgreSQL du Cloud |
| Latence d'un brouillon (EF, HY) | Même calcul sur la version `brouillon`. **Rapportée, jamais comptée comme un résultat utile** : le brouillon ne tient pas la règle des 20 % (D7) | PostgreSQL du Cloud |
| Incertitude d'horloge | `vidp:incertitude_delai_edge_cloud_secondes`, prise à sa valeur maximale sur la fenêtre mesurée. Elle est rapportée avec chaque latence, car `debut` est lu sur l'horloge de l'Edge et `recu` sur celle du Cloud | chrony (#155) |
| Part de 480p remplacé | Positions 480p servies en 360p (table `substitutions`) / positions 480p de la fenêtre | PostgreSQL du Cloud |
| Pertes | Pour chaque Edge et chaque variante (vidéo, st, 360p, 480p, opus, morceaux de l'original) : éléments inscrits dans le buffer pendant l'essai − éléments présents une fois au Cloud après la vidange. Elles se décomposent en **perdus** (état `perdu` ou `refuse` du buffer, avec la raison) et **non livrés** (encore en attente quand la vidange s'arrête à sa limite). Cible : 0 | SQLite des Edge, PostgreSQL |
| Finales manquantes | Blocs entièrement capturés avant la fin du retour au nominal, sans version finale après la vidange. Le dernier bloc, coupé par l'arrêt de la caméra, est exclu dans tous les modes : tant que l'Edge n'envoie pas `PUT …/fin` (ajouté par B après le mTLS, décision du 2026-12-23), il n'est pas traité en CO ; l'exclusion est gardée ensuite, pour que tous les essais se comparent | PostgreSQL |
| Envois répétés | Hausse de `vidp_edge_envois{issue="deja_recu"}` pendant l'essai. Ce n'est pas une perte, mais un coût en octets | Prometheus |
| Backlog | Côté Edge : `vidp_edge_attente_octets` et `vidp_edge_attente_elements`. Côté Cloud : les travaux en attente (`vidp_cloud_travaux`). On rapporte la courbe, le maximum, l'aire (octets × secondes) et la durée de retour au niveau nominal | Prometheus, toutes les 15 s |
| Retard de `edge-a` à l'instant t | t − (`debut` + fin du dernier segment 360p reçu sans trou avant t), calculé a posteriori seconde par seconde à partir des `recu` (définition de `retard_s`, INTERFACES section 8) | PostgreSQL |
| Temps de reprise | **Règle révisée le 2026-12-23, avant toute mesure** (#188, décision de Luciano). *Seuil* : pour chaque fenêtre glissante de 60 s entièrement comprise dans le régime nominal du même essai (pas de 1 s, soit 541 fenêtres pour 10 min), on prend le retard maximal de `edge-a` ; le seuil est le p95 de ces maxima (`numpy.percentile`, interpolation linéaire par défaut). *Reprise* : premier instant t ≥ retrait de la perturbation tel que le retard maximal sur [t, t + 60 s] ne dépasse pas le seuil ; temps de reprise = t − retrait. La fenêtre doit finir dans la récupération (15 min), sinon l'essai est « non repris » : le plus grand temps de reprise mesurable est donc 14 min. *Raison* : l'ancienne règle (« retard sous le p95 du retard nominal pendant au moins 60 s ») n'était presque jamais remplie : le retard monte puis retombe à chaque segment de 6 s, et dépasse donc son propre p95 environ 5 % du temps, même en régime normal. Sur des données synthétiques avec un retour parfait après coupure, tous les essais auraient été « non repris » (ambiguïté trouvée par l'agent B, avant toute mesure). Comparer des maxima de fenêtres de même durée rend la règle juste par construction : une fenêtre nominale typique la remplit. Options écartées : médiane du retard sur 60 s sous le p95 (peut déclarer la reprise trop tôt, alors que des pics restent) ; maximum du régime nominal comme seuil (un seul point aberrant fausse tout) | PostgreSQL |
| Temps de vidange de la file du Cloud | Du retrait de la perturbation au retour de la file de travaux à son niveau nominal | Prometheus |
| Octets WAN | Octets au niveau IP comptés par l'eBPF, par paire de nœuds, du début de la chauffe à la fin de la vidange, rapportés à **la minute de vidéo produite** pendant l'essai. Trois flux séparés : Edge → Cloud, Cloud → Edge, Edge → observation | eBPF (#150) |
| Volume évité | (octets Edge → Cloud par minute de vidéo en CO − même grandeur dans le mode testé) / grandeur CO. Calculé pour la même perturbation, le même Edge et le même bloc de répétition | eBPF |
| WSS | `container_memory_working_set_bytes` par conteneur, maximum et médiane par phase. Pour chaque machine : `MemTotal − MemAvailable` | cAdvisor, node_exporter |
| CPU | Débit de `container_cpu_usage_seconds_total` sur 1 min, moyenne et p95 par phase, en vCPU. Même calcul par machine (temps non inactif) | cAdvisor, node_exporter |
| Énergie par résultat utile | `observability/energie/energie.py` du début de la chauffe à la fin de la vidange, sur `edge-a` et `cloud`. Le processeur du Codespace est partagé et peut changer d'une session à l'autre : E se compare entre modes, sa valeur absolue reste une estimation. Sont exclus : l'observation, les caméras et `stress-ng` (rapportés à part). E / R, avec R défini ci-dessous | #157 |

**Résultat utile**, précision de la définition de D1 pour le calcul :
- **Segment utile** : présent une seule fois au Cloud, avec la même empreinte SHA-256 qu'à l'Edge (en CO : produit au Cloud). Il doit aussi être décodable : `ffmpeg -v error -i <segment> -f null -` ne signale aucune erreur, et sa durée vaut 6 s à ± 0,5 s près, sauf le dernier. La vérification est faite sur le stockage du Cloud à la fin de la vidange ; seul son résultat est gardé.
- **Bloc de sous-titres utile** : version finale présente une seule fois, et WER de sa boucle ≤ 20 %. Un bloc sans parole (`voix` faux) est utile s'il a sa version finale.
- **WER par boucle** : le WER n'a de sens que sur un passage entier (S0-1 ter le calcule par vidéo), et nos références ne sont pas datées mot par mot. On le calcule donc sur **chaque boucle complète** de la vidéo dans la fenêtre mesurée. Le texte de chaque réplique finale est rattaché à la boucle qui contient son milieu. La position dans le fichier se calcule ainsi : (`debut` + temps de la réplique − instant de démarrage de la caméra) modulo la durée du fichier. On compare ensuite à la référence après l'écoute à l'aveugle (`spikes/s0-1b-whisper-corrections/references/<vidéo>.txt`, corrigée par `ecoute/ecoute.tsv` comme le fait `rescore.py`), avec la même normalisation que `rescore.py`. Les empreintes des fichiers de référence sont enregistrées.
- **Extrait utile**, unité R de l'énergie (D1 : métadonnées + 360p + 480p) : position de 6 s de la fenêtre mesurée dont le 360p, le 480p et le bloc qui la couvre sont utiles.

L'écart entre l'inscription au Cloud et l'affichage réel dans le navigateur (hls.js recharge la liste environ toutes les 6 s) n'est pas mesuré : c'est une limite déclarée.

### 7. SLO et violation

- **Calcul, une seule fois**, sur les régimes nominaux des 15 essais HY de la priorité 1, ceux de `edge-a` (seul Edge mesuré depuis #207 ; environ 1 500 segments par variante, assez pour un p99) :
  - **SLO d'un segment** (360p, 480p) : borne haute de l'intervalle à 95 % du p99 nominal, × 1,5, arrondie aux 5 s supérieures ;
  - **SLO d'un sous-titre final** : de même avec le p95 (trop peu de blocs pour un p99), arrondi aux 30 s supérieures. Ce SLO n'existe que si la file du Cloud est stable en régime nominal, c'est-à-dire si l'intervalle à 95 % de la pente des travaux en attente contient 0 ou est négatif. Sinon, il n'y a pas de SLO des sous-titres finals. Le constat « la retranscription du Cloud ne suit pas le débit » est alors un résultat : leur retard croît avec la durée de l'essai, et leurs percentiles en dépendent.
- **Figés avant l'analyse des perturbations** : le script d'analyse traite d'abord les seuls régimes nominaux. Les SLO sont inscrits ici, datés, par une PR. Ensuite seulement, les phases de perturbation sont analysées.
- **Événement en retard** : latence > SLO. **Épisode de violation** : intervalle pendant lequel plus de 1 % des événements capturés dans les 60 s précédentes sont en retard. On rapporte le début, la fin et la durée de chaque épisode, sur la chronologie de l'essai.

### 8. Analyse

- **Statistiques par essai**, par phase et sur la fenêtre mesurée, séparément pour chaque Edge et chaque type d'événement.
- **Percentiles** empiriques (`numpy.percentile`, méthode par défaut `linear`). Le p99 n'est rapporté que si les essais réunis de la configuration comptent au moins 1 000 événements dans la phase, sinon c'est écrit (D10). Ordre de grandeur attendu, non mesuré, avec un seul Edge (#207) : environ 500 segments par variante en régime nominal pour 5 essais (100 par essai), donc **pas de p99 du régime nominal par configuration**, ce qui est écrit dans le rapport. Sur la fenêtre mesurée entière (18 à 40 min par essai selon la perturbation et la reprise), environ 900 à 2 000 segments par variante pour 5 essais : le p99 n'y est rapporté que si le compte atteint 1 000. Environ 180 à 400 sous-titres finals pour 5 essais sur la fenêtre.
- **Intervalles** : bootstrap par essai entier. On tire 5 essais avec remise, on réunit leurs événements et on recalcule la statistique ; 10 000 tirages, intervalle des percentiles à 95 %, graine fixe. Avec 5 essais, il n'y a que 126 tirages distincts, et l'intervalle est trop étroit. Le minimum et le maximum des valeurs par essai sont donc toujours rapportés à côté.
- **Différences entre modes** : bootstrap par bloc de répétition. On tire les blocs avec remise, et on calcule la différence de la statistique entre les deux configurations sur les mêmes blocs.

### 9. Validité d'un essai

Un essai est **invalide** quand c'est l'expérience qui échoue, pas le système :
- incertitude d'horloge Edge–Cloud > 0,1 s pendant la fenêtre mesurée ;
- perturbation non appliquée, ou appliquée ou retirée à plus de 2 s de l'heure prévue ;
- données de l'observation manquantes plus de 60 s après la vidange (pendant une coupure, l'agent Prometheus et Fluent Bit gardent les données et les renvoient ensuite) ;
- vidéo de la caméra dont l'empreinte diffère, ou VM redémarrée ou déplacée par l'hébergeur ;
- (ajouté le 2026-12-23, #207) essai interrompu : Codespace arrêté, quota épuisé, fin de session, ou script coupé (point 13, règle 2) ;
- (de même) commit différent de celui de la campagne (point 13, règle 5). Un épinglage des VM différent de celui de la campagne n'invalide pas d'essai : il empêche la session de démarrer (point 13, règle 5, précisé le 2026-12-24, #230), ce qui donne le même résultat sans perdre un essai.

Un essai invalide garde son dossier, marqué `INVALIDE` avec la raison, et il est relancé juste après son bloc (si le bloc s'est fini avec une session, au début de la suivante : point 13). Le nombre d'essais invalides est rapporté.

**Restent valides et sont rapportés** : le redémarrage d'un service, un arrêt pour mémoire épuisée, une perte, une file qui ne se vide pas. Ce sont des comportements du système. Aucun essai n'est écarté pour ses résultats.

### 10. Dossier d'un essai

`experiments/runs/<AAAAMMJJ>T<hhmmss>Z_<mode>-<perturbation>_b<bloc>/` :

| Fichier | Contenu |
|---|---|
| `plan.json` | Mode, perturbation et ses paramètres, bloc, rang dans le bloc, durées des phases, graine |
| `version.json` | Commit exact et état de l'arbre (modifié ou non), `images.json` (empreintes des images, D6) |
| `machines.json` | Processeur, vCPU, mémoire, noyau, nom de chaque VM |
| `configuration/` | Variables d'environnement de chaque service, secrets exclus |
| `phases.json` | Heures UTC à la milliseconde : démarrage des caméras, début et fin de chaque phase, chaque commande `tc`, `nft` ou `stress-ng` avec l'état lu ensuite |
| `session.json` (ajouté le 2026-12-23, #207) | Session : identifiant, pseudonyme du compte (`membre-1`, `membre-2`… ; aucun nom de compte réel dans le dépôt), type de Codespace, `lscpu` de l'hôte, épinglage des VM, rang de l'essai dans la session |
| `edge-a/` | Copie de `buffer.sqlite` et de `politique.json` à la fin de la vidange |
| `cloud/` | Tables `videos`, `segments`, `sous_titres`, `recus`, `travaux`, `substitutions` en CSV ; vérification du décodage de chaque segment |
| `metriques/` | Export Prometheus (`query_range`, pas de 15 s) des séries du point 6, pour la durée de l'essai |
| `journaux/` | Export Loki de la durée de l'essai, compressé |
| `energie.csv` | Sortie de `energie.py` |
| `cahier.md` | Notes de l'opérateur (S6-3) : incidents et anomalies, heure par heure |
| `INVALIDE` | Seulement si l'essai est invalide, avec la raison |
| `TERMINE` (ajouté le 2026-12-23, #207) | Écrit en dernier, une fois toutes les données exportées : sans lui, l'essai a été coupé (point 13) |

Aucune vidéo n'est versionnée. Les résultats calculés vont dans un dossier `analyse/` à part : les données brutes ne sont jamais réécrites.

### 11. Règles de décision de S6

**Seuils de la politique adaptative (D5)**, sur les essais HY et sur P4 :
- *Critère de stabilité* : au plus 2 changements de décision par flux et par heure de régime nominal (`vidp_edge_changements_decision`), sur tous les essais HY.
- *Critère d'utilité* (P4) : le déport libère le CPU de l'Edge, et rien d'autre. Le bloc audio part en Opus dans les deux modes, et le Cloud retranscrit tout dans les deux cas. Le gain attendu porte donc sur la vidéo. Critère : le p95 de latence 360p de `edge-a`, sur la perturbation et la récupération réunies, est plus bas en HY qu'en EF, avec un intervalle de la différence qui exclut 0. Marge de non-dégradation : max(1 s ; 10 % de la valeur EF). Sont rapportés à côté, sans décider : la latence des sous-titres finals, le nombre de brouillons produits (le déport les supprime) et le CPU de l'Edge.
- *Décision* :
  - stabilité et utilité tiennent : les seuils de départ deviennent les seuils retenus ;
  - la stabilité échoue : l'hystérésis est élargie une seule fois (retard bas = 30 s, autonomie haute = 900 s), et 5 nouveaux essais HY confirment ou non sur la perturbation en cause ; si elle échoue encore, l'oscillation est rapportée comme une limite et les seuils de départ sont gardés ;
  - HY est pire qu'EF au-delà de la marge : le déport est désactivé par défaut ;
  - la différence reste dans la marge : le déport est gardé, et le constat « pas de gain mesurable sur nos machines » est rapporté.
- *Cas non concluant* (intervalle qui contient à la fois 0 et la marge) : seuils de départ gardés, résultat rapporté comme non concluant.
- *Toutes les vidéos* : une seule vidéo (C1) est mesurée depuis #207 ; c'est déclaré comme une limite.

**Seuils des paliers (D4)** : le temps passé dans chaque palier est rapporté en priorité 2 (1 et 2 Mbit/s). Aucune règle de changement n'est prévue dans S6 ; une règle sera écrite avant toute modification.

**Autres choix tranchés par la mesure** : avance de la bascule 360p/480p (D11), chiffrement du disque de l'Edge (D9), coût du mTLS, confirmation de k3s sur VM (D6), tailles de modèle et WER (S6-4). Chacun reçoit sa règle, avec la liste de contrôle ci-dessus, **dans sa propre PR, avant sa campagne**. Le chiffrement attendait la décision sur l'emplacement de la clé (D10) : clé dans le TPM, validée par Luciano le 2026-12-25, règle dans la section « Banc du chiffrement du disque de l'Edge » (#59).

### 12. À valider ou à préparer avant la première campagne

| Point | État |
|---|---|
| P4 (Edge surchargé) ajouté aux perturbations de D10 | **Validé par Luciano le 2026-12-23** (#173) |
| Précision de « résultat utile » pour les sous-titres (WER par boucle complète, point 6) | **Validé par Luciano le 2026-12-23** (#173) |
| `PUT …/fin` jamais envoyé par l'Edge | Ajouté par B après le mTLS (décision de Luciano, 2026-12-23) ; sans effet sur les mesures grâce à l'exclusion du dernier bloc (point 6) |
| Fichiers de la caméra préparés, empreintes dans `experiments/videos.md` | À faire (S6-1) |
| Script d'essai et d'analyse | S6-1 (Luciano) |
| Vrai processeur des VM, pour l'énergie (#157) | Relevé dans le Codespace à chaque essai (`lscpu`, point 1) |
| Répétition complète dans un Codespace (#207) : durée du déploiement, épinglage possible, Cloud en 4 Go, taille d'un dossier d'essai, arrêt pour inactivité | À faire avant le premier essai mesuré ; ses chiffres ne sont pas comptés |
| Reprise d'une campagne entre sessions dans le script (point 13) | À faire (S6-1) |

### 13. Campagne en sessions de 4 à 5 h (ajouté le 2026-12-23, avant toute mesure, #207)

Une **session** est un Codespace de 4 cœurs ouvert par un membre du groupe pour 4 à 5 h. Estimation à partir du budget du point 4, pas une mesure : la priorité 1 et la priorité 1 bis demandent environ 37 h de machines, 69 h au pire. Une session perd environ 30 min de déploiement et la fin qui ne peut plus contenir un essai : il reste 3,5 à 4 h utiles. Il faut donc environ **10 à 11 sessions**, jusqu'à 18 à 20 au pire. Le quota gratuit d'un compte personnel est de 120 heures-cœurs par mois (documentation de GitHub sur la facturation de Codespaces, non rouverte ici), soit 30 h en 4 cœurs : il faut les comptes de 2 membres, 3 au pire.

1. **Ordre inchangé** : le tableau du point 5, puis la priorité 1 bis. Une session reprend au premier essai du plan qui n'a pas encore de dossier terminé et valide. Aucun essai n'est sauté, avancé ou retiré pour gagner du temps.
2. **L'état de la campagne, ce sont les dossiers d'essais** : un essai est fait quand son dossier porte `TERMINE` et pas `INVALIDE`. Au démarrage d'une session, un dossier qui n'a ni l'un ni l'autre vient d'un essai coupé ; il est marqué `INVALIDE` avec la raison « interrompu ». Il n'y a pas de fichier d'état à part, qui pourrait diverger des dossiers.
3. **Essais invalides** : relancés juste après leur bloc (point 9). Si le bloc s'est fini avec une session, ils sont relancés au début de la suivante, avant le bloc suivant.
4. **Fin de session** : le script reçoit l'heure de fin de la session et ne lance aucun essai qui pourrait la dépasser : 75 min (pire cas du point 4), plus la remise à zéro, plus 10 min d'export. **Remise à zéro comptée depuis le 2026-12-24** (décision de Luciano, #240) : 10 min par défaut, remplacées par la plus longue remise à zéro relevée à la répétition (T6, #222), soit une marge de 95 min tant qu'elle n'est pas relevée. Un essai n'est jamais coupé volontairement.
5. **Début de session** : Codespace neuf, puis Terraform et `site.yml` depuis **le commit de la campagne**. Une session qui ne déploie pas ce commit ne mesure pas. Changer le code des services ou du déploiement en cours de campagne la recommence de zéro ; changer seulement l'analyse ou la documentation, non. *Précisé le 2026-12-24* (#230) : « l'analyse ou la documentation », ce sont les fichiers sous `docs/`, `experiments/analyseur/`, `experiments/runs/`, `spikes/` et `tests/`, et tout fichier `.md` ; le script d'essai (`experiments/essai/`) compte comme du code mesuré. Le script refuse aussi de démarrer une session si l'épinglage des VM diffère de celui de la campagne. Les vérifications du point 9 (empreintes des vidéos, chrony) sont faites avant le premier essai. Pas d'essai de chauffe en plus : chaque essai commence déjà par sa remise à zéro et 5 min de chauffe.
6. **Hôte enregistré** dans `session.json` (point 10), sans nom de compte réel. Le nom du Codespace n'y figure pas non plus, car il contient celui du compte (#230).
7. **Données sorties après chaque essai** : le disque disparaît avec le Codespace. Chaque dossier est poussé sur une branche de la campagne dès qu'il porte `TERMINE` ou `INVALIDE`, puis versé dans `main` par une PR à la fin de la campagne. Le Codespace est supprimé à la fin de la session : le stockage gratuit (15 Go-mois, même source) ne permet pas d'en garder un de 32 Go. La taille d'un dossier est mesurée à la répétition ; si Git ne convient pas, un autre stockage est choisi avant le premier essai mesuré.
8. **Arrêt pour inactivité** : délai réglé au maximum que permet GitHub (240 min, même source). La répétition vérifie qu'un essai en cours suffit à garder le Codespace allumé. Sinon, l'essai est coupé et la règle 2 s'applique.
9. **Effet de session, contrôlé et rapporté** (rien n'est retiré pour ses résultats) :
   - le p50 de latence 360p du régime nominal de chaque essai est tracé par session et par modèle de processeur de l'hôte ;
   - les différences entre modes sont recalculées sans le premier essai de chaque session, puis sur les seuls blocs faits sur un même modèle de processeur. Si une conclusion change, elle est rapportée comme fragile ;
   - un bloc (9 essais, 6 à 7 h) s'étend sur au moins deux sessions, donc parfois sur deux hôtes. L'ordre alterné et le bootstrap par bloc limitent cet effet sans l'annuler : c'est déclaré.
10. **Arrêt après deux échecs du même essai** (ajouté le 2026-12-24, décision de Luciano, #230, #240) : si le même essai est invalide deux fois dans une session, la session s'arrête. C'est alors l'expérience qui échoue : la cause est examinée et notée dans le cahier d'essais avant de reprendre. Aucun essai n'est sauté, et l'ordre ne change pas. Le protocole ne fixait jusque-là aucune limite au nombre de relances.

## Test de charge du Cloud à deux flux (T5, #221, écrit le 2026-12-23, avant toute mesure)

**Pourquoi.** Avec un seul Edge mesuré (#207), la campagne de S6 ne dit plus ce que fait le Cloud quand deux flux arrivent, ce qui sera le cas à la démo dès 3 machines. Ce test répond à deux questions :
- **A** : la file de retranscription (large-v3-turbo, un seul processus, D12) tient-elle deux flux sur la VM du Cloud ?
- **B** : quand le worker sature le processeur, la réception de la vidéo est-elle ralentie ?

**Prévision, écrite avant de mesurer** (calcul à partir de mesures, pas une mesure) : S0-1 ter a mesuré environ 52 s de retranscription pour un bloc de 30 s sur un Codespace de 2 vCPU (D12). Si la VM du Cloud se comporte pareil, la file ne tient **même pas un seul flux**, et la question A n'a presque aucune chance de répondre « oui ». La question B est donc la plus informative. On garde quand même A, parce que la prévision vient d'une autre machine et d'un autre contexte d'exécution.

**Machines et charge**
- Mêmes machines que la campagne (point 1 des essais de S6), dans une session Codespace, avec le commit et l'épinglage de la campagne.
- **Injecteur** (écrit par C) sur la VM `edge-a`, services de l'Edge arrêtés. Il garde ainsi le même chemin réseau, le même certificat (mTLS) et la même horloge (chrony) que l'Edge. Aucune perturbation réseau n'est appliquée.
- **Contenu** : les sorties d'un vrai Edge en mode EF, enregistrées une fois pour C1 et pour C6 (`video.json`, segments 360p et 480p, blocs Opus, brouillons de sous-titres). Leurs empreintes sont enregistrées. L'injecteur les rejoue en boucle et continue la numérotation d'une boucle à l'autre.
- **Rythme par flux**, comme un Edge en régime nominal : le segment n part à `t0 + 6 (n + 1)` s, le bloc k à `t0 + 30 (k + 1)` s, dans l'ordre d'envoi du contrat (vidéo, sous-titres, 360p, audio, 480p). Les envois ne s'attendent pas entre eux : un Cloud lent ne décale pas le calendrier.
- **Deux configurations** :
  - **1F** : un flux, C1 ;
  - **2F** : deux flux simultanés, C1 et C6, deux vidéos distinctes du même nœud `edge-a`. La charge du Cloud ne dépend pas du nœud. Le cas « deux nœuds » est couvert par les répétitions de la démo (T4).

**Phases d'un essai** : remise à zéro du Cloud, comme le pilote k3s de la campagne ; chauffe de 5 min, exclue ; **charge mesurée de 20 min** ; 5 min de plus pour les derniers envois en vol. Pas de vidange : les pertes et la reprise sont mesurées par la campagne, pas ici.

**Répétitions et ordre** : 5 paires 1F / 2F. L'ordre dans chaque paire est tiré ici, avant toute mesure (Python `random.Random(202612233)`, une permutation par paire) :

| Paire | Ordre |
|---|---|
| 1 | 2F → 1F |
| 2 | 2F → 1F |
| 3 | 2F → 1F |
| 4 | 1F → 2F |
| 5 | 2F → 1F |

**Budget**, estimé et non mesuré : environ 35 min par essai, remise à zéro comprise, soit environ 6 h pour les 10 essais, c'est-à-dire 2 sessions. Le test passe après la priorité 1 et la priorité 1 bis. Sinon, il va dans les perspectives du rapport (décision de Luciano du 2026-12-23).

**Grandeurs**, sur les 20 min de charge, calculées a posteriori :

| Grandeur | Calcul | Source |
|---|---|---|
| Débit de retranscription D | Travaux `retranscription` dont `fini` tombe dans la charge, divisé par 20 min (blocs par minute). On rapporte aussi la médiane de `fini − pris` | Table `travaux` |
| Pente de la file | Nombre de travaux `retranscription` en attente à chaque seconde, reconstruit depuis `cree` et `pris` ; pente par moindres carrés sur la charge, en blocs par minute | Table `travaux` |
| Durée d'un envoi de segment | Fin − début de l'appel `PUT` du segment, mesurés par l'injecteur sur la même horloge. Médiane, p95, p99, pour le 360p et le 480p de C1 | Journal de l'injecteur |
| Délai d'inscription | `recu` (Cloud) − début de l'appel (Edge). Rapporté avec l'incertitude d'horloge (point 6 des essais de S6) | PostgreSQL, injecteur |
| CPU et mémoire | Comme au point 6 des essais de S6, par conteneur du Cloud (API, worker, PostgreSQL, Nginx) et pour la machine. On signale aussi tout arrêt faute de mémoire | cAdvisor, node_exporter, k3s |

**Règles de décision**
- **A, la file tient-elle deux flux ?** Elle est stable si l'intervalle à 95 % de la pente en 2F (bootstrap par essai, 10 000 tirages, graine fixe) contient 0 ou est négatif. Sinon, elle est instable.
  - Si elle est instable, c'est rapporté comme un résultat. On donne la pente mesurée et la capacité qu'il faudrait : 2 vCPU × (blocs arrivés par minute / D), une extrapolation linéaire déclarée comme telle. À la démo à deux Edge, le retard croissant des sous-titres finals est affiché et expliqué (D12).
  - Le modèle du Cloud ne change pas, car D7 est tranché par le WER, pas par ce test.
  - Le même calcul est rapporté pour 1F.
- **B, la vidéo est-elle protégée ?** On compare le p95 de la durée d'envoi d'un segment 360p de C1 en 2F et en 1F. La différence est calculée par bootstrap par paire, sur les mêmes paires. Marge de non-dégradation : max(1 s ; 10 % de la valeur en 1F), la même qu'au point 11 des essais de S6.
  - **L'intervalle de la différence est sous la marge** : la saturation du worker ne retarde pas la vidéo, et rien ne change.
  - **L'intervalle est au-dessus de la marge** : la vidéo est dégradée. Un débat est ouvert dans le journal pour limiter le CPU du worker (`resources.limits.cpu` sous k3s) ou baisser sa priorité (`nice`), et Luciano décide. La correction retenue est vérifiée par une nouvelle série 2F de 5 essais avant la démo. La campagne de S6, à un seul flux, n'est pas refaite, et l'écart de configuration est déclaré.
  - **L'intervalle contient la marge** : résultat non concluant. Rien ne change, et c'est rapporté.
  - Le 480p est rapporté à côté, sans décider.
- **Mémoire** : un arrêt faute de mémoire d'un conteneur du Cloud en 2F est rapporté. Il conduit à recommander un Cloud de 6 Go pour la démo à deux Edge, si les machines fournies le permettent (#58).

**Liste de contrôle** (section « Liste de contrôle d'une règle de décision ») :
- tolérance chiffrée : pente comparée à 0, marge max(1 s ; 10 %) ;
- nombre de passages : 5 paires, résumé par bootstrap ;
- version des références : sans objet, aucun WER n'est calculé ici ;
- vidéos regardées : C1 décide, C6 est rapportée en 2F ;
- cas non concluant : prévu pour B. Pour A, il n'y en a pas : un intervalle qui contient 0 compte comme stable.

**Validité d'un essai** : les règles du point 9 des essais de S6 s'appliquent quand elles ont un sens. S'y ajoute un cas : un essai est **invalide** si un envoi part avec plus de 1 s de retard sur le calendrier de l'injecteur, parce que la charge n'est alors plus celle prévue. Les essais invalides sont relancés après leur paire.

**Dossier d'un essai** : `experiments/runs/<AAAAMMJJ>T<hhmmss>Z_charge-<1F|2F>_p<paire>/`, avec les fichiers du point 10 qui ont un sens, plus le journal de l'injecteur et les empreintes du contenu rejoué.

## Banc du chiffrement du disque de l'Edge (D9, #59, écrit le 2026-12-24, avant toute mesure)

**Pourquoi.** D9 chiffre les seuls volumes sensibles de l'Edge (originaux, buffer) si le coût est acceptable, et la clé est scellée dans le TPM de la machine (journal, D9, validé par Luciano le 2026-12-25). Le banc dit si le chiffrement dégrade le service de l'Edge, en régime nominal et quand le buffer se vide après une coupure. Où que soit la clé, le coût de LUKS est le même : le banc ne dépend donc pas de la présence d'un vTPM.

**Machines.** Celles de la campagne (point 1 des essais de S6), dans une session Codespace, avec le commit et l'épinglage de la campagne. La VM `edge-a` reçoit **deux disques virtuels identiques**, de même taille et de même format, sur le même disque de l'hôte : l'un en clair, l'autre en LUKS2 (`aes-xts-plain64`, clé de 512 bits, réglages par défaut de `cryptsetup`). Chaque essai place les volumes de l'Edge sur l'un ou l'autre. On évite ainsi un redéploiement entre deux essais, et les deux configurations ne diffèrent que par le chiffrement.

**Configuration** : mode EF, vidéo C1, perturbation P1 (coupure totale de 2 min, point 3), qui fait remplir puis vider le buffer.

**Phases d'un essai** : remise à zéro (comme le pilote k3s) ; chauffe de 5 min, exclue ; nominal de 10 min ; coupure de 2 min ; récupération jusqu'à la reprise (définitions), 15 min au plus. Pas de retour ni de vidange : la campagne les mesure déjà.

**Répétitions et ordre** : 5 paires CLAIR / LUKS. L'ordre dans chaque paire est tiré ici, avant toute mesure (Python `random.Random(202612241)`, une permutation par paire) :

| Paire | Ordre |
|---|---|
| 1 | LUKS → CLAIR |
| 2 | CLAIR → LUKS |
| 3 | CLAIR → LUKS |
| 4 | CLAIR → LUKS |
| 5 | LUKS → CLAIR |

**Budget**, estimé et non mesuré : environ 45 min par essai, remise à zéro comprise, soit environ 7 h 30 pour les 10 essais, c'est-à-dire 2 sessions. Le banc est de priorité 3 (comparaisons) : il passe après la priorité 1, la priorité 1 bis et le test de charge (T5). Sinon, il va dans les perspectives du rapport, et le chiffrement n'est pas activé à la démo, ce qui est déclaré.

**Grandeurs**, sur `edge-a`, calculées comme au point 6 des essais de S6 :

| Grandeur | Phases | Rôle |
|---|---|---|
| p95 de la latence 360p | Nominal ; récupération | Décide |
| Temps de reprise | Après la coupure | Décide |
| CPU de la machine (cœurs occupés, moyenne) et part d'attente du disque (`iowait`) | Nominal ; récupération | Rapporté |
| Énergie de l'essai (méthode SCI, `energie.py`) | Essai entier, chauffe exclue | Rapporté |
| Débit du disque (octets lus et écrits par seconde) | Nominal ; récupération | Rapporté |
| `cryptsetup benchmark` (aes-xts, 512 bits) et présence du jeu d'instructions `aes` dans la VM | Une fois par session, dans `session.json` | Contexte |

**Règle de décision.** Pour chaque grandeur qui décide, on calcule la différence LUKS − CLAIR par bootstrap par paire (10 000 tirages, graine fixe), avec un intervalle à 95 %. Marges de non-dégradation, fixées ici :
- latence 360p : max(1 s ; 10 % de la valeur en clair), la même qu'au point 11 des essais de S6 ;
- temps de reprise : max(10 s ; 10 % de la valeur en clair). La reprise se mesure à la seconde près et dépend du vidage du buffer : une marge de 1 s serait sous son bruit.

Décision :
- **Les trois intervalles (latence nominale, latence en récupération, reprise) sont entièrement sous leur marge** : chiffrement **activé** par défaut sur les machines qui ont un TPM.
- **Au moins un intervalle est entièrement au-dessus de sa marge** : chiffrement **désactivé** par défaut. L'option reste documentée, et le risque résiduel (vol du disque) est déclaré dans le modèle de menace.
- **Cas non concluant** (au moins un intervalle contient sa marge, aucun n'est au-dessus) : chiffrement **activé**, et le résultat est rapporté comme non concluant. Le cas penche vers la sécurité, selon le choix de Luciano pour D9 (« pour la sécurité, on ne lésine pas »).
- Le CPU, l'énergie et le débit du disque sont rapportés avec leurs intervalles, sans décider : ils donnent le prix du chiffrement, la décision porte sur le service.
- Dans tous les cas, **sans TPM sur les machines de la démo**, le chiffrement n'y est pas activé (journal, D9).

**Liste de contrôle** (section « Liste de contrôle d'une règle de décision ») :
- tolérance chiffrée : max(1 s ; 10 %) pour la latence, max(10 s ; 10 %) pour la reprise ;
- nombre de passages : 5 paires, résumé par bootstrap par paire ;
- version des références : sans objet, aucun WER n'est calculé ici ;
- vidéos regardées : C1 seule, comme toute la campagne depuis #207 ; c'est déclaré ;
- cas non concluant : prévu, chiffrement activé.

**Validité d'un essai** : les règles du point 9 des essais de S6 s'appliquent. S'y ajoute un cas : si la VM `edge-a` n'a pas le jeu d'instructions `aes` (relevé dans `session.json`), la session ne démarre pas. Sans lui, le chiffrement serait calculé en logiciel et son coût n'aurait rien à voir avec celui d'une machine réelle.

**Dossier d'un essai** : `experiments/runs/<AAAAMMJJ>T<hhmmss>Z_chiffrement-<CLAIR|LUKS>_p<paire>/`, avec les fichiers du point 10, plus `cryptsetup status` du disque chiffré pour les essais LUKS.

**À préparer avant le banc** (ne bloque pas la campagne) :
- **A, déploiement** : second disque de `edge-a` et vTPM dans Terraform (`swtpm` sur l'hôte, à vérifier dans le Codespace à la répétition T6) ; rôle Ansible qui crée le disque LUKS2, scelle la clé dans le TPM et le monte ; emplacement des volumes de l'Edge choisi par essai.
- **B, script et analyse** : option `chiffrement` (CLAIR ou LUKS) dans le plan d'un essai et dans `plan.json` ; phases de ce banc ; différences et intervalles ci-dessus dans l'analyseur.

## Menaces sur la validité

Variabilité des VM ; un seul Edge et une seule vidéo mesurés (#207) ; VM imbriquées dans un Codespace aux cœurs partagés entre l'Edge et le Cloud ; hôte qui peut changer d'une session à l'autre ; écart d'horloge ; seulement 5 essais par configuration pour le bootstrap ; file de retranscription du Cloud peut-être instable (percentiles des sous-titres dépendants de la durée de l'essai) ; `tc` sur une VM n'est pas un vrai WAN ; coût de l'observation elle-même (mesuré une fois avec et sans monitoring) ; énergie estimée et non mesurée (sauf accès à l'hyperviseur).
