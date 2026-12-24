# VidP-Edge — Rapport technique

> **État : squelette (2026-12-24, #38).** Les sections 2 à 7 décrivent ce qui est décidé et construit ; elles renvoient au journal (`docs/JOURNAL.md`) et au protocole (`docs/PROTOCOLE.md`), qui font foi. Les sections de résultats (8 et 9) sont **vides à dessein** : aucun chiffre n'y entre avant d'avoir été mesuré selon une règle écrite à l'avance, puis calculé par l'analyseur à partir des données brutes versionnées. Une estimation reste marquée comme telle.

Projet 1 de l'énoncé du cours Cloud Computing (ENSPY 2026/2027, version 4 de l'énoncé, `docs/enonce/`).

## Sommaire

1. Introduction et périmètre
2. Architecture Edge–Cloud
3. Résilience et mode déconnecté
4. Déploiement reproductible
5. Sécurité et modèle de menace
6. Observabilité
7. Protocole de mesure
8. Résultats
9. Énergie et efficacité réseau
10. Limites et risques résiduels
11. Perspectives
12. Annexes : données brutes et reproduction

---

## 1. Introduction et périmètre

*À rédiger en dernier (une demi-page).* Points à couvrir :
- la chaîne de l'énoncé : caméra ou fichiers → détection locale → buffer de l'Edge → WAN → agrégation au Cloud → page web publique ;
- la décision locale : traiter sur l'Edge, envoyer les métadonnées et les seuls extraits utiles (360p, 480p, sous-titres) ;
- l'hypothèse de pire cas (journal, D12) : VM de 2 vCPU et 4 Go, pas d'Internet à la démo, réseau bridé par `tc` ;
- ce que le rapport démontre par la mesure, et ce qu'il ne fait que décrire.

## 2. Architecture Edge–Cloud

Sources : `docs/ARCHITECTURE.md`, journal D1, D2, D3, D5, D7, D11 et S1-a.

### 2.1 Rôles et machines

Trois rôles, qui sont des groupes Ansible : **Edge** (capte, analyse, garde l'original, envoie), **Cloud** (reçoit, stocke, retranscrit, publie), **Observation** (métriques, journaux, référence de temps). Avec moins de machines, l'observation rejoint le Cloud, sans changer le code (D2). La démo s'adapte aux machines fournies : deux Edge dès 3 machines.

*Figure 1 : schéma de l'architecture (repris de `docs/ARCHITECTURE.md`, à redessiner).*

### 2.2 Parcours d'un événement

- **Source** : caméra simulée (MediaMTX, RTSP par TCP), qui rediffuse une vidéo en boucle à vitesse réelle (S1-a).
- **Edge** :
  - un seul ffmpeg, trois sorties : segments HLS de 6 s en 360p et 480p, audio 16 kHz mono en blocs de 30 s (D1, S1-a) ;
  - brouillon de sous-titres par faster-whisper `small` en int8, avec VAD Silero et un budget de 15 s par bloc (D7) ;
  - buffer sur fichiers et SQLite, avec une priorité d'envoi : métadonnées, puis 360p, puis 480p (D1, D4).
- **WAN** : HTTP à l'initiative de l'Edge, en mTLS, avec un identifiant unique par envoi (nœud, vidéo, segment, variante) ; un élément ne quitte le buffer qu'après confirmation (D3).
- **Cloud** : Nginx, FastAPI, PostgreSQL (métadonnées, idempotence, file de travaux) ; retranscription de tous les blocs par `large-v3-turbo` dans un worker, en file d'attente, avec le retard affiché (D7, D11, D12) ; page web servie par le serveur, avec hls.js.

Chaque étape écrit un horodatage UTC à la milliseconde (D8), ce qui permet de découper le retard (section 8.3).

### 2.3 Trois modes de fonctionnement

| Mode | Ce que fait l'Edge | Ce qui traverse le WAN |
|---|---|---|
| Cloud-only (CO, référence) | Découpe l'original et l'envoie | L'original ; le Cloud produit 360p et sous-titres |
| Edge-first (EF) | Tout le traitement | Métadonnées, 360p, 480p, audio Opus, brouillons |
| Hybride adaptatif (HY) | Selon la politique (D5) | Variable : paliers, déport du Whisper de l'Edge vers le Cloud |

La politique adaptative (D5) suit des règles lisibles, par flux, avec hystérésis. Ses signaux : autonomie du buffer, retard de traitement, confiance de Whisper. *Un tableau des règles est à reprendre de `edge/politique.py`.*

### 2.4 Choix et options écartées

*Un tableau court, une ligne par débat (D1 à D12), avec l'option retenue, l'option écartée principale et la raison, d'après le résumé de CLAUDE.md et le journal.* Les choix tranchés par la mesure renvoient à leur résultat (section 8).

## 3. Résilience et mode déconnecté

Sources : journal D3, D4, D12 ; résultats en 8.2.

- **File locale** : buffer à plafond sur un volume dédié ; écriture dans un fichier `.tmp`, puis renommage, puis inscription dans SQLite ; vérification au redémarrage (D4).
- **Déduplication** : identifiant unique par envoi ; le Cloud enregistre une seule fois chaque identifiant (D3, D11).
- **Reprise contrôlée** : backoff exponentiel, nombre d'envois simultanés limité, priorité métadonnées → 360p → 480p (D3, D4).
- **Paliers de dégradation** : quand le buffer se remplit, l'Edge n'envoie plus que les métadonnées et le 360p (palier 1, buffer à environ 50 %), puis que les métadonnées (palier 2, environ 80 %). Il rattrape le reste depuis l'original après la crise : rien n'est jeté (D4).
- **Ce que la mesure doit prouver** : pertes nulles, backlog borné, temps de reprise, sur la coupure de 2 min et les débits de 5 et 10 Mbit/s (section 8.2).

## 4. Déploiement reproductible

Sources : journal D6, D12 ; `deploy/` ; README, section « Redéploiement ».

- **Orchestration** : k3s en un seul cluster, avec le serveur au Cloud et un agent par Edge. Le banc S2-6 a retenu k3s face à KubeEdge, en priorité sur le coût au repos. Le trafic applicatif passe par l'adresse du nœud Cloud et Nginx, pas par le réseau des pods (D6).
- **Ansible** : un seul `site.yml`, pour un inventaire de 2, 3 ou 4 machines, sans changer le code (D2, S5-4).
- **Terraform** : nos VM de test (KVM et libvirt), dans la CI et dans un Codespace (D12, #190, #226).
- **Images** : construites par GitHub Actions et publiées sur GHCR. Chacune est analysée (Trivy, SBOM), signée (cosign sans clé) et désignée par son empreinte (D6, D9).
- **Sans Internet** : images copiées par skopeo et paquets en `.deb`, depuis un cache rempli à l'avance (#237).
- **Redéploiement chronométré** : `deploy/redeployer.py` mesure trois durées, de la création des VM jusqu'au premier segment accepté de chaque Edge (#239). *Le chiffre du rapport viendra d'une répétition (S7-2), pas de la CI.*
- **Test par un tiers** : un membre qui n'a pas écrit le déploiement suit seulement le README, sur une machine vierge (S5-5, #33). *Résultat à reporter.*

## 5. Sécurité et modèle de menace

Sources : journal D9 ; `deploy/pki/`, `deploy/ansible/`.

**Actifs** : vidéos et transcriptions (données sensibles), intégrité des résultats, secrets, intégrité des mesures.

| Menace | Exemple | Parade | Vérifiée par |
|---|---|---|---|
| Écoute sur le WAN | Interception Edge → Cloud | mTLS | *test e2e, à citer* |
| Faux Edge | Une machine se fait passer pour un Edge | Un certificat par Edge (notre CA) ; le nœud nommé dans l'identifiant doit être celui du certificat | *test, à citer* |
| Edge compromis | Vol ou piratage d'un Edge | Révocation du certificat (CRL lue par Nginx, #178) ; chiffrement du disque, selon le banc (8.7) | *test de révocation, à citer* |
| Image piégée | Image modifiée entre construction et déploiement | Signature cosign vérifiée avant le lancement, image désignée par son empreinte | *CI, à citer* |
| Abus de la page publique | Requêtes massives | Lecture seule, limitation des requêtes, pare-feu | *à citer* |
| Conteneur détourné | Faille dans ffmpeg ou Whisper | Non-root, système de fichiers en lecture seule, droits noyau retirés ; `tc` et eBPF isolés | *à citer ; partie Edge : #30* |

- **Secrets** : Ansible Vault, montés comme fichiers au démarrage ; jamais dans les images ni en clair dans le dépôt.
- **Chiffrement du disque de l'Edge** : clé scellée dans le TPM, Clevis et Tang écartés (#59, D9, proposé le 2026-12-24) ; activation selon le banc (8.7).
- **Risques résiduels** : section 10.

## 6. Observabilité

Sources : journal D8 ; `observability/`.

- **Métriques** : Prometheus en mode agent sur chaque Edge, serveur sur l'observation ; node_exporter, cAdvisor, métriques applicatives, eBPF (octets par destination).
- **Journaux** : JSON sur la sortie standard, chacun avec l'identifiant de l'événement ; Fluent Bit sur chaque nœud, Loki sur l'observation.
- **Traces** : horodatages maison par étape (capture, `produit` sur l'Edge, `recu` au Cloud), reliés aux journaux par l'identifiant.
- **Horloges** : chrony, avec l'observation pour référence ; l'écart résiduel est mesuré et reporté comme incertitude sur les grandeurs qui mêlent deux horloges.
- **Tableaux de bord** : Grafana sur l'observation (retard par flux, buffer, palier, octets WAN, énergie estimée en direct).
- *Figure 2 : capture du tableau de bord pendant une coupure (à faire à la répétition de la démo).*

## 7. Protocole de mesure

Source : `docs/PROTOCOLE.md`. Les définitions et les règles de décision ont été écrites **avant** toute mesure (D10).

- **Définitions** : événement, résultat utile, latence, pertes, backlog, temps de reprise, volume évité, énergie par résultat utile (PROTOCOLE, « Définitions »).
- **Machines** : 3 VM KVM dans un GitHub Codespace (4 cœurs, 16 Go) ; seules `edge-a` (2 vCPU, 4 Go) et `cloud` (2 vCPU, 4 Go) sont mesurées. Une petite VM d'observation (1 vCPU, 1,5 Go) complète. Les VM sont épinglées sur les cœurs selon `lscpu` (point 1, #207).
- **Vidéo** : C1, en boucle à vitesse réelle.
- **Phases d'un essai** : chauffe, exclue ; nominal ; perturbation ; récupération ; retour ; vidange (point 4).
- **Répétitions** : au moins 5, dans un ordre alterné tiré à l'avance ; intervalles par bootstrap par essai (D10, points 5 et 8).
- **Validité** : les essais invalides sont relancés, jamais retirés pour leur résultat (point 9).
- **Sessions** : la campagne se fait en sessions de 4 à 5 h et reprend d'une session à l'autre (point 13).
- **SLO** : fixés après le régime nominal, puis figés avant les perturbations (point 7).
- **Menaces sur la validité** : reprises de PROTOCOLE, « Menaces sur la validité ».

## 8. Résultats

> **Aucun chiffre avant la mesure.** Chaque sous-section donne la règle qui décide, la commande qui produit les chiffres et l'emplacement des données brutes. Les résultats y seront collés tels que l'analyseur les sort, avec leurs intervalles.

### 8.1 Régime nominal et SLO

- Règle : PROTOCOLE, point 7.
- Commande : `python -m experiments.analyseur nominal`.
- *Résultat : à venir (SLO figés, avec la date).*

### 8.2 Scénarios obligatoires

Configurations : CO, EF et HY × coupure de 2 min (P1), 10 Mbit/s (P2), 5 Mbit/s (P3), 5 répétitions.

- Commande : `python -m experiments.analyseur complet --slo-segment …`.
- Tableaux à remplir, par configuration :
  - latence p50, p95 et p99, de l'événement au résultat (p99 : voir la limite du point 8) ;
  - octets WAN et volume évité par rapport à CO ;
  - pertes, backlog maximal et temps de reprise ;
  - WSS, CPU et énergie par résultat utile.
- *Résultat : à venir.*

### 8.3 Décomposition du retard

- Règle : PROTOCOLE, point 6 (part de l'Edge, attente et WAN, part du Cloud).
- *Résultat : à venir.*

### 8.4 Politique adaptative (D5) et Edge surchargé (P4)

- Règle : PROTOCOLE, point 11.
- *Résultat : à venir.*

### 8.5 Taille du modèle de l'Edge et effet du VAD (S6-4)

- Règle : `spikes/s6-4-modeles-vad/README.md`, validée par Luciano le 2026-12-23.
- *Résultat : à venir.*

### 8.6 Le Cloud à deux flux (T5)

- Règle : PROTOCOLE, « Test de charge du Cloud à deux flux ». Prévision écrite avant la mesure : la file ne tient même pas un flux.
- *Résultat : à venir, ou perspective si le temps manque.*

### 8.7 Chiffrement du disque de l'Edge (D9)

- Règle : PROTOCOLE, « Banc du chiffrement du disque de l'Edge ».
- *Résultat : à venir, ou perspective si le temps manque.*

### 8.8 Redéploiement chronométré

- Source : dossier `…_redeploiement` d'une répétition (S7-2).
- *Résultat : à venir.*

### 8.9 Résultats des spikes déjà mesurés

*À reprendre du journal, chacun avec sa date et sa machine (Codespace de 2 vCPU, hors campagne) :*
- WER du modèle du Cloud sur C1 et C6 (S0-1 ter) ;
- banc des orchestrateurs (S2-6) ;
- mémoire du Cloud en 4 Go (S3-0, à confirmer sur VM, #58).

## 9. Énergie et efficacité réseau

- **Méthode** : SCI (ISO/IEC 21031:2024), avec E estimée par les coefficients de Cloud Carbon Footprint et Boavizta (`energie.py`), et R le nombre de résultats utiles. Edge et Cloud ; l'observation est exclue (PROTOCOLE, « Définitions »).
- **Ce qui est une estimation** : l'énergie n'est pas mesurée au wattmètre. Elle est calculée à partir du CPU mesuré et de coefficients publiés, et cela doit être dit à chaque chiffre.
- **Efficacité réseau** : volume évité (EF et HY face à CO), octets de l'observation comptés à part.
- **Bonus** : une réduction d'énergie n'est présentée que si le p99, la fiabilité et la qualité ne sont pas dégradés (énoncé).
- *Résultats : à venir.*

## 10. Limites et risques résiduels

*Liste de départ, à compléter avec les résultats :*
- un seul Edge et une seule vidéo (C1) mesurés ; le cas à deux Edge n'est que répété (#207) ;
- VM imbriquées dans un Codespace, aux cœurs partagés entre l'Edge et le Cloud ; l'hôte peut changer d'une session à l'autre ;
- énergie estimée, pas mesurée ;
- p99 peu fiable avec environ 500 segments par configuration (point 8) ;
- incertitude des horloges sur les grandeurs qui en mêlent deux ;
- file de retranscription du Cloud probablement plus lente que l'arrivée des blocs sur 2 vCPU (prévision de T5) ;
- vol de la machine Edge entière : non couvert par le chiffrement du disque (D9) ;
- virtualisation imbriquée et vTPM dans Codespaces : à vérifier à la répétition (T6) ;
- noms propres mal transcrits (D7).

## 11. Perspectives

- Blocs à deux langues (#48), s'il ne reste pas de temps pour les mesurer.
- Test de charge (T5) et banc du chiffrement, s'ils ne sont pas faits.
- *À compléter.*

## 12. Annexes : données brutes et reproduction

- **Données brutes** : `experiments/runs/<essai>/`, un dossier par essai, avec le plan, la version du code, la session, la configuration, les mesures et `TERMINE` ou `INVALIDE` (PROTOCOLE, point 10).
- **Code de chaque essai** : commit inscrit dans `version.json`.
- **Commandes** : `python -m experiments.essai campagne --priorite 1`, `python -m experiments.analyseur …`, `deploy/redeployer.py`.
- **Cahier d'essais** : `cahier.md` de chaque session (S6-3).
