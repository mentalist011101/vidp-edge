# Journal de suivi — Projet VidP-Edge

Projet Cloud (Djob Mvondo), projet 1 : pipeline vidéo adaptatif Edge–Cloud.
Sources : `projet/Projet_Cloud_Edge_dark_v4.pdf`, `projet/Projet Cloud (2).pdf` (ancienne version), notes orales de Luciano, cours du dépôt `cloud_course_resources`.

Méthode : chaque choix structurant passe par un débat (options, arguments pour/contre, décision, raison). Rien n'est « décidé » tant que ce n'est pas écrit dans la section 5. Les notions sont expliquées au fil des débats. Exigences de Luciano : ne pas se contenter de la solution que tout le monde fera ; réfléchir aux cas limites ; regarder comment font les solutions existantes ; être robuste à la source des vidéos ; ne refuser une solution moderne éprouvée que si le gain de l'alternative est démontré par la mesure.

Dernière mise à jour : 2026-12-24 (emplacement de la clé du disque de l'Edge et règle du banc du chiffrement, #59). Précédente : 2026-12-24 (report des PR #209 à #239 et compléments du protocole, #240) ; 2026-12-23 (règle du test de charge du Cloud à deux flux, #221 ; campagne de S6 sur 2 VM mesurées dans Codespaces et reprise entre sessions, #207 ; chaîne des images de S5-3, #156 ; report des PR fusionnées les 22 et 23 décembre, #161 ; plan des essais de S6, #166 ; descripteur de fin, #171 ; mTLS, #176 ; révocation, #178 ; temps de reprise, #188 ; report des PR #175 à #202 et blocs à deux langues, #205). Précédente : 2026-12-22 (débat #58 tranché par la mesure S3-0 : option A, turbo dans un seul processus au Cloud de 4 Go). Avant : 2026-12-18 (report des PR fusionnées du 15 au 18 décembre ; décisions de Luciano du 2026-12-17 ; débat #58 préparé). Encore avant : 2026-12-17 (banc k3s S2-6 : k3s retenu selon la règle, confirmation sur VM à faire). Plus tôt : 2026-12-15 (répartition du travail entre quatre agents ; plan décalé). Séance 3 (2026-11-20) : toutes les décisions d'architecture prises ; D6 et le chiffrement de D9 tranchés par mesure ; D1 corrigé.

---

## 1. Ce que le projet demande

### 1.1 En une phrase
Des vidéos arrivent en flux sur des nœuds Edge aux ressources limitées ; on les analyse localement dans des conteneurs, on n'envoie au Cloud que les métadonnées et les extraits utiles, et le Cloud agrège, stocke et expose le tout sur une page web publique — le système devant rester utile quand le lien WAN se dégrade ou tombe.

### 1.2 Architecture actuelle (après D1 à D7)
```
 Edge A (site 1)                              Edge B (site 2)
 ┌─────────────────────────────────┐          ┌──────────────────┐
 │ source ─► ingestion (ffprobe,   │          │ idem             │
 │   normalisation, quarantaine)   │          │                  │
 │   ├ image ─► ffmpeg : 360p/480p,│          │                  │
 │   │   segments 6 s, image clé 2s│          │                  │
 │   └ son ──► 16 kHz mono, VAD    │          │                  │
 │       Silero, faster-whisper    │          │                  │
 │       (base ou small), blocs 30s│          │                  │
 │ politique adaptative (D5)       │          │                  │
 │ ─► buffer : fichiers + SQLite   │          │                  │
 │ ─► module d'envoi (HTTP,        │          │                  │
 │     backoff, envois limités)    │          │                  │
 │ originaux : volume à part       │          │                  │
 │ [orchestrateur : banc d'essai D6│          │                  │
 │  agents D8, sécurité D9]        │          │                  │
 └──────────────┬──────────────────┘          └────────┬─────────┘
                │        WAN bridé par tc              │
                └──────────────► Cloud ◄───────────────┘
            API de réception (idempotente) ─► stockage ─► web public
            traitement Cloud-only (même modèle que l'Edge) /
            flux déportés / retranscription (medium ou distil-large-v3-fr)
            [à décider : base de données et serveur web D11, sécurité D9]

 Observation (Prometheus, Grafana, eBPF, scripts de charge et de panne)
   reliée aux trois autres machines par un chemin non bridé
   [à décider : méthode énergie D8, protocole D10]

 Déploiement : Terraform + Ansible, rôles = groupes ; images construites
   par GitHub Actions, registre GitHub, modèles inclus ; orchestrateur
   choisi après banc d'essai (Compose, k3s, KubeEdge) ; signature D9
```

- Les deux Edge ne se connaissent pas et ne se synchronisent pas : chacun traite sa source, le Cloud rassemble.
- Style par événements à l'intérieur de l'Edge (traitement → buffer), requête/réponse sur le WAN (module d'envoi → Cloud).

### 1.3 Autour du pipeline
- **Déploiement automatisé** : Terraform (créer l'infrastructure) + Ansible (configurer et lancer), depuis une machine vierge.
- **Observabilité** : eBPF / Prometheus / Grafana ; CPU, mémoire, réseau de chaque machine.
- **Injection de pannes** : scripts de charge et de panne versionnés.
- **Sécurité** : identité des nœuds, secrets hors des images, moindre privilège, images vérifiées.

### 1.4 Scénarios obligatoires
| # | Scénario | Ce que ça implique |
|---|---|---|
| 1 | Baseline Cloud-only | L'Edge envoie la vidéo brute, tout le traitement se fait au Cloud |
| 2 | Edge-first | Tout le traitement sur l'Edge, seuls les résultats partent |
| 3 | Hybride adaptatif | Le système choisit dynamiquement selon l'état du WAN / de l'Edge (D5) |
| 4 | Coupure WAN de 2 min | Buffer, zéro perte, reprise mesurée |
| 5 | Débit limité à 5 ou 10 Mbit/s | Comportement sous contrainte réseau |

### 1.5 Mesures à remettre
- **Latence** : p50, p95, p99 de l'événement au résultat.
- **Réseau** : octets WAN envoyés et volume évité (par rapport au Cloud-only).
- **Résilience** : pertes, backlog, temps de reprise.
- **Ressources** : WSS, CPU, énergie par résultat utile.
- Bonus : réduire l'énergie sans dégrader le p99 ni le taux de résultats corrects.

### 1.6 Barème
Mesures et méthodologie 20 % · Déploiement reproductible 15 % · Architecture Edge–Cloud 15 % · Résilience et mode déconnecté 15 % · Sécurité 10 % · Énergie et efficacité réseau 10 % · Observabilité et diagnostic 10 % · Démonstration 5 %.

Lecture : la qualité du modèle d'IA n'est notée nulle part. La note porte sur l'infrastructure, la résilience et la mesure. Principe retenu : le travail bien fait passe avant la chasse au bonus énergie.

### 1.7 Livrables
- Dépôt Git : code + historique, README de redéploiement, Infrastructure as Code, scripts de charge et de panne.
- Rapport : architecture et modèle de menace, protocole et données brutes, percentiles et intervalles, limites et risques résiduels.
- Vidéo de présentation + démo live : redéployer en quelques minutes sur des IP fournies, régime nominal, perturbation, violation observée, récupération.

### 1.8 Contraintes de travail
- Équipe : 2 personnes aujourd'hui, peut-être 4, peut-être 1 → ne pas dimensionner le projet sur la taille de l'équipe.
- Machine de développement : Windows, 8 Go de RAM. Conteneurs possibles (WSL2), plusieurs VM en parallèle non.
- GitHub Codespaces : utilisable pour développer. À tester : `tc` et eBPF. Pas pour les mesures finales. **Révisé le 2026-12-23 (#207, décision de Luciano)** : la campagne de mesures de S6 se fait dans des Codespaces de 4 cœurs et 16 Go, un par membre, faute d'autres machines (D2, ligne « Machines des mesures de S6 »).
- **Fusion des PR, exception du 2026-12-23** (autorisation de Luciano) : pour la nuit du 23 au 24 décembre 2026, jusqu'à 8 h (heure de Douala), l'agent C peut vérifier et fusionner à sa place les PR vertes, en exception à la règle de CLAUDE.md (« Luciano approuve et fusionne toutes les PR »). Règles : checks requis verts ; aucun conflit ; aucun contournement des protections de branche ; aucune PR touchant au contrat (`common/contrat.py`, `docs/INTERFACES.md`) sans décision notée dans le journal. C ne modifie pas le journal. Après 8 h, la règle de CLAUDE.md s'applique de nouveau. **Fin de l'exception le 2026-12-24 à 8 h** : pendant la nuit, 13 PR ont été fusionnées, de #209 à #239 (#209, #210, #212, #214, #223, #225, #226, #230, #232, #233, #235, #237, #239) ; GitHub les attribue toutes au compte de Luciano, on ne peut donc pas distinguer celles de C. #229 est restée ouverte (nouvelle règle de décision) et Luciano l'a fusionnée lui-même le 24.
- Clés d'accès à un cloud fournies par le prof quand l'équipe est prête.
- Vidéos de test : en français.
- Document « point d'étape » (LaTeX/PDF, 8 pages) produit le 2026-11-19 pour le second membre du groupe.

---

## 2. Difficultés identifiées

1. ~~Définitions manquantes~~ → D1.
2. ~~Politique adaptative~~ → D5 ; seuils à mesurer.
3. ~~Mode déconnecté~~ → D3 et D4.
4. **IA sur un Edge limité** : le français exclut tiny ; base ou small à valider sur la vraie VM.
5. **Énergie** : dans une VM, les compteurs matériels (RAPL) ne sont en général pas accessibles → estimation probable.
6. **Rigueur statistique** : 120 événements « sous-titres » par heure de vidéo et par Edge → tests longs.
7. **Redéploiement en quelques minutes sur des IP imposées** : images pré-construites, plan B par copie locale.
8. **Sécurité** : 10 % du barème.
9. **Observer pendant la coupure** : conservation locale des métriques.
10. **Lien plus lent que la production** : cas le plus probable de saturation du buffer.
11. **Écrire soi-même le buffer** : risque de bugs → tests de panne systématiques.
12. **Débit WAN disponible inconnu** → autonomie du buffer comme signal principal.
13. **Sources vidéo imprévisibles** → étape d'ingestion.
14. **Choix de l'orchestrateur** : Kubernetes moderne et éprouvé, mais coûteux sur l'Edge et risqué pendant les coupures → tranché par banc d'essai.

---

## 3. Notions (glossaire vivant)

| Notion | Définition courte | Statut |
|---|---|---|
| Edge | Machine proche de la source des données, attachée à un lieu, ressources limitées | vu |
| WAN | Réseau longue distance entre Edge et Cloud ; lent, instable | vu |
| Buffer / file locale | Stockage tampon où les données attendent d'être envoyées | vu |
| Store-and-forward | « Stocker puis transmettre » : nom du principe de notre buffer | vu |
| p50 / p95 / p99 | Valeur sous laquelle tombent 50/95/99 % des mesures ; un p99 fiable exige des milliers de points | vu |
| Transcodage | Réencoder une vidéo dans une autre qualité pour réduire son poids | vu |
| HLS | Streaming par segments + liste de lecture ; la liste peut grandir ; le lecteur choisit la qualité segment par segment | vu |
| RTSP | Protocole de diffusion en direct des caméras IP : le client se connecte à une adresse `rtsp://…` et reçoit le flux vidéo et audio. Il peut passer par UDP ou par TCP (plus fiable, choisi en S1-a) | vu |
| MediaMTX | Serveur RTSP libre et léger : un programme y publie un flux, d'autres viennent le lire. Sert de caméra simulée (S1-a) | vu |
| Muxer de segments | Partie de ffmpeg qui range le flux encodé dans une suite de petits fichiers de durée fixe (segments HLS de 6 s, blocs audio de 30 s) | vu |
| Image clé (GOP) | Image complète à partir de laquelle on peut décoder ; on ne peut couper un segment que sur une image clé | vu |
| Débit plafonné | Limite maximale du débit vidéo ; rend la taille des segments prévisible | vu |
| Granularité | Taille des morceaux dans lesquels on découpe un flux | vu |
| Whisper | Modèle de transcription ; fenêtres de 30 s ; score de confiance ; tailles tiny à large | vu |
| faster-whisper | Moteur qui fait tourner Whisper plus vite sur CPU (CTranslate2) | vu |
| Quantification (int8) | Stocker les poids du modèle sur 8 bits au lieu de 32 : plus léger et plus rapide | vu |
| WER | Taux d'erreur sur les mots ; mesure standard de la qualité d'une transcription | vu |
| VAD | Détecteur de parole (Silero : ~2 Mo, < 1 ms par morceau de 30 ms) | vu |
| Ingestion / normalisation | Inspecter chaque source (`ffprobe`) et la ramener à un format interne unique, ou la rejeter proprement | vu |
| VM | Ordinateur complet simulé, avec son propre système ; bien isolé, lourd | vu |
| Conteneur | Programme isolé qui partage le système de la machine hôte ; léger, démarre vite | vu |
| Groupes Ansible | Rôles (`edge`, `cloud`, `observation`) auxquels on affecte les IP disponibles | vu (principe) |
| tc / netem | Outil Linux pour brider débit, ajouter délai et pertes ; peut cibler une destination | vu (principe) |
| Requête/réponse | Appel téléphonique : l'appelant attend la réponse, l'autre doit être joignable | vu |
| Par événements / broker | Boîte aux lettres : on dépose un message et on repart | vu |
| MQTT, NATS JetStream | Brokers ; NATS est pensé pour l'Edge (leaf nodes) | vu |
| Idempotence / déduplication | Rejouer un envoi ne change pas le résultat ; repose sur un identifiant unique par envoi | vu |
| Backoff exponentiel | Espacer les nouvelles tentatives pour ne pas bombarder un service en panne | vu |
| Famine | Un élément jamais servi parce que d'autres, plus prioritaires, arrivent sans cesse | vu |
| Buffer : pic vs déséquilibre | Un buffer absorbe un pic passager, pas un déséquilibre durable | vu |
| Autonomie du buffer | Espace libre ÷ (débit entrant − débit sortant) | vu |
| SQLite | Base de données qui est un simple fichier, sans serveur | vu |
| fsync / durabilité | `fsync` force l'inscription physique sur disque | vu |
| Renommage atomique | Écrire dans un `.tmp` puis renommer : le fichier visible est toujours complet | vu |
| Somme de contrôle | Empreinte calculée sur le contenu ; permet de détecter un fichier abîmé | vu |
| Envois en vol | Envois partis mais pas encore confirmés ; à limiter sur un lien lent | vu |
| Déport (offloading) | Faire traiter par le Cloud un flux que l'Edge ne peut plus suivre | vu |
| Hystérésis | Deux seuils différents pour entrer et sortir d'un état, plus une durée minimale | vu |
| Contrôle de congestion | Sonder prudemment la capacité d'un lien (principe de TCP) | vu (principe) |
| Orchestration | Choisir où placer les conteneurs, les déployer, les surveiller, les relancer (cours « Orchestration et automatisation ») | vu |
| Docker Compose | Fichier qui décrit les conteneurs d'une machine ; relance les conteneurs arrêtés, mais pas ceux qui sont « unhealthy » | vu |
| Kubernetes / k3s | Orchestrateur multi-machines (état désiré, réconciliation, relance, passage à l'échelle) ; k3s = version allégée (~1,6 Go pour un serveur avec charge) ; par défaut, un nœud injoignable voit ses conteneurs expulsés au bout d'environ 5 min | vu |
| KubeEdge | Extension de Kubernetes pour l'Edge : agent EdgeCore ~70 Mo, autonomie hors ligne (état en cache SQLite), contrôle centralisé au Cloud | vu |
| Service indépendant de l'orchestrateur | Configuration par variables d'environnement, `/healthz`, journaux sur la sortie standard, état dans des volumes : tourne sous Compose comme sous Kubernetes | vu |
| IaC, Terraform, Ansible | Infrastructure décrite dans du code ; Terraform crée, Ansible configure | à approfondir |
| Métriques / journaux / traces | Combien / quoi / où passe le temps pour un même événement | vu |
| eBPF | Petits programmes exécutés dans le noyau ; chez nous : octets par destination, retransmissions TCP | vu |
| Prometheus / Grafana | Collecte de métriques / tableaux de bord | vu (principe) |
| Prometheus en mode agent | Collecte locale + journal sur disque + envoi différé (remote write) ; rétention par défaut 5 min à 4 h (v3.13) | vu |
| node_exporter / cAdvisor | Métriques par machine / par conteneur (dont le working set, notre WSS) | vu |
| Fluent Bit / Loki | Acheminement des journaux avec buffer disque / stockage des journaux | vu |
| chrony | Synchronisation des horloges ; l'écart résiduel est une incertitude sur les latences | vu |
| RAPL | Compteurs d'énergie du processeur ; en général inaccessibles dans une VM | vu |
| Scaphandre | Mesure d'énergie par RAPL ; dans une VM seulement s'il tourne sur l'hyperviseur (exportateur QEMU) | vu |
| Kepler | Exporteur d'énergie de la CNCF (eBPF) ; sans RAPL, estimation peu fiable (étude : RMSE 11,9 W, surestimation ~15×) | vu |
| SCI (ISO/IEC 21031:2024) | Norme : SCI = ((E × I) + M) par R, R = unité fonctionnelle (chez nous : un résultat utile) | vu |
| Cloud Carbon Footprint | Méthode publiée : puissance = min + utilisation × (max − min), coefficients par vCPU issus de SPECpower | vu |
| Boavizta | Profils de consommation non linéaires par CPU ; utilisés par Scaleway pour ses instances | vu |
| Modèle de menace | Ce qu'on protège, contre qui, avec quelles conséquences ; exigé dans le rapport | vu |
| mTLS | TLS mutuel : chaque côté présente un certificat ; identité forte + chiffrement | vu |
| Autorité de certification (CA) | Entité qui signe les certificats ; chez nous, la nôtre, générée par Ansible | vu |
| Ansible Vault | Secrets chiffrés dans le dépôt, déchiffrés au déploiement | vu |
| Moindre privilège | Chaque composant n'a que les droits nécessaires (non-root, lecture seule, droits noyau retirés) | vu |
| SBOM / Trivy | Liste des composants d'une image / analyse de ses vulnérabilités | vu |
| cosign (Sigstore) | Signature et vérification des images de conteneurs | vu |
| Digest | Empreinte d'une image ; contrairement à une étiquette, ne peut pas être déplacée vers une autre image | vu |
| LUKS | Chiffrement de disque sous Linux ; inutile si la clé est stockée sur la même machine | vu |
| TPM, vTPM | Puce (ou puce simulée pour une VM) qui garde une clé et ne la rend qu'à la machine où elle a été scellée ; un disque copié ailleurs ne peut pas être déverrouillé | vu |
| Clevis et Tang | Déverrouillage d'un disque chiffré par le réseau : au démarrage, Clevis obtient la clé auprès d'un serveur Tang ; sans réseau, pas de déverrouillage | vu |
| Proxy (Nginx) | Serveur placé devant les services : reçoit les connexions, gère TLS, sert les fichiers statiques, redirige vers l'API | vu |
| FastAPI | Framework Python pour écrire des API web ; documentation de l'API générée automatiquement | vu |
| PostgreSQL | Base de données serveur conçue pour plusieurs écrivains et lecteurs simultanés | vu |
| File de travaux SKIP LOCKED | Table PostgreSQL utilisée comme file : `FOR UPDATE SKIP LOCKED` évite que deux workers prennent le même travail ; prévoir une durée limite pour les travaux abandonnés | vu |
| Liste maîtresse HLS | Liste qui regroupe les listes de chaque résolution ; le lecteur choisit la qualité selon le débit | vu |
| Discontinuité HLS / GAP | Balises pour signaler un changement de flux ou un segment manquant ; prise en charge inégale selon les lecteurs | vu |
| Tailwind CSS / htmx | Style moderne par classes utilitaires / mise à jour partielle d'une page sans la recharger | vu |
| Certificat Let's Encrypt pour IP | Certificat public pour une adresse IP sans nom de domaine ; valable 160 h, renouvellement automatique obligatoire | vu |
| SLI / SLO / SLA | Indicateur / objectif / contrat ; nos SLO seront fixés après le régime nominal | vu |
| Bootstrap par essai | Rééchantillonner des essais entiers (et non des événements corrélés) pour obtenir l'intervalle d'un percentile | vu |
| Pré-enregistrement | Écrire définitions et règles de décision avant de mesurer | vu |
| WSS | Mémoire réellement touchée par un processus sur une période | à approfondir |

---

## 4. Débats

| # | Question | Statut |
|---|---|---|
| D1 | Qu'est-ce qu'un événement, un résultat utile, un extrait utile ? | **clos** (révisé le 2026-11-18) |
| D2 | Topologie : combien de machines, quel rôle, VM ou conteneur ? | **clos** |
| D3 | Communication Edge→Cloud : requête/réponse (HTTP) ou événements (broker) ? | **clos** |
| D4 | Buffer Edge : politique, technologie, conservation des originaux | **clos** |
| D5 | Politique hybride adaptative : quels signaux, quelles règles ? | **clos** (seuils à mesurer) |
| D7 | Traitement : modèles et outils | **clos** |
| D6 | Orchestration des conteneurs ; images et registre | **décidé par expérience** (images et registre clos ; orchestrateur après banc d'essai) |
| D8 | Observabilité et mesure d'énergie | **clos** |
| D9 | Sécurité : identité des nœuds, secrets, chiffrement, images vérifiées | **clos** (chiffrement du disque Edge décidé par mesure) |
| D11 | Pile du Cloud : base de données, stockage des vidéos, serveur web | **clos** |
| D10 | Protocole expérimental : charge, durée, répétitions, statistiques | **clos** |
| #58 | Déploiement du Cloud en pire cas : large-v3-turbo tient-il sur une VM de 4 Go ? | **tranché le 2026-12-22 : option A** (turbo gardé, un seul processus de retranscription), par la mesure S3-0 ([`spikes/s3-0-memoire-cloud/`](../spikes/s3-0-memoire-cloud/README.md), règle validée par Luciano avant la mesure) ; confirmation sur la VM de 4 Go en S5-4 |

**Toutes les décisions d'architecture sont prises (2026-11-20).** Restent des choix tranchés par mesure : orchestrateur (D6), chiffrement du disque Edge (D9), tailles de modèle et seuils (D5, D7), bascule 360p/480p (D11).

### Idées en réserve
- **Pour le bonus énergie** : VAD ; paliers ; réglage `synchronous` de SQLite ; préréglage ffmpeg ; énergie « Edge » vs « brut + Cloud » ; énergie au repos de l'orchestrateur (banc d'essai D6).
- **Pour D10** : comparer trois politiques d'ordre d'envoi ; coût du réglage de durabilité ; tests de coupure brutale ; seuils de D5 ; matrice de test des sources ; WER par taille de modèle sur nos vidéos ; banc d'essai des orchestrateurs.
- **À débattre** : ignorer les passages immobiles de l'image, en tension avec la lecture complète.
- **Rapport — état de l'art** : Greengrass, Azure IoT Edge, Fluent Bit, NATS JetStream, Kafka ; API de transcription (Groq, Azure, Google) ; orchestrateurs (Compose, k3s, KubeEdge) avec chiffres du banc d'essai.
- **Rapport — limites** : Edge débordé + lien mauvais ; changement de langue au milieu d'un bloc ; référence imparfaite si produite par large-v3.
- **Écarté, à citer dans le rapport** : lien de secours, débord vers un voisin, compression supplémentaire, modèle appris pour la politique, API externe de transcription, Kubernetes complet sur l'Edge.

---

## 5. Décisions prises

### D1 — Définitions (2026-11-13, révisé le 2026-11-18)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Source | Flux continu, simulé par rejeu de fichiers à vitesse réelle ; fichiers importés possibles. **Précisé par S1-a (2026-12-08)** : le rejeu passe par une caméra simulée (MediaMTX, RTSP par TCP) ; direct et import de fichier sont deux chemins séparés | Fichier entier traité d'un bloc ; webcam réelle | Plus représentatif ; les VM de démo n'ont pas de caméra ; mesures reproductibles |
| Segment vidéo | 6 s | 10 s | Recommandation HLS d'Apple ; à confirmer par test |
| Transcription | Branche séparée, blocs audio d'environ 30 s | Morceaux de 6 s ; transcrire avant de découper | Whisper travaille par fenêtres de 30 s |
| Extrait utile | Métadonnées + 360p + 480p ; l'original reste sur l'Edge | Abandonner la notion ; transférer l'original | « Volume évité » est une mesure exigée |
| Priorité d'envoi | Métadonnées → 360p → 480p | File unique | Sous débit limité, le plus léger passe d'abord |
| Lecture web (révisé) | Pendant le traitement, depuis le début, jusqu'au dernier segment arrivé dans l'ordre ; choix 360p/480p. **Corrigé le 2026-11-20 (D11)** : la bascule automatique en 360p là où le 480p manque n'est pas garantie (un lecteur HLS change de qualité selon le débit, pas selon la présence des segments) ; à prototyper avec hls.js (segment 360p substitué dans la liste 480p avec marque de discontinuité), repli : 480p proposé seulement jusqu'au dernier segment 480p continu. **S0-3 (2026-12-01) : substitution validée** (option A) : lecture continue dans Chrome et Firefox avec hls.js, en VOD et en liste qui grandit | Lecture seulement quand une résolution est complète | HLS gère une liste qui grandit |
| Résultat utile | Arrivé au Cloud, une seule fois, conforme à une référence ; pas d'échéance. **Précisé le 2026-12-23 (validé par Luciano, #173)** : pour les sous-titres, la conformité (WER ≤ 20 %) se calcule par boucle complète de la vidéo, et non par bloc (PROTOCOLE.md, « Essais de S6 », point 6) | Échéance | Une échéance rendrait « inutile » tout résultat suivant une coupure |

### D1 bis — Cas limites du son (2026-11-13)

| Cas | Comportement |
|---|---|
| Pas de piste audio | Branche son non lancée |
| Silence / pas de voix | VAD ; Whisper sauté |
| Son peu audible | Bloc marqué « incertain » |
| Deux langues | Langue détectée par bloc ; liste horodatée |

Limite assumée : changement de langue au milieu d'un bloc → langue dominante retenue.

**Cas de test fabriqués (S1-7, PR #81, 2026-12-17)** : script `donnees/cas-test/fabriquer_cas_test.sh`. Les silences de 60 s sont **insérés** (la référence du WER ne change pas) ; bruit rose 10 dB sous le niveau moyen de la piste ; graine fixe et x264 à 4 fils, pour des empreintes reproductibles.

### D1 ter — Interface web (2026-11-18)

| Point | Décision | Raison |
|---|---|---|
| Progression | % pour les fichiers ; retard affiché pour les flux en direct | Le retard rend la récupération visible en démo |
| Sous-titres avant la vidéo | Stockés dès leur arrivée, affichés quand la vidéo arrive | Indépendants de la vidéo |
| Transcription sans vidéo | Texte affiché à côté du lecteur | Ne pas faire sentir la panne |
| Plusieurs flux | Oui | Capacité par Edge mesurée par les scripts de charge |

### D2 — Topologie (2026-11-13)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Nombre d'Edge | Deux | Un seul | Réalisme ; agrégation et identité des nœuds |
| Rôles | Edge, Cloud, Observation | Observation sur le Cloud par défaut | Ne pas perturber les mesures ni dépendre du Cloud |
| Machines pour les mesures | 4 | 3 avec deux Edge sur la même machine | Deux Edge sur un processeur faussent les mesures |
| Machines des mesures de S6 (**révisé le 2026-12-23**, #207, décision de Luciano, avant toute mesure) | **Un seul Edge mesuré** : `edge-a` et `cloud` (2 vCPU et 4 Go chacune, D12) et une petite VM d'observation (1 vCPU, 1,5 Go), créées par Terraform dans un **GitHub Codespaces de 4 cœurs et 16 Go**, en sessions de 4 à 5 h, chaque membre avec son propre compte. La démo s'adapte au nombre de machines fournies par le professeur (deux Edge dès 3 machines) ; des répétitions à deux Edge sont faites de notre côté, chiffres non comptés. Le code ne change pas : rôles = groupes Ansible. Détail : PROTOCOLE.md, « Essais de S6 », points 1, 3 et 13 | 4 VM sur nos moyens (8 vCPU et 16 Go de VM sur 4 cœurs et 16 Go) ; deux Edge plus petits, 1 vCPU chacun (Whisper small ne tient plus son budget de 15 s, l'Edge déborde en permanence : on mesurerait la surcharge, pas le réseau) ; deux Edge dans une VM (déjà écarté ci-dessus) ; observation sur le Codespace lui-même (son rôle Ansible demande systemd, sert l'heure par chrony et pose un pare-feu : il faudrait modifier le réseau du Codespace) ; observation sur le Cloud (gardée en repli : mémoire du Cloud en 4 Go déjà juste, S3-0) | Les machines du professeur ne servent qu'au test et à la démo, et aucun PC du groupe ne peut porter 3 ou 4 VM. L'énoncé n'impose ni deux Edge, ni une observation à part, ni une taille (page 4 : « Conteneurs sur le nœud Edge ; VM ou services dans le Cloud »). Ce qui est perdu : le témoin `edge-b` (remplacé par la décomposition du retard par étape), la charge de deux flux au Cloud (test de charge à part, sinon perspective), le p99 du régime nominal par configuration (environ 500 segments) |
| Deux Edge pour les répétitions (2026-12-23, T4, #233, agent A) | Fichier Terraform à deux Edge (`edge-a` avec C1, `edge-b` avec C6) pour les répétitions de la démo ; cette forme **n'est pas épinglée**, et ses chiffres ne comptent pas dans les mesures. Les mesures restent faites avec un seul Edge épinglé (`codespace.tfvars`, #226). Côté script, `--deux-edges` en dev, `hotes` de la configuration en k3s ; `plan.json` marque une répétition à deux Edge, et l'analyseur l'écarte (#225) | Épingler aussi la forme à deux Edge (impossible : 3 VM mesurées pour 2 cœurs physiques) | Vérifier la démo à deux Edge sans mêler ses chiffres à la campagne (#207) |
| Repli | 3 machines, voire 2, sans changer le code | Architecture figée | Rôles = groupes Ansible |
| Machines et conteneurs | VM avec conteneurs dedans | — | Imposé par l'énoncé |
| Conteneurs d'un Edge (2026-12-11) | Décision de Luciano : un seul conteneur par machine Edge pour le découpeur, le transcripteur et l'envoyeur, qui ne communiquent que par le volume de l'Edge. Détail : [INTERFACES.md](INTERFACES.md), section 5 | Trois conteneurs sur le même volume | Un seul service à déployer et à surveiller par Edge ; le CPU de Whisper et celui de ffmpeg se mesureront par processus |
| Chemin d'observation | `tc` ne bride que le trafic vers le Cloud ; métriques conservées localement. **Pire cas (D12, 2026-12-04)** : `tc` peut brider toute la carte réseau de l'Edge, observation comprise ; les métriques restent conservées localement | Réseau d'administration séparé | Une seule carte réseau suffit |
| Développement | Conteneurs sur le poste ou Codespaces ; mesures sur les vraies VM. **S0-2 (2026-12-01)** : `tc`/netem (débit, coupure, filtre par destination) et eBPF (octets par destination) fonctionnent dans le Codespace, sur un faux WAN (`netns` + `veth`) | VM locales | 8 Go de RAM |

### D3 — Communication Edge→Cloud (2026-11-18)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Protocole | HTTP, à l'initiative de l'Edge | Broker MQTT/NATS ; mixte | Un broker ne remplace pas le buffer ; un composant de moins ; MQTT non exigé |
| Déduplication | Identifiant unique par envoi (nœud, vidéo, segment, variante) ; le Cloud répond « déjà reçu ». **Nom du 4e champ (2026-12-15, décision de Luciano)** : `variante` (`360p`, `480p`, `st` pour les sous-titres), comme dans les chemins de l'API ([INTERFACES.md](INTERFACES.md), section 3) | — ; pour le nom : garder « résolution », inexact pour les sous-titres | Cas de la confirmation perdue |
| Numérotation (2026-12-11) | Décision de Luciano : une coupure de la caméra ou un redémarrage de ffmpeg ne crée pas de nouvelle vidéo ; segments et blocs audio gardent dans la vidéo une numérotation continue qui ne revient jamais en arrière ; chaque redémarrage ouvre une « reprise » numérotée, que le Cloud marque d'une discontinuité dans les listes HLS. Détail : [INTERFACES.md](INTERFACES.md), section 3 | Nouvelle vidéo à chaque redémarrage de ffmpeg (numéros repartant de 0) | L'identifiant d'envoi reste unique, coupures comprises, et la lecture continue d'une seule vidéo |
| Sortie du buffer | Après confirmation du Cloud seulement | Supprimer à l'envoi | Zéro perte |
| Échecs | Délai d'attente, nouvelles tentatives avec backoff exponentiel plafonné | Réessai immédiat | Ne pas surcharger un Cloud en difficulté |
| Panne du Cloud | Traitée comme une coupure WAN | — | Indiscernables pour l'Edge |
| Suivi web | Interrogation régulière par le navigateur ; coût à mesurer | Diffusion temps réel | Hors WAN bridé |
| Envoyeur (S1-5, PR #77, 2026-12-15) | Fil d'exécution dans le conteneur de l'Edge ; client `http.client` de la bibliothèque standard, sans dépendance. Un élément refusé (409, 422) n'est pas retenté. **Pas de dossier `rejete/`** : l'état « refusé » est porté par l'index SQLite depuis S2-1 (PR #80) et le descripteur reste dans `a-envoyer/` | Dossier `rejete/` | Le découpeur republierait un élément sorti de ses files (`FILES` dans `edge/decoupeur.py`) |
| Valeurs de départ (S2-2, PR #95, 2026-12-17) | 2 envois simultanés ; délais de 3 s (connexion) et de 10 s (par opération) ; backoff du lien de 0,5 à 5 s, backoff de l'élément de 1 à 60 s, aléa de ±20 %. **Valeurs de départ, à mesurer en S6.** Retour du lien détecté au pire en ≈ 8 s (3 s + 5 s) : observation, pas une mesure | — | Points de départ raisonnables avant la mesure (D10) |
| Fin d'une vidéo (2026-12-23, décisions de Luciano, #171) | L'Edge envoie `PUT …/fin` (constat de #161 : il ne l'envoyait jamais), par un **descripteur de type `fin`** du schéma D (clé `edge-a/<video>/-/fin`, fichier `videos/<video>/fin.json`), seulement pour une source finie terminée sans erreur ; `dernier_segment` = dernier segment en traitement `edge`, dernier morceau de l'original en traitement `cloud` ; priorité 5 | Boucle d'envoi à part, sans descripteur ; clé `edge-a/<video>/fin` | Un second chemin d'envoi resterait hors des pertes et des métriques, avec plus de code à tester ; la clé à trois champs casse le format de `EventId` |
| Arrêt brutal et envois simultanés (PR #95) | Après un `kill -9`, chaque fil d'envoi peut rejouer au plus un élément ; il n'est reçu qu'une fois grâce à l'idempotence (200 « déjà reçu ») | — | Conséquence de D3 (identifiant par envoi) |
| Fin d'une vidéo, mise en œuvre (2026-12-23, #181, agent B) | `PUT …/fin` envoyé seulement pour une **source finie** que ffmpeg termine sans erreur : fichier importé, fichier ou `mire:<durée>` en direct, ou caméra RTSP déclarée par `EDGE_SOURCE_FINIE=true`. Une caméra en boucle n'en envoie jamais. Priorité 5, par la file commune (reprises, pertes, métriques). Le découpeur ne relance plus ffmpeg sur une source finie : avant, elle était rejouée depuis le début | Déduire la fin du code de sortie de ffmpeg | Essai avec MediaMTX : ffmpeg sort avec le code 0 aussi bien quand la caméra s'arrête que quand une caméra en boucle redémarre ; le code ne prouve donc pas la fin |

### D4 — Buffer (2026-11-18)

**Politique**

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Principe | « Ne pas produire ce qu'on ne pourra pas envoyer » ; rien n'est jeté | Jeter les plus anciens ; ralentir un flux en direct | Jeter rend le traitement vain ; une caméra ne ralentit pas |
| Paliers (direct) | Normal : tout ; palier 1 (~50 %) : métadonnées + 360p ; palier 2 (~80 %) : métadonnées ; rattrapage depuis l'original après la crise | — | Seuils à régler par test |
| Fichiers importés | Ralentir la lecture du fichier | Paliers | On peut produire au rythme de l'envoi |
| Volume | Espace dédié avec plafond | Disque principal | Un buffer plein ne doit pas faire planter la machine |
| Ordre : sous-titres | Le plus récent d'abord | — | Page vite à jour |
| Ordre : vidéo | Priorité au direct, part fixe (ex. 30 %) au rattrapage | Récent d'abord pur | Lecture depuis le début ; éviter la famine |
| Partage direct / rattrapage (2026-12-17, décision de Luciano, PR #95) | Un segment produit il y a **plus de 12 s** est du rattrapage. Le rattrapage reçoit **30 % des octets** sur une fenêtre glissante de **30 s** ; une file vide laisse tout le débit à l'autre. Vidéo (métadonnées) et sous-titres passent hors partage ; dans chaque file, 360p avant 480p, le plus ancien d'abord. **Limite** : le partage choisit l'ordre de départ des envois, il ne bride pas le débit ; avec plusieurs envois simultanés, la part est approchée | Rattrapage défini par l'événement de coupure, ou par la position dans la file ; partage compté en requêtes | Détail des options dans la PR #95 |

Ordres de grandeur (hypothèses : 360p ≈ 0,8 Mbit/s, 480p ≈ 1,5 Mbit/s) : coupure de 2 min ≈ 35 Mo ; rattrapage ≈ 100 s à 5 Mbit/s, ≈ 36 s à 10 Mbit/s ; lien < 2,3 Mbit/s → buffer qui grossit sans fin.

**Mesuré par [S0-4](../spikes/s0-4-debits-ffmpeg/README.md) (2026-12-01)**, préréglage `veryfast`, plafonds vidéo 800/1 500 kbit/s, audio et enveloppe compris : C1 (webcam) **2,32 Mbit/s** → coupure de 2 min = 34,9 Mo, rattrapage 104 s à 5 Mbit/s et 36 s à 10 Mbit/s ; C6 (téléphone) 1,33 Mbit/s → 20,0 Mo, 44 s et 18 s. L'hypothèse tient : quand le plafond est atteint, c'est le pire cas.

**Technologie**

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Support | Segments en fichiers + index SQLite (priorité, état, empreinte) | Fichiers seuls ; Redis/RabbitMQ ; NATS JetStream ; Greengrass/Azure IoT Edge | Nos besoins ne sont couverts par aucun outil ; pas de service en plus ; pas de dépendance à un fournisseur |
| Écriture | Fichier `.tmp` → renommage atomique → inscription dans SQLite | Écriture directe | Jamais de fichier à moitié écrit (leçon NATS) |
| Durabilité | Réglage `synchronous` de SQLite choisi et mesuré ; risque résiduel documenté | Implicite | NATS ne force l'écriture qu'aux 2 min par défaut |
| Redémarrage | Vérifier existence et empreinte de chaque segment ; pertes comptées dans une métrique | Reprise aveugle | Prouver le zéro perte (leçon NATS) |
| Déduplication côté Cloud | Identifiants gardés sans limite de temps, contrainte d'unicité | Fenêtre de temps | La fenêtre par défaut de NATS (2 min) égale notre coupure |
| Envois simultanés | Nombre limité (ex. 2 ou 3, à mesurer) | Sans limite | Sur un lien lent, trop d'envois en parallèle finissent tous en retard |
| Index (S2-1, 2026-12-15, décision de Luciano, option A, PR #80) | Fichiers + index SQLite **tenu par l'envoyeur seul** : les fichiers sont le contenu, la base est l'état. Contrat (section 5 d'INTERFACES.md) inchangé | Option B : SQLite comme file partagée par tous les blocs | B changeait le contrat et le code des producteurs, et mettait plusieurs écrivains sur la base |
| Durabilité (PR #80) | `synchronous=FULL` par défaut, journal WAL ; réglage à mesurer dans un spike | — | Point de départ sûr avant la mesure |
| Pertes (PR #80) | Comptées **par raison** dans la table `compteurs` (`pertes.<raison>`) ; un élément refusé (409, 422) est une perte de raison `refuse`. Métrique Prometheus des pertes reportée à S4-1 | — | Définition du protocole : pertes = produits − reçus (D10) |
| Risque résiduel (PR #80, #96) | Pas de `fsync` du dossier après un renommage (`common/fichiers.py`) : un arrêt brutal est couvert, une coupure de courant ne l'est pas complètement | — | Déclaré, non traité à ce jour |
| Risque signalé par #96 (découpeur) | Un segment terminé avant un arrêt brutal, sans descripteur écrit, serait perdu sans être compté. **Vérifié le 2026-12-18** : le découpeur réexamine les listes de ffmpeg de toutes les reprises précédentes avant d'en ouvrir une (`edge/decoupeur.py`, depuis #9). Reste le cas d'un segment fini mais pas encore inscrit dans la liste de ffmpeg : à vérifier par l'agent B | — | Risque plus étroit que signalé |
| Plafond du buffer | Comportement au plafond **à trancher avec S2-3** | — | — |

**Conservation des originaux**

| Point | Décision | Raison |
|---|---|---|
| Protection | Protégé tant que toutes ses versions ne sont pas confirmées par le Cloud | Nécessaire au rattrapage |
| Suppression | Ensuite supprimable, les plus anciens d'abord quand l'espace atteint son plafond | Espace disque |
| Cas limite | Espace des originaux protégés plein : refuser les nouvelles vidéos et l'afficher | Perte visible plutôt que silencieuse. Risque résiduel |
| Descripteur (2026-12-16) | Décision de Luciano (option 1 de l'agent A, #87) : un descripteur par morceau d'original (`type` = `original`), déposé dans la file `originaux/`, **jamais envoyé** (comme l'audio) ; morceaux numérotés sans retour en arrière par le compteur `prochain_original` de `etat.json`. Détail : [INTERFACES.md](INTERFACES.md), section 5 | Le buffer (S2-3) sait quels morceaux protéger, puis supprimer, sans relire les listes de ffmpeg |
| 4e sortie (2026-12-16, décision de Luciano, option A, PR #86) | L'original est la **4e sortie du ffmpeg unique**, recopiée **sans réencodage**, en morceaux d'environ 6 s par reprise, avec une liste CSV de bornes. **Limites** : bornes différentes de celles des segments (même horloge) ; une panne de l'original n'arrête pas le direct (ffmpeg 6.1) mais n'est signalée qu'à la relance ; ffmpeg 5.1 de l'image non vérifié. Option écartée : enregistrement séparé (deuxième connexion à la caméra, alignement par l'horloge de la machine) | Une seule lecture de la caméra, même horloge que le direct |
| Compteurs (2026-12-16, #89, PR #91) | `prochain_segment`, `prochain_bloc` et `prochain_original` avancent d'après les listes de ffmpeg, même pour un élément déjà publié ; un élément dont le fichier a été supprimé par le buffer n'est jamais republié | Pas de numéro réutilisé après un arrêt brutal |
| Priorités du buffer (2026-12-22, #126) | Schéma version 3 : vidéo 0, sous-titres 1, 360p 2, audio 3, 480p 4, soit l'ordre d'envoi du contrat F4 (#120) | Ordre décidé avec l'audio en Opus |
| Vidéos importées (2026-12-22, #118, décisions déléguées à l'agent A par Luciano, #113) | Vidéo importée = `imp-<id de l'ingestion>`, mode `import`, titre = nom déposé ; l'original d'un import est le fichier déposé (`acceptes/<id>/source.<ext>`), sans morceaux d'original ; reprise à `fin_s` ; lecture à vitesse réelle par défaut | Le fichier déposé est déjà l'original entier ; conséquence : le mode Cloud-only ne s'applique qu'au direct |
| Imports quand le buffer se remplit (2026-12-22, #142, agent A, #138) | « Ralentir la lecture » est mis en œuvre par une **pause de l'import** : ffmpeg est arrêté à jauge ≥ 50 % et repris à `fin_s` à jauge ≤ 30 % (seuils du palier 1, à mesurer) ; *option écartée* : Suspendre ffmpeg (SIGSTOP) | Avec `-re`, ffmpeg rattraperait d'un coup le temps de la pause |

### D5 — Politique hybride adaptative (2026-11-18)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Leviers | (1) paliers ; (2) retranscription au Cloud d'un bloc douteux ; (3) déport d'un flux entier vers le Cloud | Traitement toujours au même endroit | Couvre le lien et la capacité de l'Edge |
| Signaux | Autonomie du buffer (principal), retard de traitement, confiance de Whisper | Mesure active du débit WAN | Sonder le lien consomme la ressource rare |
| Grille | Edge à l'aise : tout sur l'Edge (+ paliers si lien mauvais). Edge débordé + lien bon : déporter certains flux. Edge débordé + lien mauvais : paliers, retard assumé | — | Dernière case = limite du rapport |
| Granularité | Décisions par flux, valables pour une période | Par segment | Plus simple à coder, observer et expliquer |
| Stabilité | Hystérésis + durée minimale entre deux décisions | Seuil unique | Éviter les oscillations |
| Forme | Règles simples et lisibles | Modèle appris | Explicable et mesurable |
| Énergie | Comparer « Edge » vs « brut + Cloud » ; critère possible après D8 | — | Inconnu sans mesure |
| Seuils de départ (2026-12-22, S3-2, #115, agent B) | Retard 90 / 45 s ; autonomie 300 / 600 s ; durée minimale d'une décision 60 s ; fenêtre de pente 60 s ; évaluation toutes les 5 s ; bloc « douteux » sous −1 de `logprob` moyen (4 derniers blocs). Le lien est aussi jugé mauvais pendant une coupure ou un palier actif, et rejugé bon 10 s après une coupure. Réglables par `EDGE_POLITIQUE_*` ; état de chaque flux dans `politique.json` (INTERFACES, section 5) ; chaque changement est journalisé avec sa raison | — | Valeurs de départ, **à fixer par la mesure (S6)** |
| Levier 2, retranscription des blocs douteux (2026-12-22, #115) | **Sans objet** depuis la révision de D7 : le Cloud retranscrit tous les blocs. Les blocs douteux sont seulement signalés dans `politique.json` | — | — |
| Déport d'un flux, appliqué (2026-12-22, #134) | Pour un flux déporté, l'Edge **saute Whisper** ; les blocs parlés partent comme des brouillons abandonnés et le Cloud les transcrit depuis l'audio Opus. Le déport exige `EDGE_AUDIO_OPUS=true` (actif par défaut depuis #136), sinon il est publié sans effet (`applique` = false dans `politique.json`) | Envoyer les segments bruts pendant le déport (ligne « Envoi brut » de D11) | Changer la sortie de ffmpeg en cours de vidéo couperait le direct, et le contrat n'accepte le brut qu'en traitement `cloud` ; la transcription est la charge principale de l'Edge |

**À reprendre** (venu de la révision de D7 du 2026-12-04) : fixer le **seuil de retard cumulé** au-delà duquel l'Edge saute le brouillon et marque les blocs « à transcrire au Cloud » ; mesurer le levier « **brouillon sur l'Edge seulement pendant une coupure** ».

### D7 — Traitement : modèles et outils (2026-11-18)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Moteur de transcription | faster-whisper en int8 ; whisper.cpp en alternative si la mémoire limite | openai/whisper | Benchmark du projet (small, 13 min d'audio, 8 threads) : 2 min 04 s et 995 Mo contre 10 min 31 s et 3,1 Go ; à revérifier sur nos VM |
| Modèle Edge | **Remplacé par la révision adoptée du 2026-12-04 (ci-dessous).** Ancien texte : base au minimum, small si la VM le permet (critère : transcription d'un bloc ≤ ~50 % de sa durée). **Mesuré le 2026-12-01 ([S0-1](../spikes/s0-1-whisper-cpu/README.md)) : aucun modèle retenu sur C1** (base beam 5 : p95 0,22 mais WER 39,6 % ; small beam 5 : WER 38,5 %, p95 5,64). Cause principale : langue mal détectée (yoruba) sur les noms propres et le passage anglais, puis boucles ; même sur les blocs bien détectés, base ≈ 36-40 % et small ≈ 21-23 % de WER. **Point rouvert** (voir section 6) | tiny | En français, audio long (Common Voice 17) : tiny ≈ 28 % de WER, base ≈ 19 %, small ≈ 12,5 % |
| Variante française | **Remplacé par la révision adoptée du 2026-12-04 (ci-dessous).** Ancien texte : Tester un small affiné en français (≈ 11,8 % de WER sur Common Voice 11), en vérifiant la détection de langue | — | Même coût CPU, meilleure qualité |
| Modèle Cloud | **Remplacé par la révision adoptée du 2026-12-04 (ci-dessous).** Ancien texte : medium ou distil-large-v3-fr (≈ 11 % de WER en audio long) | — | Flux déportés et retranscription |
| Comparaison juste | **Révision adoptée du 2026-12-04** : Cloud-only et Edge-first ont la même version finale des sous-titres (même modèle, au Cloud). Ancien texte : Cloud-only utilise le même modèle que l'Edge-first | Gros modèle au Cloud pour la baseline seulement | Comparer des architectures, pas des modèles |
| Langues | Modèle multilingue obligatoire | Variantes `.en` | Détection de langue |
| Seuil de qualité | **Remplacé par la révision adoptée du 2026-12-04 (ci-dessous).** Ancien texte : WER ≤ 20 % sur l'Edge, mesuré sur nos vidéos ; ajustable | — | Blocs à faible confiance retranscrits au Cloud |
| VAD | Silero, via le filtre intégré de faster-whisper | WebRTC VAD | ~2 Mo, < 1 ms par morceau |
| Transcodage | Une commande ffmpeg, un décodage, deux sorties (360p, 480p). **Complété par S1-a (2026-12-08)** : trois sorties (360p, 480p et audio 16 kHz mono en blocs de 30 s), toujours un seul décodage ; image clé toutes les 2 s (en temps) ; débit plafonné ; préréglage choisi par mesure. **S0-4 (2026-12-01) : `veryfast`**, CRF 23 plafonné à 800 kbit/s (360p) et 1 500 kbit/s (480p) en vidéo, segments MPEG-TS de 6 s. Attention : une source de téléphone HEVC 1080p à 30 i/s ne se transcode pas en temps réel sur 2 cœurs (décodage seul : 61 s de CPU par minute) ; point à débattre pour l'ingestion. **Traité par S1-a** : en direct, la caméra émet du H.264 ≤ 720p (C6 converti une fois, à l'avance) ; un fichier importé n'a pas d'exigence de temps réel | Deux commandes ; qualité constante sans plafond | Éviter le double décodage ; segments réguliers ; débit prévisible |
| API externes | Pas dans le pipeline ; Groq éventuellement pour produire des références hors ligne | Groq / Azure / Google dans le pipeline | Indisponible pendant la coupure ; énergie non mesurable ; données sensibles ; limites de requêtes ; dépendance en démo |
| Ingestion | `ffprobe` puis normalisation : résolutions ≤ source ; petit côté à 360/480 ; rotation appliquée ; images/s variables gérées, plafond 30 ; audio 16 kHz mono, piste par défaut ; fichiers illisibles en quarantaine, comptés | Supposer un format de source | Robustesse à la source |
| Ingestion : mise en œuvre (2026-12-17, #8, PR #100) | Format interne identique à celui de la caméra simulée : H.264 ≤ 720p, ≤ 30 i/s fixes, image clé toutes les 2 s, AAC 48 kHz stéréo, CRF 18. Fichier déposé gardé intact. Quarantaine par raison (`illisible`, `sans-image`, `doublon`, `echec-normalisation`, `delai-depasse`), comptée dans `bilan.json`. Fichier en partie abîmé accepté et marqué incomplet. Volume des imports séparé du buffer | — | Un seul format en aval de l'ingestion ; rien de perdu en silence |
| Vidéos de test | Enregistrées par nous à partir d'un texte écrit, conditions variées ; plus des vidéos libres de formats variés | Vidéos tierces seules | Référence exacte pour le WER ; matrice de test présentable |

#### D7 — Révision adoptée (2026-12-04)

Proposée dans la PR #47, validée par Luciano le 2026-12-04 avec des amendements.

**Trace de l'échec de la règle initiale.** Règle du choix du modèle Edge (S0-1) : temps de transcription d'un bloc ≤ 50 % de sa durée au p95 **et** WER ≤ 20 %, sur la vidéo C1 (C6 et C9 en robustesse).

| Essai | Réglages | Résultat sur C1 | Causes constatées |
|---|---|---|---|
| [S0-1](../spikes/s0-1-whisper-cpu/README.md) (2026-12-01) | base, small ; faisceau 1 et 5 ; langue détectée librement ; sans VAD | **Aucun modèle retenu.** Meilleur WER 38,5 % ; seul base beam 5 tient la vitesse | Langue détectée **yoruba** sur les noms propres camerounais et le passage anglais, puis boucles (2,7 à 6,3 fois la durée du bloc) ; sur les blocs en français, base 36-40 % et small 21-23 % de WER |
| [S0-1 bis](../spikes/s0-1b-whisper-corrections/README.md) (2026-12-01 et 04) | langue choisie entre fr et en ; VAD ; `condition_on_previous_text=False` ; noms propres d'un vrai déploiement ; base, small, small affiné en français | **Aucune configuration retenue.** Meilleur WER 27,2 % (small) ; small beam 1 sans noms propres tient la vitesse (p95 0,49) à 29,0 % | Langue et boucles réglées pour base et small ; le français reste à 21,5-23,9 % de WER avec small ; le small affiné en français prend tout pour du français et boucle ; échecs de vitesse dus à des blocs isolés en faisceau 1, mais small beam 5 est lent sur tous les blocs |

À retenir aussi : avec 6 blocs par vidéo, le p95 ≈ le maximum ; références corrigées sans écoute (fiche d'écoute en cours) ; sur le Codespace, les 2 vCPU peuvent être un seul cœur physique (un 2e fil n'accélère pas Whisper), et la vitesse change d'un processeur à l'autre.

**Décision**

| Point | Décision | Raison |
|---|---|---|
| Rôle de l'Edge | **Brouillon** : small, faisceau 1, langue choisie entre fr et en, VAD, `condition_on_previous_text=False`, sans noms propres. Budget : 15 s de temps réel par bloc de 30 s | Seule configuration small qui tient la vitesse dans S0-1 bis ; aucun modèle ne tient le WER sur l'Edge |
| Rôle du Cloud | Le Cloud **retranscrit tous les blocs**. Qualité finale = **WER ≤ 20 % sur C1 après retranscription au Cloud** | La qualité ne peut pas être obtenue sur un Edge à 2 cœurs (S0-1, S0-1 bis) |
| Seuil | **Inchangé (20 %)** : le changer après avoir vu les résultats serait décider a posteriori. Si aucun modèle Cloud ne passe : rapporter et rouvrir le débat, sans baisser le seuil | Pré-enregistrement (D10) |
| Bloc au-delà de 15 s | WAN disponible → abandon du brouillon (le Cloud fait la version finale) ; WAN coupé → l'Edge termine le bloc. **Garde-fou** : au-delà d'un retard cumulé (seuil à fixer dans D5), l'Edge saute le brouillon et marque les blocs « à transcrire au Cloud » ; l'audio reste dans le buffer (D4 : rien n'est jeté) | Les blocs lents sont rares mais longs (jusqu'à 52 s, S0-1 bis) ; pendant une coupure, le brouillon est le seul sous-titre disponible |
| Repli de température (Edge) | **Réglage par défaut gardé** ; `temperature=0` **non adopté** selon la règle de S0-1 ter (bloc le plus lent plus rapide sur 1 vidéo sur 3) | Sur C6, sans repli, small boucle (« I'll die… ») et le WER passe de 24,0 % à 40,5 % : le repli protège contre les boucles ; les blocs lents sont absorbés par le budget de 15 s |
| Noms propres (`hotwords`) | **Abandonnés**, sur l'Edge comme au Cloud | Gain < 2 points de WER, mesuré sur un seul passage de 6 blocs ; boucle observée avec le small affiné |
| Modèle Cloud | **large-v3-turbo** (int8, faisceau 5, langue choisie entre fr et en, VAD, `condition_on_previous_text=False`, sans noms propres), retenu par S0-1 ter le 2026-12-08 (voir « Résultat de S0-1 ter » ci-dessous). Choisi entre medium et large-v3-turbo selon la règle écrite avant le test dans le README de [S0-1 bis](../spikes/s0-1b-whisper-corrections/README.md) | Choix tranché par la mesure |
| Budget et garde-fou du transcripteur (2026-12-22, #112, décisions déléguées à l'agent A par Luciano, #110) | Brouillon abandonné = `voix` vrai et aucun segment, sans changement de schéma ; lien disponible = une confirmation depuis moins de 60 s (date du dossier `envoye/`) ; Whisper dans un processus arrêtable ; garde-fou `EDGE_RETARD_MAX_S` en place mais désactivé jusqu'à ce que D5 fixe son seuil | Reste à faire par le lot du Cloud : afficher « transcription en attente » pour un bloc `voix` vrai sans réplique |
| Audio en Opus sur l'Edge (2026-12-22, #126, #141) | Écrit par un bloc à part, `edge/audio.py`, et non par le transcripteur ; `EDGE_AUDIO_OPUS` actif par défaut (#136) ; le test de bout en bout vérifie l'Opus produit puis reçu, sans perte, coupure comprise ; *option écartée* : L'écrire dans le transcripteur (ce que disait INTERFACES) | L'audio doit partir aussi quand le brouillon est abandonné, quand le transcripteur est désactivé ou quand le flux est déporté |
| Retranscription au Cloud, mise en œuvre (2026-12-22, S3-1, #122) | Un travail `retranscription` par bloc, de clé `…/<bloc>/opus` ; la version finale est inscrite par sa clé, et rien n'est refait si elle existe ; réglages de S0-1 ter ; modèle choisi par `CLOUD_WHISPER_MODELE` et inclus dans l'image worker ; audio décodé par ffmpeg (`decode_audio` de faster-whisper est incompatible avec PyAV 19) ; image du Cloud en deux étapes du même `Dockerfile` : l'API (sans ffmpeg ni modèle) et le worker ; *option écartée* : Une seule image avec le modèle | Elle alourdirait l'API d'environ 1,6 Go |
| Blocs à deux langues (2026-12-23, #48, décision de Luciano) | L'expérience n'est faite que si tout le reste est fini et finalisé dans les temps ; sinon elle passe dans les **perspectives** du rapport | La qualité du modèle n'est pas notée ; priorité aux mesures obligatoires et à la démo |

**Effets déclarés**
- Audio envoyé au Cloud : **compressé en Opus, ≈ 24 kbit/s**, soit ≈ 1 % du volume vidéo (2,32 Mbit/s mesurés dans S0-4). Envoyé brut (PCM 16 kHz mono, ≈ 256 kbit/s), il ferait ≈ 11 % du volume vidéo. (Opus : format de compression audio libre, efficace pour la voix.)
- Pendant une coupure, les sous-titres restent au niveau brouillon : **dégradation déclarée**.
- Comparaison juste : Cloud-only et Edge-first ont la même version finale (même modèle au Cloud) ; remplace la ligne « Comparaison juste » du tableau ci-dessus.
- Edge-first paie deux transcriptions (brouillon + version finale) : **coût énergétique déclaré**, à mesurer (D8).
- L'option « brouillon sur l'Edge seulement pendant une coupure » devient un **levier de D5**, à mesurer plus tard.

**Résultat de S0-1 ter (2026-12-08) : large-v3-turbo retenu pour le Cloud**

Règle appliquée sans modification, après l'écoute à l'aveugle des références (19 passages : C1 6 réponses, C6 4, C9 9 ; **aucun « ? »**). Le fichier d'écoute a été nettoyé avant le recalcul (accents mal encodés, fautes de frappe, mots hors du passage ramenés au texte écrit d'origine) : détail dans le README du spike ; fichier brut versionné (`ecoute/ecoute-brut.tsv`). **Ce nettoyage a été décidé par Luciano après avoir vu les WER du Cloud du 4 décembre** (avant écoute : turbo 19,1 %, medium 21,1 %).

| C1, 5 passages alternés (Xeon 8370C, même commit) | WER après écoute : médiane [min–max] | Intervalle contient 20 % ? | Verdict | CPU s / min d'audio | Mémoire max (1 flux) |
|---|---|---|---|---|---|
| large-v3-turbo | **19,3 %** [19,3–19,3 %] | non | **passe, retenu** | 109,9 | ≈ 2,2 Go |
| medium | 20,9 % [20,9–22,5 %] | non | ne passe pas | 95,5 | ≈ 3,2 Go |

Hors décision (un passage) : C6 15,2 % (turbo) et 14,0 % (medium) ; C9 18,9 % et 24,3 %. Règle Edge recalculée après écoute (S0-1 et S0-1 bis) : WER de C1 modifiés de 0,2 point au plus, conclusions inchangées.

Limites, à garder en tête :
- **Marge de 3 mots** : 95 erreurs sur 493 mots, le seuil en autorise 98 ; une seule vidéo de décision.
- **Sensibilité au nettoyage** (rapport, règle inchangée ; `sensitivity.py`) — WER médian de C1, turbo / medium : a) fiche nettoyée 95/493 = 19,3 % (passe) / 103/493 = 20,9 % ; b) sans « on relève » rétabli dans C1-02 (seule correction qui relève du jugement) 97/491 = 19,8 % (passe) / 21,4 % ; c) mots hors passage de C1-03 et C1-06 gardés 98/496 = 19,8 % (passe) / 21,4 % ; d) b et c ensemble **100/494 = 20,2 % (ne passe pas)** / 21,9 %. Les cas c et d comptent deux fois des mots déjà présents dans la référence. a, b et c ne changent pas le verdict ; d le change : **le choix de large-v3-turbo tient à 1 à 3 mots près** (point à surveiller, pas de changement de règle).
- **Bloc 5 de C1 en anglais** : bloc à deux langues, les deux modèles choisissent l'anglais et transcrivent la fin française en anglais ; règle appliquée sans changement, expérience séparée dans l'issue #48.
- **Écoute pas totalement à l'aveugle** : les corrections supposées restaient visibles dans les PR #42 et #47 et dans l'historique git ; seule protection : la consigne donnée au binôme.
- **Mémoire au Cloud en pire cas** (mesurée depuis, S3-0 le 2026-12-22 : option A, voir le débat #58) : ≈ 2,2 à 2,7 Go mesurés pour un processus et un flux ; deux flux retranscrits en parallèle feraient ≈ 5,3 Go (calcul), plus PostgreSQL, Nginx et l'API. À mesurer sur la VM Cloud. À rapprocher de D12 (hypothèse de 4 Go par VM, retranscription en file d'attente) et du débat « déploiement du Cloud en pire cas » (issue #58).
- **Vitesse** (rapportée, non décisive) : sur un Codespace à 2 vCPU (1 cœur), un bloc de 30 s prend ≈ 52 s ; le Cloud a besoin d'environ 3,7 vCPU occupés en continu pour 2 flux (calcul à partir de la mesure). La taille de la VM Cloud en dépend.

**Options écartées**

| Option | Raison |
|---|---|
| distil-large-v3-fr au Cloud | Entraîné sur le français seul : même risque que le small affiné (l'anglais pris pour du français) |
| Abaisser le seuil de 20 % | Décision a posteriori, après avoir vu les résultats |
| Noms propres (`hotwords`) | Gain < 2 points sur un seul passage de 6 blocs ; boucle observée avec le small affiné |

### D6 — Orchestration ; images et registre (2026-11-20)

**Décidé**

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Méthode | Orchestrateur choisi **par expérience** (banc d'essai), pas par raisonnement | Trancher maintenant | Exigence de Luciano : ne refuser une solution moderne éprouvée que si le gain de l'alternative est démontré |
| Services | Écrits **indépendants de l'orchestrateur** : configuration par variables d'environnement, point `/healthz`, journaux sur la sortie standard, état (buffer, originaux) dans des volumes | Code lié à un orchestrateur | Basculer ne coûte que des fichiers de déploiement ; on peut implémenter sans avoir tranché |
| Images | Construites par GitHub Actions, stockées sur le registre GitHub (GHCR), étiquetées par version de code (jamais `latest`). **Mise en œuvre (S5-3, #156, 2026-12-23)** : workflow « Images », quatre images publiées (`edge`, `cloud`, `cloud-worker` avec large-v3-turbo inclus, `exporteur-ebpf`) sous `ghcr.io/mentalist011101/vidp-edge/<image>:<commit>` ; l'artefact `images.json` donne chaque image par son empreinte, pour le déploiement par Ansible (S5-4) ; sur une PR, rien n'est publié (registre local au job) | Construction sur les machines à la démo | Redéploiement rapide et reproductible |
| Modèles | Inclus dans les images | Téléchargement au démarrage | Démo indépendante de Hugging Face ; reproductibilité |
| Modèles : écart corrigé (2026-12-17, décision de Luciano) | Le transcripteur de l'Edge téléchargeait le modèle small depuis Hugging Face au premier bloc avec voix, ce qui contredit la ligne ci-dessus et D12 (pas d'Internet à la démo). **Le modèle est inclus dans l'image de l'Edge dès maintenant**, par l'agent A | Garder le téléchargement au démarrage | Décision déjà prise (D6, D12) ; seule la mise en œuvre s'en écartait |
| Découpage | Une image par rôle (traitement Edge avec petit modèle, API Cloud, traitement Cloud avec gros modèle, web) | Image unique | L'Edge ne télécharge pas le gros modèle |
| Plan B | Ansible peut copier les images exportées depuis notre ordinateur | Registre seul | Débit Internet de la démo inconnu ; chronométrer les deux voies |

**Banc d'essai (à mener dès qu'on a les VM)**

Candidats : (1) Docker Compose + Ansible ; (2) k3s en cluster (serveur au Cloud, agents sur les Edge) ; (3) KubeEdge (EdgeCore ~70 Mo sur les Edge, CloudCore + k3s au Cloud).

| Critère | Mesure |
|---|---|
| Coût sur l'Edge | Mémoire et CPU au repos de l'orchestrateur |
| Trafic de contrôle | Octets par heure sur le WAN bridé |
| Coupures | Survie des conteneurs Edge pendant et après une coupure de 2 min et de 15 min |
| Conteneur bloqué | Temps avant relance automatique |
| Redéploiement | Durée depuis une machine vierge, chronométrée |
| Énergie au repos | Selon la méthode de D8 |
| Complexité | Fichiers de configuration à maintenir, étapes du README |

Règle de décision, fixée **avant** la mesure : on retient la solution Kubernetes la plus légère si elle survit aux deux coupures sans perte, si son trafic de contrôle reste sous 1 % du débit bridé à 5 Mbit/s, et si le redéploiement tient dans le budget de la démo ; sinon, Docker Compose. Seuils discutables, mais à écrire avant le test.

Si Compose est retenu : prévoir explicitement la relance des conteneurs « unhealthy » (arrêt volontaire du service quand il se détecte bloqué, ou petit service de surveillance), car Docker seul ne relance que les conteneurs arrêtés.

Analyse ayant mené à ce choix :
- Avantages réels de Kubernetes chez nous : relance des conteneurs malades, gestion des secrets et règles réseau (D9), écosystème, attente probable du cours. Avantages sans objet à notre échelle : replacement sur un autre nœud (traitement Edge lié à sa source), mises à jour progressives (sujet du projet 2), gestion de flotte (2 Edge seulement).
- Le placement Edge/Cloud de D5 n'est pas une réécriture de Kubernetes : il serait à écrire dans tous les cas.
- Risques de Kubernetes chez nous : trafic de contrôle sur le WAN mesuré ; expulsion des conteneurs d'un nœud injoignable après ~5 min par défaut ; ~1,6 Go pour un serveur k3s.
- Le banc d'essai devient une section du rapport (mesures et méthodologie).

#### D6 — Révision adoptée (2026-12-04)

Validée par Luciano le 2026-12-04. La version d'origine ci-dessus est gardée pour la trace ; cette révision la remplace là où elles diffèrent.

| Point | Décision | Raison |
|---|---|---|
| Orientation | **Alignement sur Kubernetes** | Outil standard et éprouvé : principe de D6 (garder l'outil éprouvé sauf gain démontré d'une alternative). L'attente du professeur pour Kubernetes est une **hypothèse de Luciano, non vérifiée** |
| Par défaut | **k3s** en **un seul cluster** : serveur au Cloud, agents sur les Edge. k3s est une distribution Kubernetes certifiée et allégée (un seul binaire, moins de mémoire) | Le plus léger des Kubernetes complets ; un seul cluster à administrer |
| Repli | **KubeEdge**, mesuré **seulement si k3s échoue** à la règle du banc | Conçu pour l'Edge, mais plus complexe et moins documenté |
| Docker Compose | **Retiré des candidats au déploiement** ; reste l'outil de développement (`docker-compose.dev.yml`) | Non standard pour le déploiement |
| Règle du banc | Écrite avant toute mesure dans [`spikes/s2-6-banc-k3s/README.md`](../spikes/s2-6-banc-k3s/README.md) : seuils validés par Luciano le 2026-12-04 ; compléments P1 à P7, deux précisions de méthode et amendements A à C validés le 2026-12-08 | Remplace la règle d'origine ci-dessus (seuil de trafic de contrôle désormais rapporté au volume vidéo nominal, plus au débit bridé) |
| Lieu de la décision (2026-12-08) | **k3d dans le Codespace** (1 serveur, 2 agents), avec une **charge témoin** (un segment factice toutes les 6 s par Edge) ; **confirmation sur VM** dès qu'il y en a ; si elle échoue, D6 est rouvert | Pas de VM pour l'instant ; le Codespace à 2 vCPU ne peut pas faire tourner 3 nœuds et deux pipelines ; le banc teste l'orchestrateur, pas Whisper. Le banc passe ainsi de S6-2 au sprint 2 (S2-6) |
| Trafic applicatif (2026-12-08) | Le trafic Edge → Cloud de l'application passe par **l'adresse du nœud Cloud et Nginx** (D3, D11), **pas par le réseau des pods** (flannel, le réseau virtuel que k3s tend entre les pods) | Garde le comptage des octets par destination (D8) et le mTLS de bout en bout (D9) ; sépare aussi le trafic de contrôle de Kubernetes du trafic applicatif dans les mesures |
| Résultat du banc (2026-12-17) | **k3s retenu** selon la règle, sans ajustement : 0 redémarrage et UID inchangés sur 5 coupures de 2 min et 5 de 15 min, plus grand écart 6,04 s ; trafic de contrôle 5,4 kbit/s au plus (seuil 23) ; coût au repos de l'agent 2,1 % d'un vCPU et 485 Mo au plus (seuils 10 % et 500 Mo). KubeEdge n'est pas mesuré. **Confirmation sur VM à faire**, coût au repos en priorité | Mesuré dans k3d (amendement A) sur la session cloud de l'agent D (≈ 4 vCPU, 16 Go, cgroup v1) : pas la machine du pire cas (D12). La mémoire n'a que 15 Mo de marge, surtout du cache de fichiers : elle peut échouer sur une VM de 4 Go en cgroup v2. Le témoin sans tolérance est évincé à chaque coupure de 15 min (~350 s) : les tolérances explicites sont indispensables. Détails et données brutes : [`spikes/s2-6-banc-k3s/`](../spikes/s2-6-banc-k3s/README.md#résultat-campagne-du-2026-12-16-au-2026-12-17) |
| Services sur k3s (2026-12-23, S5-4 b, #175, #196, agent A) | Ansible écrit un seul fichier de manifestes, appliqué par k3s (espace de noms `vidp`). Le rôle `images` passe en premier : chaque image est désignée par son empreinte et vérifiée par cosign, sinon tout s'arrête avant de toucher aux machines. Edge et caméra dans le même pod ; **tolérances sans délai** pour `unreachable` et `not-ready` ; Nginx sur le réseau de l'hôte, port 8443 ouvert aux seuls Edge ; secrets en fichiers 0600 ; images tierces par empreinte, tirées du registre public d'AWS. Variables d'essai de l'Edge par l'inventaire (`edge_env_essai`) et étiquette `services` pour ne rejouer que les services, vérification des images comprise | Tolérances : sans elles, le banc S2-6 a montré que l'Edge est évincé après 5 min de coupure. Registre d'AWS : mêmes images officielles que Docker Hub, sans limite de téléchargement anonyme. `kubectl set env` écarté : défait au passage suivant d'Ansible, l'inventaire reste la seule source |

**Risque identifié, à vérifier par la mesure** : pendant une coupure, le Cloud voit l'Edge « injoignable ». Selon le type de déploiement, Kubernetes peut supprimer les conteneurs de l'Edge au retour du réseau (par défaut, un pod d'un nœud injoignable est évincé au bout de ~5 min). Parades à évaluer : DaemonSet, tolérance « unreachable » sans délai, nœud désigné (les pods de l'Edge ne peuvent tourner que sur leur nœud).

**Options écartées**

| Option | Raison |
|---|---|
| Un k3s par site (un cluster sur chaque Edge) | Le cerveau Kubernetes (serveur) tournerait sur chaque Edge, déjà chargé ; trois clusters à administrer |
| KubeEdge d'emblée | Plus complexe, moins documenté ; gardé en repli |
| Compose en déploiement | Non standard |

### D8 — Observabilité et énergie (2026-11-20)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Métriques machine et conteneur | node_exporter (par VM), cAdvisor (par conteneur, working set = WSS) | — | Mesures « ressources » exigées |
| Métriques applicatives | Exposées par nos services : latences par étape, buffer, palier actif, décisions D5, pertes, rejets à l'ingestion | — | Relier les métriques aux SLO et aux incidents |
| eBPF | Exporteur eBPF : octets envoyés **par destination** (WAN vs observation), retransmissions TCP, temps d'aller-retour | eBPF décoratif | Mesurer les octets WAN sans le trafic de supervision ; expliquer la latence sous `tc` |
| Collecte | Prometheus en mode agent sur chaque Edge (journal sur disque, envoi différé) vers la machine d'observation ; débit d'envoi limité ; octets comptés à part | Prometheus central qui interroge les Edge | Sans agent, aucune métrique pendant la coupure ; même principe que notre buffer |
| Journaux | Fluent Bit avec buffer disque → Loki ; identifiant d'événement dans chaque message | — | Survivre à la coupure ; relier journaux et traces |
| Traces | **Horodatages maison** à chaque étape (capture, ingestion, transcodage/transcription, entrée buffer, chaque tentative d'envoi, réception Cloud, disponibilité web), plus palier et nombre de tentatives, transportés avec l'événement ; durées par étape exposées en métriques ; vue Grafana du parcours | OpenTelemetry + Tempo/Jaeger | Choix de Luciano : un composant de moins ; les horodatages traversent naturellement le buffer et la coupure ; export vers OpenTelemetry possible plus tard |
| Horloges | chrony sur toutes les machines ; écart résiduel mesuré et reporté comme incertitude | Supposer les horloges justes | Une latence Edge → Cloud dépend de deux horloges |
| Énergie : cadre | Norme SCI (ISO/IEC 21031:2024) : E par R, avec R = résultat utile (D1) | Définition maison | Exigence de Luciano : méthode reconnue |
| Énergie : estimation | E estimée par **deux** modèles reconnus, Cloud Carbon Footprint (linéaire, SPECpower) et Boavizta (profils non linéaires), à partir du CPU par conteneur et des coefficients du vrai processeur (`lscpu`) ; résultats présentés en encadrement ; conclusions retenues si les deux modèles classent les configurations dans le même ordre | Kepler (peu fiable sans RAPL, pensé pour Kubernetes) ; un seul modèle | Dans une VM, toute méthode reconnue est une estimation ; deux modèles concordants rendent les comparaisons robustes |
| Énergie : mesure réelle | Vérifier `/sys/class/powercap` sur les VM ; si les VM tournent sur un QEMU/KVM accessible, Scaphandre sur l'hyperviseur avec l'exportateur QEMU | — | Seule voie vers une vraie mesure ; dépend du prof |
| Périmètre énergie | Edge + Cloud ; machine d'observation mesurée mais exclue de l'énergie par résultat ; énergie du réseau non mesurée (limite déclarée) | — | L'observation est un coût de mesure, pas du système |
| Tableaux de bord | Grafana pensé pour la démo : retard par flux, buffer, palier actif, octets WAN, énergie par résultat | — | Rendre la perturbation et la récupération visibles |
| Métriques de l'Edge (2026-12-22, S4-1, #131, #145) | `/metrics` avec `prometheus-client` : découpeur, transcripteur et imports (#131, agent A) ; envoyeur, buffer, paliers, politique et audio (#145, agent B). Aucun libellé par vidéo ni par segment. L'étape « attente et envoi » est mesurée par `vidp_edge_sejour_secondes` (confirmation − `produit`). Les pertes sont exposées en jauge à partir des compteurs du buffer, pour survivre aux redémarrages | Libellés par vidéo | Trop de séries ; la vidéo reste dans les journaux |
| Métriques du Cloud (2026-12-22, S4-1, #133) | Préfixe `vidp_cloud_`, unités en secondes et en octets, une métrique par étape ; la file est comptée par l'API à partir de PostgreSQL ; les refus de réception sont comptés avec le code d'erreur du contrat | Compter la file dans chaque worker ; étiqueter par vidéo | La file serait invisible si tous les workers sont arrêtés, et comptée plusieurs fois ; trop de séries |
| Collecte (2026-12-22, S4-2 a, #146, agent A) | Un Prometheus 3.17.0 en mode agent par Edge, vers le Prometheus d'observation par *remote write* ; le Cloud est interrogé directement ; rétention de l'agent 24 h ; un *shard* et des lots de 500 échantillons (valeurs de départ, à mesurer avec l'eBPF) ; services d'observation sous le profil Compose `observation` | — | — |
| Octets par destination (2026-12-22, S4-2 b, #150, agent A) | Script bpftrace (tracepoints seulement) et petit exporteur Python, dans un conteneur dédié et privilégié ; octets au niveau IP par interface, source et destination, adresses ramenées aux noms de nœuds ; retransmissions TCP et `srtt` par paire de nœuds. Vérifié : 10 Mio envoyés, 10 497 120 octets comptés, en-têtes compris | `ebpf_exporter` de Cloudflare | Programmes en C à compiler, gain non démontré |
| Journaux (2026-12-22, S4-3, #151) | Fluent Bit (buffer disque de 512 Mo au plus) vers Loki (rétention 30 jours) ; libellés `job`, `service`, `node` (machine), `level` ; l'identifiant d'événement est filtré dans la ligne, pas indexé ; champ `host` (machine qui écrit) distinct du `node` de l'événement ; sur les VM, un Fluent Bit par machine, Loki désigné par `LOKI_HOTE` | — | Ses envois passent par le WAN bridé : leur débit est à mesurer avec l'eBPF |
| Horloges (2026-12-23, S4-2 c, #155, agent A) | chrony sur l'hôte de chaque machine ; l'observation sert de référence (serveurs d'Ubuntu si Internet, sinon `local stratum 10 orphan`), Edge et Cloud la suivent ; chrony_exporter 0.16.0 ; règles `vidp:horloge_erreur_max_secondes` (\|écart\| + dispersion + délai / 2) et `vidp:incertitude_delai_edge_cloud_secondes` (somme Edge + Cloud), **à reporter avec chaque délai** (D10) | chrony dans un conteneur ; chaque machine sur Internet | Le conteneur aurait besoin du privilège de régler l'horloge ; pas d'Internet à la démo (D12) |
| Énergie (2026-12-23, S4-4, #157) | Outil `observability/energie/energie.py` ; sources figées : Cloud Carbon Footprint `f584c54` (coefficients AWS par microarchitecture, mémoire 0,392 W/Go) et Boavizta `boaviztapi` 3.0.0 ; énergie répartie par conteneur selon sa part du CPU à chaque pas, le repos dans une ligne à part. Hypothèses déclarées : PUE 1, réseau non compté, fabrication non comptée, Boavizta suppose le processeur physique chargé comme la VM | — | **À faire en S5** : relever le vrai processeur des VM (souvent masqué dans une VM : le demander à l'hébergeur), sinon CCF prend sa moyenne et Boavizta ne peut pas être calé |
| Métriques sur les VM (2026-12-23, S5-4 c, #198, #202, agent A) | node_exporter et chrony_exporter en services systemd durcis sur toutes les machines ; Prometheus serveur sur l'observation, qui reçoit les agents ; un Prometheus agent par nœud k3s (cAdvisor du kubelet, applications du nœud, eBPF), toutes les séries étiquetées par le nom d'inventaire. Binaires officiels vérifiés par empreinte puis copiés depuis le poste de contrôle. Exporteur eBPF : un pod privilégié par Edge, image signée ; adresses lues dans `saddr` et `daddr` de `tcp:tcp_probe` | Champ `skaddr` du même point de traçage | `skaddr` n'existe pas dans le noyau 6.8 d'Ubuntu 24.04 (D12) : l'exporteur redémarrait en boucle sur VM (#202). Rien n'est téléchargé sur les machines (D12) |
| Journaux et tableaux de bord sur les VM (2026-12-23, S5-4, S4-5, #209, #212, #223, agents A et C) | **Loki** et **Grafana** en services systemd sur l'observation, hors du cluster (D6) ; **Fluent Bit** en DaemonSet sur les nœuds k3s, libellé `node` tiré du nom du nœud Kubernetes, comme Prometheus. Le tableau de la démo est provisionné depuis `observability/grafana/`, en lecture seule. Grafana n'écoute qu'en local : accès par tunnel SSH ; mot de passe administrateur dans Ansible Vault (`grafana_mot_de_passe`, `secrets.yml`). **Énergie** : le tableau en donne une estimation en direct (coefficients CCF du processeur moyen) ; seul `energie.py` produit le chiffre d'un essai | Grafana et Loki dans le cluster (ils dépendraient du Cloud, que l'observation doit pouvoir regarder tomber) | Observation indépendante de ce qu'elle observe (D2) ; aucun secret en clair (D9) |

### D9 — Sécurité (2026-11-20)

**Modèle de menace** (à reprendre dans le rapport)

Actifs : vidéos et transcriptions (« données sensibles ») ; intégrité des résultats ; secrets ; intégrité des mesures.

| Menace | Exemple | Parade |
|---|---|---|
| Écoute sur le WAN | Interception Edge → Cloud | mTLS (chiffrement) |
| Faux Edge | Une machine se fait passer pour Edge A | mTLS (certificat par Edge) + correspondance nœud / certificat |
| Edge compromis | Vol ou piratage d'un Edge exposé | Révocation de son certificat (liste de révocation lue par Nginx, #178) ; chiffrement du disque (selon mesure) |
| Image piégée | Image modifiée entre construction et déploiement | Signature cosign vérifiée, désignation par empreinte |
| Abus de la page publique | Requêtes massives, accès aux fonctions internes | Lecture seule, limitation des requêtes, pare-feu |
| Conteneur détourné | Faille dans ffmpeg ou Whisper | Non-root, lecture seule, droits noyau retirés |

**Décisions**

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Identité des nœuds | **mTLS** : notre autorité de certification générée par Ansible, un certificat par Edge, vérification dans les deux sens | Jeton secret par Edge | Choix de Luciano : « pour la sécurité, on ne lésine pas » ; identité forte, chiffrement du WAN, révocation individuelle |
| Révocation d'un Edge (2026-12-23, #178, agent D, tâche confiée par Luciano) | **Liste de révocation (CRL)** signée par notre CA, lue par Nginx (`ssl_crl`) : le certificat révoqué est refusé comme un certificat invalide (400, rien n'est transmis). `deploy/pki/pki.sh revoquer <dossier> <nœud> [<série>]` l'inscrit dans une base `openssl ca` (`index.txt`), refait `crl.pem`, met l'ancien certificat de côté et détruit sa clé ; le rôle `pki` (`-e '{"pki_revoquer": {"<nœud>": "<série>"}}'`) révoque, donne au nœud un certificat neuf, copie `crl.pem` sur le Cloud et conserve la base avec la CA (fichiers publics, à versionner). La série rend la demande idempotente. Liste valable 397 jours, refaite à chaque passage du rôle s'il lui reste moins de 30 jours. Après une révocation, le rôle `services` redémarre Nginx et l'Edge concerné (empreintes de `crl.pem` et du certificat dans leurs pods) | Nouvelle CA à chaque révocation ; OCSP | Une nouvelle CA oblige à redéployer tous les Edge, y compris un Edge injoignable pendant une coupure, qui serait alors refusé (conflit avec la résilience) ; OCSP demande un service en ligne de plus, sans gain pour 2 Edge. **Risque déclaré** : une liste absente ou périmée fait refuser tous les Edge par Nginx, d'où la régénération automatique et la vérification du rôle (`openssl verify -crl_check`) |
| Cohérence identité / données | Le Cloud vérifie que le nœud nommé dans l'identifiant d'envoi (D3) correspond au certificat présenté | — | Edge A ne peut pas envoyer au nom d'Edge B |
| Coût du mTLS | Octets supplémentaires comptés dans les octets WAN ; CPU mesuré | Supposer le coût négligeable | Méthode : mesurer |
| Secrets | Ansible Vault dans le dépôt ; secrets montés comme fichiers au démarrage ; jamais dans les images ni en clair dans Git ; secrets de GitHub Actions pour le registre ; certificats créés au déploiement | Secrets dans les images | Exigence « secrets externes » ; redéploiement sur les IP du prof |
| Conteneurs | Utilisateur non-root, système de fichiers en lecture seule sauf volumes prévus, droits noyau retirés | — | Contenir une faille de ffmpeg ou Whisper |
| Droits élevés | `tc` et eBPF dans des conteneurs dédiés avec seulement les droits nécessaires | Donner ces droits à tout le pipeline | Moindre privilège |
| Réseau | Pare-feu par machine : Cloud expose seulement HTTPS ; Edge n'accepte que la machine d'observation (métriques) ; SSH par clé uniquement | — | Réduire la surface d'attaque |
| Page publique | Lecture seule, aucune fonction d'administration ni d'envoi de fichier, limitation des requêtes par client | — | Page publique imposée par l'énoncé |
| Images | Analyse de vulnérabilités (Trivy) et SBOM dans GitHub Actions ; signature cosign ; vérification de la signature par Ansible avant lancement ; image désignée par son empreinte. **Précisé le 2026-12-23 (S5-3, #156)** : (1) **règle de blocage de Trivy** : une vulnérabilité **critique avec correctif** bloque la publication ; les autres sont comptées dans le résumé et le rapport complet est archivé ; (2) **signature sans clé** (voir la ligne suivante) ; (3) SBOM CycloneDX attaché en attestation signée ; (4) `deploy/images/verifier_image.sh` refuse une image non désignée par son empreinte, non signée par le workflow « Images » sur `main`, ou, avec `--sbom`, sans SBOM signé | Étiquette seule, sans vérification ; bloquer aussi les vulnérabilités sans correctif (rien ne permettrait de publier : 19 critiques sans correctif dans `edge`, dans Debian 12 et ffmpeg) | Exigence « images vérifiées » ; une règle qui bloque tout ne serait pas tenue |
| Signature des images (2026-12-23, S5-3, #156 ; tranche la piste de D12 du 2026-12-08) | **Signature cosign sans clé** : GitHub Actions remet au workflow un jeton d'identité (OIDC) ; Sigstore en tire un certificat de quelques minutes au nom du workflow « Images » de ce dépôt sur `main`, et la signature est inscrite dans le journal public Rekor. On vérifie donc *qui* a signé. **Hors ligne** (démo, D12) : image enregistrée par `cosign save` et racine de confiance Sigstore (`trusted_root.json`) copiée à l'avance ; la vérification n'a besoin d'aucun réseau (montré par la CI dans un conteneur sans réseau) | Paire de clés, avec la clé publique seule pour vérifier (piste du 2026-12-08) | Aucune clé privée à garder ni à faire tourner, aucun secret dans GitHub ; la signature prouve aussi quel workflow et quelle branche ont construit l'image. *Contre* : chaque signature est publique dans Rekor (le dépôt l'est aussi). *Risque* : la racine de confiance copiée doit être assez récente pour vérifier les signatures ; la recopier juste avant la démo |
| Chiffrement du disque des Edge | **Décidé par mesure**, comme D6 : mesurer le coût CPU, énergie et latence du chiffrement (LUKS) des seuls volumes sensibles (originaux, buffer) ; règle de décision à fixer avant la mesure | Décider sans mesurer | Choix de Luciano : mesurer d'abord |
| Emplacement de la clé du disque de l'Edge (**validé par Luciano le 2026-12-25**, proposé le 2026-12-24, #59, agent D) | **Clé scellée dans le TPM de la machine** (vTPM pour nos VM, `swtpm` sur l'hôte), LUKS2 sur un disque dédié aux seuls volumes sensibles (originaux, buffer), déverrouillé automatiquement au démarrage par `systemd-cryptenroll --tpm2-device=auto`. Le système de la VM n'est pas chiffré. Pas de liaison aux PCR, car nos VM n'ont pas de démarrage mesuré : déclaré. **Protège** contre la copie ou le vol du disque (ou de l'image de la VM) sans la machine, et contre un disque jeté. **Ne protège pas** contre le vol de la machine entière ni contre l'administrateur de l'hôte : risque résiduel déclaré, limité par la révocation du certificat de l'Edge (#178). **Sans TPM sur les machines de la démo**, le chiffrement n'y est pas activé, quel que soit le banc, et c'est déclaré | (1) Clé sur le même disque : ne protège de rien (glossaire, LUKS). (2) Clevis et Tang, serveur Tang au Cloud : un Edge qui redémarre pendant une coupure du WAN ne peut plus déverrouiller son buffer, donc ne capte plus et perd des données, ce qui contredit D4 (« rien n'est jeté ») ; la combinaison TPM **et** Tang (Shamir, seuil 2) a le même défaut, TPM **ou** Tang (seuil 1) revient au TPM seul. (3) Phrase secrète saisie ou poussée par Ansible au démarrage : même défaut, plus une intervention humaine à chaque redémarrage. (4) Code PIN en plus du TPM : protège contre le vol de la machine entière, mais bloque tout redémarrage sans opérateur | Seule option qui protège réellement contre un vol du disque **sans** dépendre du WAN au démarrage. La résilience (D4, D12) passe avant la protection contre le vol de la machine entière, qui reste couverte par la révocation |
| Vie privée | Vidéos de test enregistrées par nous, avec consentement ; limite déclarée pour un usage réel d'une page publique de vidéos | — | Page publique imposée |
| Nœud et certificat (2026-12-23, S5-1, décision de Luciano) | Sur l'entrée mTLS, Nginx compare le nœud de l'adresse au nom de nœud du certificat et répond lui-même `403 {"erreur": "noeud_certificat"}` s'ils diffèrent ; l'envoyeur le traite comme un refus définitif (état `refuse`), sans réessayer | L'API contrôle un en-tête posé par Nginx | Toucherait chaque route, et l'en-tête serait falsifiable par une requête qui contourne Nginx ; le certificat n'est lu qu'à un seul endroit |
| Autorité de certification, mise en œuvre (2026-12-23, S5-1, #167, agent B) | `deploy/pki/pki.sh`, appelé par le rôle Ansible `pki` : clés EC P-256, signatures SHA-256 ; CA valable 5 ans, certificats de 13 mois ; clé de la CA gardée dans `deploy/ansible/files/pki/`, chiffrée par Vault ; CN d'un Edge = nom d'inventaire = `EDGE_NODE_ID`. Entrée mTLS de Nginx sur le port 8443 ; 403 `noeud_certificat` (refus définitif) ; 400 sans certificat valide, réessayé par l'Edge. Révocation d'un Edge compromis : faite par #178 (ligne « Révocation d'un Edge ») | — | Durées : la CA couvre le projet et ses redéploiements ; 13 mois limite la vie d'un certificat volé |
| Droits des conteneurs du Cloud (2026-12-22, S5-2, #139) | Vérifiés sur les conteneurs lancés (`cloud/verifier_droits.py` : configuration et sonde interne), dans une CI dédiée qui charge aussi le modèle dans le worker durci ; une limite de processus (`pids_limit`) s'ajoute à « non-root, lecture seule » ; PostgreSQL est lancé directement sous `postgres`, sans capacité | Se fier à la seule configuration Compose | Elle ne prouve pas l'état réel : utilisateur du processus, propriété des volumes, capacités |

### D11 — Pile du Cloud (2026-11-20)

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Entrées | Proxy Nginx avec deux entrées séparées : HTTPS public (page, lecture HLS) et mTLS (API de réception des Edge) | Une seule entrée | Séparer le public des Edge (D9) |
| API | Python, FastAPI | Go | Même langage que le reste du projet ; quelques requêtes par seconde ; documentation automatique |
| Base de données | **PostgreSQL** : métadonnées, sous-titres, horodatages (D8), identifiants d'envoi avec contrainte d'unicité (D3) | SQLite au Cloud | Validé par Luciano : plusieurs écrivains simultanés (API, workers) ; outil standard adapté |
| Accès à la base (2026-12-15, décision de Luciano, PR #82) | SQL écrit à la main, psycopg 3, migrations numérotées appliquées au démarrage, **sans ORM** | SQLAlchemy + Alembic ; yoyo-migrations | SQLAlchemy cache le SQL alors que `SKIP LOCKED` et `ON CONFLICT` sont propres à PostgreSQL, et ses dépendances sont lourdes ; yoyo-migrations : dernière version en 2024, pensée pour psycopg2 |
| Schéma (validé le 2026-12-15, PR #82) | Une contrainte d'unicité par table (clé d'envoi) ; répliques des sous-titres en `jsonb` ; 200 ou 409 selon l'empreinte SHA-256 du JSON canonique ; listes HLS écrites en fichiers à chaque `PUT`. File de travaux `SKIP LOCKED` conçue, créée en S3 (migration 0002) avec la table de l'audio | Une table générique des réceptions | Détail dans la PR #82 |
| File de travaux | Table PostgreSQL avec `FOR UPDATE SKIP LOCKED` ; durée limite par travail, puis remise en file | Redis, RabbitMQ | Pas de composant de plus ; un worker qui plante laisse sinon un travail « en cours » indéfiniment |
| Stockage des vidéos | Segments HLS sur un volume de fichiers servi par le proxy, derrière une couche d'accès au stockage dans le code | MinIO / S3 d'emblée | Pas de service de plus ; passage à S3 possible sans réécriture (piste pour Terraform si le prof fournit AWS) |
| Listes HLS | Construites par le Cloud au fil de l'eau : une par résolution + une liste maîtresse ; seulement la suite continue de segments depuis le début ; ligne de fin à la fin de la vidéo | — | Lecture pendant le traitement (D1) |
| Bascule 360p/480p | **Correction de D1 validée** : prototyper tôt avec hls.js la substitution du segment 360p dans la liste 480p (marque de discontinuité) ; repli : 480p proposé jusqu'au dernier segment 480p continu. **S0-3 (2026-12-01) : option A retenue** : la liste 480p porte le segment 360p à la place du 480p manquant, encadré de `#EXT-X-DISCONTINUITY` ; segments MPEG-TS ; lecture continue dans Chrome et Firefox (12/12 essais) ; WebKit saute ~0,17 s au retour en 480p ; Safari non testé. **Mise en œuvre (S3-3, 2026-12-22, #22)** : substitution seulement quand le 360p a au moins 2 segments d'avance (`CLOUD_HLS_AVANCE_SUBSTITUTION`, valeur de départ non mesurée), car l'Edge envoie le 360p avant le 480p ; une entrée publiée reste figée (RFC 8216, 6.2.1 : une liste EVENT ne fait que grandir) ; `480p/complet.m3u8` (VOD) proposé aux nouveaux spectateurs quand tout le 480p est arrivé ; détail : INTERFACES.md, section 9 | Supposer la bascule automatique ; balise GAP | Un lecteur change de qualité selon le débit, pas selon la présence des segments ; prise en charge inégale des discontinuités (bug WebKit sur plusieurs résolutions dans une liste) et de GAP |
| Export | Sous-titres en SRT et WebVTT générés depuis la base | — | Fonction demandée |
| Export : mise en œuvre (S2-5, PR #98, 2026-12-17) | SRT et WebVTT reprennent les répliques de la transcription de F5 : version finale d'un bloc si elle existe, sinon le brouillon ; blocs sans voix exclus. SRT servi en `application/x-subrip` (pas de type MIME officiel), WebVTT en `text/vtt`. Le front peut pointer sur ces adresses ; la même adresse `.vtt` peut servir de piste `<track>` | — | Même règle que la page : un seul texte affiché et exporté |
| HTTPS public | Certificat Let's Encrypt pour adresse IP (160 h, renouvellement automatique) ; à vérifier sur les machines de démo (joignables depuis Internet ?) ; repli : certificat auto-signé | Certificat auto-signé d'emblée | Pas de nom de domaine à la démo ; éviter l'avertissement du navigateur |
| Workers | Conteneurs séparés de l'API, alimentés par la file PostgreSQL : Cloud-only, flux déportés, retranscription ; nombre et limites CPU par configuration | Traitement dans l'API | Capacité mesurable ; l'API reste réactive |
| Envoi brut | Pour Cloud-only et déport, l'Edge envoie les segments bruts par la même API, mêmes identifiants et confirmations | Canal séparé | Un seul mécanisme |
| Envoi de l'audio et du brut : contrat (2026-12-22, décision de Luciano, #20, PR du #114) | Audio des blocs en **Opus** (Ogg, mono, 24 kbit/s), variante `opus`, `PUT /api/v1/audio/{node}/{video}/{bloc}` ; ordre d'envoi **vidéo, sous-titres, 360p, audio, 480p** ; audio suspendu dès le palier 1. Brut du mode Cloud-only : **morceaux de l'original** par l'appel des segments (variante `original`) ; champ **`traitement`** (`edge` par défaut, ou `cloud`) dans `video.json`. Au Cloud, chaque travail porte la clé de l'envoi (`…/<bloc>/opus`, `…/<n>/original`) ; les morceaux de l'original n'entrent jamais dans les listes HLS. Détail dans [INTERFACES.md](INTERFACES.md), sections 5 et 7 | WAV brut (≈ 11 % du volume vidéo) ; réutiliser la clé du WAV ; audio avant le 360p ; chemin séparé pour le brut ; audio par l'appel des segments (option de l'agent C : logique HLS, autre numérotation) | Volume WAN faible (D7) ; extrait utile d'abord (D1) ; un seul mécanisme (D11). Parties Edge codées par l'agent B, partie Cloud dans S3-1 (agent C) |
| Interface web | **Révisé le 2026-12-11 (décision de Luciano)** : le Cloud expose une **API de lecture en JSON** ; le front est une application **React** développée à part, compilée à l'avance (sans CDN, D12) et servie par Nginx sur la même origine que l'API ; contrat dans [INTERFACES.md](INTERFACES.md), section 8. Option écartée par cette révision : pages générées par le serveur + htmx, car Luciano veut un front souple et moderne, développé indépendamment du Cloud ; la raison d'origine (pas de chaîne Node.js) ne vaut plus que pour les images du Cloud, le front étant compilé hors des VM. Ancien texte : Pages générées par le serveur (FastAPI) + **Tailwind CSS** (exécutable autonome, sans Node.js) + **htmx** (mises à jour partielles, interrogation régulière) + hls.js **Mise en œuvre (front #148, 2026-12-22, S1 complet)** : Vite, React, TypeScript, Tailwind CSS, hls.js (version allégée), React Router, polices Fontsource incluses, tests Vitest ; dossier `front/`, CI dédiée ; en développement, Vite relaie `/api` et `/media` vers le Cloud (une seule origine, comme en déploiement). Le lecteur lit `maitre.m3u8`, et la frise des segments lit aussi les listes de variantes (INTERFACES.md, section 9, corrigée par #152). | React ou équivalent (option retenue le 2026-12-11) | Validé par Luciano : la beauté dépend du design, pas de l'outil ; nos besoins sont une liste, un état, un lecteur, une transcription ; pas de chaîne Node.js ni d'image de plus. Risque : le soin du design repose sur nous → maquette des écrans possible avant le code |
| File de travaux, mise en œuvre (2026-12-22, S3-1, #119) | Migration 0002 ; travail unique par `(type, cle)` ; prise par `FOR UPDATE SKIP LOCKED` avec échéance, un travail expiré est remis en file par le prochain worker ; échec réessayé après 30 s, attente doublée à chaque prise jusqu'à 600 s, puis `echec` après 3 prises ; le résultat d'un worker qui a perdu son travail est ignoré ; garantie « au moins une fois », donc traitements idempotents. Workers : `python -m cloud.worker`, même image que le Cloud, types par `CLOUD_WORKER_TYPES`, durée limite 300 s | Réveil par `LISTEN/NOTIFY` ; prolonger l'échéance pendant le traitement | L'interrogation toutes les 2 s est plus simple et suffit pour des travaux de plusieurs dizaines de secondes ; un traitement bloqué garderait son travail indéfiniment |
| Éléments reçus pour traitement (2026-12-22, #124, décision de Luciano) | Table `recus` à part, de même forme que `segments` (migration 0003) ; fichiers dans le volume de travail, jamais servis ; `segments` reste la liste exacte de ce qui est publié ; champ `traitement` enregistré dans `videos` | Élargir `segments` | Chaque lecture devrait filtrer le brut, et un oubli le publierait |
| Mode Cloud-only, mise en œuvre (2026-12-22, #124, #127, #128) | Un travail par morceau de l'original : le morceau *n* est transcodé en segments *n* (réglages du découpeur de l'Edge) et publié comme un segment reçu ; blocs audio de 30 s assemblés à partir des morceaux, préparés quand le préfixe contigu les couvre, puis retranscrits comme en Edge-first ; `PUT …/fin` en traitement `cloud` met en file les derniers blocs. Seulement pour le direct (un import n'a pas de morceaux d'original) | Retranscrire chaque morceau de 6 s ; recouper les morceaux en segments de 6 s exactement ; numéroter les blocs sur la grille du temps sans tenir compte des reprises | Couperait des phrases et changerait le découpage par rapport à Edge-first ; plus complexe sans besoin ; découpage différent de l'Edge et collisions de numéros après une reprise. `dernier_segment` vaut en traitement `cloud` le numéro du dernier morceau de l'original (décision de Luciano, 2026-12-23). **Reste ouvert** : rétention du volume de travail (jamais vidé) |

### D10 — Protocole expérimental (2026-11-20)

| Point | Décision | Raison |
|---|---|---|
| Chronologie d'un essai | Chauffe (exclue) → régime nominal → perturbation → récupération → retour au nominal ; heures de chaque phase et de `tc` enregistrées | Chronologie des incidents exigée ; la chauffe gonflerait les premières latences |
| Perturbations | Celles de l'énoncé (coupure de 2 min, 5 et 10 Mbit/s) + balayage du débit (10, 5, 3, 2, 1 Mbit/s) + **délai de 100 ms, 1 % de pertes, et leur combinaison** (ajout validé par Luciano, repris de la liste du projet 3) | Le prof fera varier le débit ; sous 2,3 Mbit/s les paliers entrent en jeu ; délai et pertes enrichissent le rapport |
| Taille des échantillons | p99 rapporté seulement avec au moins ~1 000 événements ; sinon dit explicitement, intervalle large ; pas de flux ajoutés pour gonfler les nombres | Segments : ~1 000 en 50 min ; sous-titres : ~1 000 en 4 h par configuration ; ajouter des flux changerait le régime mesuré |
| Répétitions | Au moins 5 essais indépendants par configuration | Variabilité des VM |
| Intervalles | Bootstrap **par essai entier** (pas par événement) | Les événements d'un même essai sont corrélés (tous en retard pendant la coupure) ; un bootstrap par événement donnerait des intervalles trop étroits |
| Comparaisons | Mêmes vidéos, mêmes machines, essais alternés (A, B, A, B…) ; intervalle de la **différence** | Neutraliser la dérive des VM dans le temps |
| Pré-enregistrement | Définitions et règles de décision écrites avant la mesure : pertes = produits − reçus une seule fois (cible 0) ; backlog = taille du buffer dans le temps (octets, éléments) ; temps de reprise = du rétablissement du lien jusqu'à un retard < p95 nominal pendant ≥ 60 s ; volume évité = octets Cloud-only − octets de la configuration, mêmes vidéos | Ne pas ajuster les règles selon les résultats |
| SLO | Fixés après la mesure du régime nominal (ex. p99 nominal + marge), puis figés ; ex. « 99 % des sous-titres visibles en moins de X s » | Une violation n'existe que par rapport à un objectif ; nécessaire pour la démo |
| Automatisation | Un script unique par essai : applique `tc`, lance la charge, horodate les phases, exporte les données | Reproductibilité ; essais de nuit |
| Pannes de test (S2-4, PR #96, 2026-12-17) | Coupure par nftables, débit par `tc tbf`, dans des espaces de noms réseau de test. Le noyau de la VM de développement n'a pas `netem` ; les VM Ubuntu 24.04 l'ont : **`netem` pour les essais mesurés** | Ne pas modifier le réseau de la machine (CLAUDE.md) |
| Test de bout en bout de la coupure (PR #104, 2026-12-17) | Coupure de 2 min d'un Edge par `docker network disconnect` (sans `tc`), dans le test de bout en bout : prouve le comportement (rien de perdu, numéros sans trou, pertes à 0), **sans rien mesurer**. Les essais mesurés gardent `tc`/`netem` et le protocole ci-dessus | Test fonctionnel du livrable S2, distinct de l'essai mesuré |
| Données brutes | Un dossier par essai (horodatages par événement, export des métriques, journaux, configuration, version du code et empreintes des images), versionné dans le dépôt | Exigé par l'énoncé |
| Menaces sur la validité | Listées dans le rapport : variabilité des VM, écart d'horloge, `tc` sur VM ≠ vrai WAN, coût de l'observation (mesuré une fois avec et sans monitoring) | Honnêteté méthodologique |
| Plan des essais de S6 (2026-12-23, #166, agent D) | Écrit dans PROTOCOLE.md avant toute mesure : caméra sur la machine de l'Edge ; perturbation sur `edge-a` seul, `edge-b` témoin ; modes CO, EF (déport rendu impossible par un seuil inatteignable), HY ; phases chauffe 5 min, nominal 10, perturbation, récupération ≤ 15, retour 5, vidange ≤ 30 ; ordre des 45 essais tiré au hasard par blocs (graine 20261223) ; calcul de chaque grandeur depuis les tables et métriques existantes ; WER des sous-titres par boucle complète ; SLO = borne haute du p99 nominal × 1,5, figés avant l'analyse des perturbations ; critères d'invalidité ; règle de décision des seuils de D5. **Validés par Luciano le 2026-12-23 (#173)** : la perturbation P4 (Edge surchargé, lien bon, priorité 1 bis, 10 essais) et le WER par boucle complète (précision de « résultat utile », D1) ; *options écartées* : essais nominaux à part (le régime nominal de chaque essai suffit) ; WER par bloc (références non datées, S0-1 ter le calcule par passage entier) ; brouillon compté comme résultat utile (il ne tient pas les 20 %) | Sans P4, la priorité 1 ne distingue pas l'hybride d'Edge-first : le déport n'a lieu que si l'Edge est débordé avec un lien bon. Budget révisé : ≈ 30 h de machines attendues pour la priorité 1, 56 h au pire, au lieu de 19 h |
| Temps de reprise, règle révisée (2026-12-23, #188, décision de Luciano, avant toute mesure) | Seuil = p95 des retards maximaux des fenêtres glissantes de 60 s du régime nominal du même essai ; reprise = premier instant t après le retrait où le retard maximal sur [t, t + 60 s] ne dépasse pas ce seuil ; la fenêtre doit finir dans les 15 min de récupération. Options écartées : médiane sur 60 s sous le p95 (reprise déclarée trop tôt) ; maximum nominal comme seuil (sensible à un seul point aberrant) | Ambiguïté trouvée par l'agent B sur données synthétiques, avant toute mesure : le retard en dents de scie (segments de 6 s) dépasse son propre p95 environ 5 % du temps, donc l'ancienne règle (« sous le p95 nominal pendant 60 s ») notait « non repris » même un retour parfait. Comparer des maxima de fenêtres de même durée est juste par construction |
| Campagne en sessions (2026-12-23, #207, avant toute mesure) | Sessions de 4 à 5 h dans des Codespaces neufs, déployés depuis le commit de la campagne. L'ordre tiré reste celui du point 5 ; l'état de la campagne est lu dans les dossiers d'essais (`TERMINE`, `INVALIDE`), un dossier coupé devient `INVALIDE` « interrompu » ; aucun essai lancé s'il peut dépasser la fin de la session (75 + 10 min) ; données poussées après chaque essai ; hôte et épinglage des VM enregistrés ; effet de session contrôlé par des analyses de sensibilité fixées d'avance. Estimation (pas une mesure) : 10 à 11 sessions, 18 à 20 au pire, sur les comptes de 2 ou 3 membres. *Options écartées* : un fichier d'état séparé (il pourrait diverger des dossiers) ; un essai de chauffe à chaque session (chaque essai a déjà sa remise à zéro et 5 min de chauffe) | Le disque d'un Codespace disparaît avec lui ; un bloc de 9 essais (6 à 7 h) ne tient pas dans une session, donc l'hôte peut changer au milieu d'un bloc : l'effet doit être visible et contrôlé, pas ignoré |
| Test de charge du Cloud à deux flux (2026-12-23, T5, #221, agent D, avant toute mesure) | Règle écrite dans PROTOCOLE.md, section « Test de charge du Cloud à deux flux ». Un injecteur (agent C) rejoue depuis `edge-a` les sorties d'un vrai Edge EF au rythme d'un ou de deux flux (C1, puis C1 et C6). 5 paires 1F / 2F, ordre tiré (graine 202612233) ; 20 min de charge mesurée. Questions : A, la file de retranscription tient-elle deux flux (pente de la file, intervalle contenant 0 = stable) ; B, la saturation du worker retarde-t-elle la vidéo (p95 de la durée d'envoi du 360p, marge max(1 s ; 10 %)). Si B échoue, débat sur une limite de CPU du worker. Prévision écrite d'avance : la file ne tiendrait déjà pas un flux (52 s par bloc de 30 s sur 2 vCPU, S0-1 ter). *Options écartées* : une vidange mesurée (les pertes sont mesurées par la campagne ; elle doublerait la durée) ; deux nœuds distincts (la charge du Cloud n'en dépend pas, et ils sont couverts par les répétitions de la démo) | Avec un seul Edge mesuré (#207), le comportement du Cloud à deux flux n'est plus couvert par la campagne, alors que c'est le cas de la démo dès 3 machines |
| Script d'essai pour la campagne à un seul Edge (2026-12-23, #225, #230, #232, agent B) | La liste des Edge d'un essai vient de la configuration du pilote ; `edge-a` seul par défaut. **Reprise entre sessions** (point 13) : état lu dans les dossiers (`TERMINE`, `INVALIDE`), essai coupé marqué « interrompu », plan suivi bloc par bloc, essais invalides après les jamais tentés, `--fin-session`, `session.json`, dossiers poussés sur la branche de la campagne. **Décomposition du retard** (point 6) dans l'analyseur. Ajouts reportés dans le protocole le 2026-12-24, avant toute mesure (#240) : arrêt de la session après deux échecs du même essai (règle 10) ; remise à zéro comptée dans la marge de fin de session (10 min par défaut, puis la valeur relevée à T6 : **reste à reporter dans le script**) ; fichiers qui ne recommencent pas la campagne ; refus de démarrer si l'épinglage diffère ; précisions de la décomposition (derniers `produit` et `recu` des morceaux couvrants en CO). Pas d'inventaire Ansible écrit à la main pour la forme de la campagne : celui de Terraform sert | Les ajouts viennent du code, écrit avant toute mesure ; ils sont reportés au protocole pour qu'il reste la référence |
| S6-4, taille du modèle et VAD (2026-12-23, #214, #235, agent C) | Règle de décision **validée par Luciano le 2026-12-23, avant la mesure** (`spikes/s6-4-modeles-vad/README.md`) : VAD retiré seulement s'il augmente nettement le WER de C1 (plus de 2 points, borne basse) ; small gardé à l'Edge sauf si tiny ou base tient le WER (au plus 2 points au-dessus de small), ne dégrade pas C6 et coûte nettement moins de CPU ; medium et turbo au Cloud rapportés sans nouvelle décision. Mesure dans le Codespace de 4 cœurs de Luciano, avec les vidéos de `experiments/videos.md`. *Option écartée* : GitHub Actions (vidéos hors du dépôt ; une voix de synthèse ne vaut rien pour le WER ni pour le VAD) | Les vidéos réelles ne peuvent pas quitter les postes du groupe |
| Budget de temps | Inconnu → **« faire avec ce qu'on a »** (choix de Luciano) : commencer à mesurer tôt sur les moyens disponibles (poste, Codespace) pour la mise au point ; mesures finales sur les vraies VM ; exécution par ordre de priorité | Machines et date limite inconnues |
| Script d'essai et analyse (2026-12-23, S6-1, #192, #194, #200, agent B) | `python -m experiments.essai` lance un essai, ou `campagne --priorite 1` ou `1bis` dans l'ordre tiré ; `python -m experiments.analyseur nominal`, puis `complet --slo-segment …`, refusé tant que les SLO ne sont pas figés. P1 = table nftables à part, chaîne `forward` comprise (trafic des pods) ; P2 et P3 = `tc netem rate` ; P4 = `stress-ng` désigné par empreinte. **Retrait planifié sur l'Edge avant l'application** (`systemd-run`). Récupération arrêtée à la reprise calculée en direct, **avec le même code que l'analyse**. Pilote Compose (`nsenter` dans l'espace de noms de `edge-a`, jamais sur la machine) et pilote k3s (SSH ; remise à zéro par répliques à 0, `TRUNCATE`, PVC supprimés ; tunnel SSH vers l'observation). Un test vérifie que l'ordre du point 5 sort bien de la graine. Un essai `INVALIDE` est relancé après son bloc | Retrait planifié sur l'Edge : une coupure ne doit pas empêcher son propre retrait. Même code en direct et en analyse : la phase s'arrête selon la règle même qui produit le résultat. `nsenter` : règle de CLAUDE.md sur `tc` |

Ordre de priorité des mesures :
1. Les 5 scénarios obligatoires, 5 répétitions.
2. Balayage du débit, délai, pertes et combinaison.
3. Comparaisons : orchestrateurs (D6), chiffrement (D9), VAD et énergie, tailles de modèle et WER (D7), politiques d'ordre d'envoi (D4), coût du mTLS.

Ordre de grandeur : 3 modes × 3 perturbations × 5 répétitions × 25 min ≈ 19 h de machines pour le seul premier niveau.

Point à trancher avant la mesure du chiffrement : **où est la clé**. Sur le même disque, le chiffrement ne protège pas d'un vol. Avec une clé fournie par le réseau au démarrage (principe Clevis/Tang), un Edge qui redémarre pendant une coupure WAN ne peut plus déverrouiller ses données : conflit avec la résilience. Avec une puce TPM (ou vTPM de la VM, si disponible), la clé reste locale mais liée à la machine. À examiner avec la mesure. **Tranché le 2026-12-25 (#59, validé par Luciano)** : clé scellée dans le TPM (D9, ligne « Emplacement de la clé »), règle du banc dans PROTOCOLE.md, section « Banc du chiffrement du disque de l'Edge ».


### D12 — Hypothèse de pire cas sur les machines (2026-12-04)

Décision de Luciano : on ne pose pas la question au professeur ; **on construit pour le pire cas**, et le système doit mieux se comporter si les machines sont meilleures.

| Point | Hypothèse | Raison |
|---|---|---|
| Machines | Chaque VM a **2 vCPU et 4 Go** de mémoire | Pire cas plausible ; c'est aussi le Codespace où les spikes ont été mesurés |
| Nombre de machines | Repli sur 3 ou 2 machines selon D2 (rôles = groupes Ansible). **Mesures de S6 (2026-12-23, #207)** : un Edge et un Cloud mesurés, plus une petite VM d'observation, dans un Codespace (D2) | Déjà prévu par D2 |
| `tc` | Appliqué sur **toute la carte réseau de l'Edge** : le trafic vers l'observation est aussi bridé | Pire cas pour la démo. **Écart avec D2** (« `tc` ne bride que le trafic vers le Cloud ») : D2 est mis à jour en conséquence |
| Dates | Les dates des sprints sont indicatives ; l'ordre fait foi | Date limite inconnue |
| Système (ajouté le 2026-12-08) | **Ubuntu 24.04 LTS** sur toutes les VM | Le système le plus documenté pour k3s ; noyau récent (6.8) pour eBPF |
| Accès root (ajouté le 2026-12-08) | **Accès root (sudo) supposé** sur toutes les VM | `tc`, eBPF et k3s l'exigent. Sans root, l'énoncé est infaisable : c'est une **hypothèse non contournable**, déclarée comme telle |
| Internet (ajouté le 2026-12-08) | **Aucun accès Internet à la démo** | Pire cas. Le plan B de D6 (images exportées et copiées par Ansible, modèles inclus) devient le **chemin principal** et doit être testé |
| Terraform (ajouté le 2026-12-08) | Terraform crée **nos VM de test** ; si les VM de démo sont fournies, **Ansible seul** | Les rôles restent des groupes Ansible (D2), donc le déploiement ne dépend pas de qui a créé les machines |
| Cloud en 4 Go (ajouté le 2026-12-22, débat #58) | **Cloud complet** (serveur k3s, PostgreSQL, API, Nginx) **et un seul processus de retranscription large-v3-turbo** sur la VM de 4 Go | Mesure S3-0, 5 passages par essai : mémoire de travail max 2,44 Gio (EPYC 7763) et 2,88 Gio (Xeon 6975P-C), sous le seuil de 3,6 Gio ; aucun arrêt faute de mémoire. Option D (retranscription désactivée) écartée. À confirmer sur la VM réelle (S5-4) ; si la règle y échoue, retour à D |
| VM de test (2026-12-23, S5-4 c1, #190, agent A) | Terraform sous **KVM/libvirt** (gratuit, sur un poste Linux ou une machine de CI GitHub) ; 4 VM de 2 vCPU et 4 Go par défaut ; réseau sans route vers Internet en option (`internet = false`) ; inventaire Ansible généré. Un job de CI déploie sur 3 VM et vérifie l'agent k3s sur une autre VM, chrony et le pare-feu entre machines, et un envoi mTLS réel. Un fournisseur payant ne sert qu'avec l'accord de Luciano | Les VM de la CI sortent encore vers Internet pour tirer les images : l'essai sans Internet est la partie c2. Ces VM partagent les cœurs de la machine hôte : elles servent à vérifier le déploiement, pas à mesurer |
| Codespace et 2 machines (2026-12-23, T3, #226, agent A) | `codespace.tfvars` (D2, révision #207) et épinglage selon `lscpu` (`epinglage.py`) ; `preparer_hote.sh` prépare le Codespace. Deux variantes de la CI : la forme de la campagne, avec le **Cloud en 4 Go**, et une démo à **2 machines** (observation sur le Cloud). Sur la machine du job (AMD EPYC 9V74, 2 cœurs à 2 fils), l'épinglage s'est appliqué (`edge-a` sur 0-1, `cloud` sur 2-3). Cloud en 4 Go : 2 retranscriptions turbo faites, aucun `OOMKilled` ni « out of memory » : **vérification de fonctionnement, pas une mesure** ; #58 reste ouverte jusqu'à la répétition (T6) | La virtualisation imbriquée est prouvée sur les machines de GitHub Actions, pas sur Codespaces : sans `/dev/kvm` dans le Codespace, le plan de la campagne est à revoir (à vérifier à T6) |
| Déploiement sans Internet (2026-12-23, S5-4 c2, #237, agent A) | **Réel et testé en CI** : images copiées par skopeo puis importées dans containerd, miroir Docker Hub de secours ; paquets copiés en `.deb`. k3s exige une route par défaut : sur le réseau de la démo, prévoir une passerelle, même sans Internet. **Avant la démo** : lancer `site.yml` une fois avec Internet pour remplir le cache, puis garder `deploy/ansible/.cache` (les `.deb` de `noble-updates` peuvent disparaître du dépôt Ubuntu : c'est le cache qui fait foi) | Pire cas « pas d'Internet à la démo » (D12, 2026-12-08) |
| Redéploiement chronométré (2026-12-23, S5-4 c3, #239, agent A) | `deploy/redeployer.py` détruit les VM (non chronométré), puis chronomètre la création des VM, `site.yml` et le premier segment accepté de chaque Edge ; un dossier au format d'un essai dans `experiments/runs/` (`TERMINE` ou `INVALIDE`, aucun secret). Le cache du poste de contrôle doit être rempli avant. **Les durées relevées par la CI ne sont pas une mesure** (machine partagée de GitHub) : le chiffre du rapport viendra d'une répétition (T6 ou S7-2) | Démo : « redéployer en quelques minutes » (énoncé, page 11) |

**Conséquences**
- **D7** : dans le pire cas, la retranscription au Cloud avec le modèle retenu, **large-v3-turbo**, **ne suit pas 2 flux en temps réel**. Mesure de S0-1 ter (PR #47, C1, Xeon 8370C) : ≈ 110 s de CPU par minute d'audio, soit **≈ 3,7 vCPU pour 2 flux** (calcul à partir de la mesure), sur 2 vCPU qui partagent un cœur physique. Elle fonctionne donc comme une **file d'attente** : le retard des sous-titres définitifs est **affiché et déclaré** ; le brouillon de l'Edge reste visible en attendant.
- **D8** : les métriques restent conservées localement sur l'Edge (Prometheus en mode agent), donc rien n'est perdu pendant le bridage ; mais le trafic d'observation consomme une part du débit bridé (à mesurer, et à soustraire du débit utile).
- **Mémoire au Cloud** (risque **mesuré le 2026-12-22 par S3-0 : option A**, voir la fin de ce point) : le modèle retenu par S0-1 ter, **large-v3-turbo**, a utilisé **2,2 à 2,7 Go par processus** selon le processeur (Xeon 8370C et 8573C) ; sur le Codespace (2 vCPU = 1 cœur), il met **environ 52 s par bloc de 30 s** et demande **environ 3,7 vCPU pour 2 flux** (calcul à partir de la mesure). Détail : « Résultat de S0-1 ter » dans D7 et README de [S0-1 bis](../spikes/s0-1b-whisper-corrections/README.md). Sur une VM Cloud de 4 Go, avec PostgreSQL, l'API et le serveur k3s, la marge est faible ou nulle. **La règle de S0-1 ter n'est pas modifiée** à cause de ce risque. Un débat dédié, « déploiement du Cloud en pire cas » (issue #58), sera ouvert **après la conclusion de S0-1 ter**. Options : whisper.cpp, modèle plus petit, retranscription désactivée en pire cas. **Résultat (2026-12-22)** : le Cloud complet avec un processus turbo reste à 2,32-2,88 Gio de mémoire de travail selon le processeur (seuil de 3,6 Gio), sans arrêt faute de mémoire, d'où l'**option A**. Le temps de calcul dépend aussi fortement du processeur : 37-39 s par bloc de 30 s sur un EPYC 7763, 16,4-16,6 s sur un Xeon 6975P-C (2 CPU dans les deux cas). Le retard de retranscription reste donc affiché (D7). Les deux chiffres sont à confirmer sur la VM Cloud (S5-4).
- **Sans Internet** (ajouté le 2026-12-08) : tout ce qui se télécharge doit être apporté par Ansible et testé hors ligne : images des services (avec les modèles), binaire et images de k3s (installation « air-gap », c'est-à-dire sans réseau extérieur), paquets du système. Le redéploiement par registre (GHCR) reste la voie normale de développement ; la voie par copie est celle de la démo, et elle est chronométrée (D6).
- **Points touchés par « sans Internet », à trancher plus tard** (pas tranchés ici ; pistes à évaluer ajoutées le 2026-12-08) :
  - **Certificat HTTPS public** (D11) : Let's Encrypt demande Internet. *Piste à évaluer* : **notre CA** (celle du mTLS, D9) signe aussi le certificat de la page publique ; le navigateur de la démo doit alors faire confiance à cette CA.
  - **Vérification des signatures cosign** (D9) : par défaut, cosign consulte un registre public de transparence (Rekor, un journal en ligne où chaque signature est inscrite). *Piste à évaluer* : vérification avec **la clé publique seule**, sans registre de transparence. **Tranché le 2026-12-23 (#156)** : signature **sans clé** plutôt que paire de clés, vérifiée hors ligne avec l'image enregistrée par `cosign save` et la racine de confiance Sigstore copiée à l'avance (D9, ligne « Signature des images »).
  - **Source de temps de chrony** (D8) : sans Internet, pas de serveur de temps public. *Piste à évaluer* : **la machine d'observation** sert de source de temps locale aux autres machines. **Tranché le 2026-12-23 (#155)** : c'est ce qui est mis en œuvre (`local stratum 10 orphan` sans Internet ; D8, ligne « Horloges »).
- Énergie : sans accès supposé à l'hyperviseur, l'énergie est estimée selon SCI (D8) ; Scaphandre seulement si un accès apparaît.

### S1-a — Source vidéo et découpage sur l'Edge (2026-12-08)

Décision de Luciano du 2026-12-08, au début du sprint 1. Elle précise D1 (source) et complète D7 (transcodage : trois sorties au lieu de deux).

| Point | Décision | Options écartées | Raison |
|---|---|---|---|
| Caméra simulée | **MediaMTX** (serveur RTSP) rediffuse nos vidéos **en boucle à vitesse réelle** ; l'Edge s'y connecte comme à une **caméra IP**. **RTSP par TCP** | Lecture directe d'un fichier par l'Edge | Pas réaliste ; aucune panne de caméra testable. TCP (raison proposée, à confirmer par Luciano) : pas de paquets perdus entre la caméra et l'Edge, qui fausseraient les mesures |
| Découpage | **Un seul ffmpeg** sur l'Edge, **trois sorties** : HLS 360p et 480p (segments de 6 s, réglages de S0-4 : `veryfast`, CRF 23 plafonné à 800 et 1 500 kbit/s, image clé toutes les 2 s) et **audio 16 kHz mono en blocs de 30 s** | Deux ffmpeg (un pour la vidéo, un pour le son) | Un seul décodage ; vidéo et sous-titres sur **la même horloge**, sans recalage des sous-titres |
| Arrêt de ffmpeg | **Relancé automatiquement** s'il s'arrête | — | Une coupure de la caméra ou un plantage ne doit pas arrêter l'Edge |
| Direct | La caméra simulée émet du **H.264 ≤ 720p**. **Hypothèse déclarée** : les caméras IP se règlent ainsi. La vidéo C6 (téléphone, HEVC 1080p) est **convertie une fois, à l'avance**, pour la simulation | Accepter tout format en direct | S0-4 : une source HEVC 1080p ne se décode pas en temps réel sur 2 cœurs |
| Import de fichier complet | **Tout format accepté** (ingestion robuste de D7 : `ffprobe`, normalisation, quarantaine des fichiers illisibles), **sans exigence de temps réel**, avec **progression affichée** (D1 ter) | Un seul chemin pour le direct et l'import | Les deux cas n'ont pas les mêmes contraintes : le direct doit suivre le temps réel, l'import doit accepter n'importe quel fichier |
| Caméra simulée : mise en œuvre (PR #78, 2026-12-15) | Image `bluenviron/mediamtx:1.22.1-ffmpeg`, désignée par empreinte ; rediffusion par `runOnInit` de MediaMTX, un chemin par Edge ; sans vidéo, **mire de repli**. Sources préparées une fois en H.264 high **sans images B**, petit côté ≤ 720, ≤ 30 i/s, image clé toutes les 2 s, AAC 48 kHz (hypothèse « caméra IP » étendue à l'absence d'images B). **Limite vue le 2026-12-17 (PR #104)** : une vidéo illisible pour la caméra (non-root) fait diffuser la mire **sans erreur** ; le test de bout en bout vérifie maintenant que la caméra lit ses vidéos | Lecture directe d'un fichier par l'Edge | Comportement d'une vraie caméra IP |
| Caméra muette (PR #78) | Abandonnée après `SILENCE_SOURCE_S` = 10 s (`-timeout` RTSP) ; une nouvelle reprise s'ouvre | Attente sans fin | Sans ce délai, aucune reprise ne s'ouvre pendant une coupure silencieuse |

**Points ouverts, à trancher avant la mise en œuvre concernée** (pas tranchés ici) : numérotation des segments et des blocs après une coupure de la caméra ; format des blocs audio (qui traversent le WAN, puisque le Cloud retranscrit tous les blocs, D7) ; machine où tourne la caméra simulée au déploiement (avec D12, `tc` bride toute la carte réseau de l'Edge).

---

## 6. Questions ouvertes

**Hypothèses de travail (2026-12-04)** : les questions au professeur ne sont plus envoyées. On construit pour le pire cas (D12) :
- chaque VM a 2 vCPU et 4 Go ; repli sur 3 ou 2 machines selon D2 ;
- `tc` est appliqué sur toute la carte réseau de l'Edge (le trafic vers l'observation est aussi bridé) ;
- les dates des sprints sont indicatives ;
- (ajouté le 2026-12-08) Ubuntu 24.04 LTS ; accès root supposé (hypothèse non contournable) ; aucun accès Internet à la démo (copie des images par Ansible = chemin principal) ; Terraform pour nos VM de test, Ansible seul si les VM de démo sont fournies.

Anciennes questions déjà couvertes par une décision : les trois traitements (langue, sous-titres, 360p/480p) sont tous faits (D1, D7) ; l'original reste sur l'Edge et la lecture se fait en 360p/480p (D1) ; énergie estimée selon SCI faute d'accès supposé à l'hyperviseur (D8) ; orchestrateur choisi par banc d'essai (D6).

Points restant ouverts après D12 : déploiement du Cloud en pire cas (mémoire, issue #58, après S0-1 ter) ; certificat HTTPS public, vérification cosign et source de temps sans Internet. **Vérification cosign sans Internet tranchée le 2026-12-23** (#156 : signature sans clé, vérification hors ligne). **Source de temps sans Internet tranchée le 2026-12-23** (#155 : l'observation sert de référence chrony). **Débat #58 préparé le 2026-12-18** (options et règle proposée sur l'issue), **tranché le 2026-12-22 par la mesure S3-0 : option A**, confirmation sur la VM en S5-4.

Résolu : « vidéo 360 » = résolution 360p (et 480p). MQTT n'est pas exigé par l'énoncé du projet 1. Vidéos de test en français.

**D7 rouvert par S0-1 (2026-12-01)** : aucun modèle ne tient la règle (vitesse ≤ 50 % au p95 et WER ≤ 20 %) sur C1. Pistes à débattre : langue choisie parmi fr/en seulement ; limiter les boucles de Whisper ; VAD activé ; small affiné en français ; blocs à langue douteuse envoyés au Cloud (D5) ; mesure sur une vidéo plus longue.

À tester / mesurer : durée des segments et des blocs audio ; débits réels ; seuils des paliers et de D5 ; flux simultanés par Edge ; coût de l'interrogation de la page web ; réglage de durabilité SQLite ; envois simultanés ; énergie Edge vs Cloud ; vitesse et WER de base / small / small français sur la VM Edge ; préréglage ffmpeg ; utilité de la normalisation du volume ; banc d'essai des orchestrateurs ; durée de redéploiement par registre et par copie locale ; coût du mTLS (octets WAN, CPU) ; coût du chiffrement LUKS des volumes sensibles de l'Edge ; présence d'un vTPM sur les VM.

---

## 7. Historique des séances

- **2026-11-13 — Séance 1** : lecture de l'énoncé et du cours. D1 clos (définitions, cas limites du son). D2 clos (deux Edge, quatre machines, chemin d'observation).
- **2026-11-16 / 2026-11-18 — Séance 2** : D3 clos (HTTP, idempotence, backoff, pas de broker). D1 révisé (lecture pendant le traitement, interface). D4 clos (politique, état de l'art, lecture du code de NATS JetStream, fichiers + SQLite, originaux). D5 clos (leviers, signaux, hystérésis, règles simples). Schéma « décidé / à décider ». D11 ajouté. D7 clos (faster-whisper, base/small en français, seuil WER 20 %, ffmpeg, ingestion robuste, vidéos enregistrées par nous, pas d'API externe).
- **2026-11-19** : document « point d'étape » (LaTeX/PDF) pour le second membre du groupe.
- **2026-11-20 — Séance 3** : D6 — comparaison Kubernetes / Compose, découverte de KubeEdge ; décision de trancher l'orchestrateur par banc d'essai avec règle fixée à l'avance ; services indépendants de l'orchestrateur ; images et registre décidés. D8 clos (agents Prometheus sur les Edge, eBPF par destination, Fluent Bit/Loki, traces par horodatages maison, chrony, énergie selon SCI avec deux modèles reconnus, Scaphandre si hyperviseur accessible). D9 clos (modèle de menace, mTLS, secrets par Ansible Vault, moindre privilège, images signées et vérifiées ; chiffrement du disque Edge décidé par mesure). D11 clos (interface : pages serveur + Tailwind + htmx + hls.js ; Nginx, FastAPI, PostgreSQL avec file SKIP LOCKED, fichiers, listes HLS, certificat IP Let's Encrypt, workers) ; correction de D1 sur la bascule 360p/480p. D10 clos (chronologie, balayage du débit + délai et pertes, bootstrap par essai, pré-enregistrement, SLO fixés après le nominal, données brutes versionnées, priorités). Toutes les décisions d'architecture sont prises.
- **2026-12-01 — Sprint 0** : S0-1 mesuré (base/small, beam 1/5, vidéos C1, C6, C9) : aucun modèle retenu, D7 rouvert.
- **2026-12-01 — Sprint 0** : S0-4 mesuré : préréglage `veryfast` retenu ; hypothèse de D4 confirmée (2,32 Mbit/s au pire) ; source HEVC 1080p trop coûteuse à décoder sur 2 cœurs.
- **2026-12-01 — Sprint 0** : S0-3 mesuré : bascule 360p/480p par substitution dans la liste 480p validée (option A) avec hls.js dans Chrome et Firefox.
- **2026-12-01 — Sprint 0** : S0-2 mesuré : `tc` et eBPF fonctionnent dans le Codespace (faux WAN `netns` + `veth`) ; une connexion TCP met ~2 s à reprendre après 10 s de coupure (à prendre en compte dans D3).
- **2026-12-04 — Sprint 0** : S0-1 bis mesuré (langue fr/en, VAD, noms propres, small affiné en français) : aucune configuration ne passe la règle. Révision de D7 proposée (brouillon sur l'Edge, qualité finale après retranscription au Cloud), non adoptée.
- **2026-12-04** : révision de D7 adoptée par Luciano (brouillon sur l'Edge, retranscription de tous les blocs au Cloud, seuil de 20 % inchangé, noms propres abandonnés). Modèle Cloud à choisir par S0-1 ter.
- **2026-12-04** : révision de D6 adoptée par Luciano (alignement sur Kubernetes : k3s en un seul cluster par défaut, KubeEdge en repli, Compose retiré du déploiement) ; règle du banc k3s écrite avant la mesure.
- **2026-12-04** : D12 — hypothèse de pire cas (2 vCPU et 4 Go par VM, repli sur 3 ou 2 machines, `tc` sur toute la carte réseau de l'Edge, dates indicatives) ; retranscription au Cloud en file d'attente avec retard affiché ; questions au professeur remplacées par ces hypothèses.
- **2026-12-08** : D12 complété (Ubuntu 24.04 LTS, accès root supposé, aucun accès Internet à la démo, rôle de Terraform) ; risque mémoire au Cloud inscrit, règle de S0-1 ter inchangée, débat dédié ouvert (issue #58).
- **2026-12-08** : compléments P1 à P6 de la règle du banc k3s validés, avec trois amendements (décision dans k3d confirmée sur VM, charge témoin, trafic applicatif par l'adresse du nœud Cloud et Nginx) ; banc k3s déplacé au sprint 2 (S2-6).
- **2026-12-08 — Sprint 0** : écoute à l'aveugle des références terminée (19 passages, aucun « ? »). S0-1 ter conclu : **large-v3-turbo retenu pour le Cloud** (WER médian 19,3 % sur C1, 5 passages ; medium 20,9 %, non retenu). Règle Edge recalculée : conclusions de S0-1 et S0-1 bis inchangées.
- **2026-12-08** : D12 — pistes à évaluer ajoutées pour les trois points hors ligne (notre CA pour la page publique, cosign avec la clé publique seule, machine d'observation comme source de temps) ; ils restent à trancher.
- **2026-12-08** : décision S1-a (caméra simulée MediaMTX en RTSP par TCP ; un seul ffmpeg à trois sorties sur l'Edge, relancé automatiquement ; direct en H.264 ≤ 720p et import de tout format séparés) ; écarts avec D1 et D7 annotés.
- **2026-12-11 — Sprint 1** : contrat d'interfaces de la tranche minimale ([INTERFACES.md](INTERFACES.md), issue #69, PR #70) : sept blocs avec leur propriétaire, frontières F1 à F6, schémas JSON partagés (`common/contrat.py`) et un bouchon par bloc pour le tester seul. Décisions de Luciano du jour : numérotation continue des segments et des blocs qui survit aux coupures, avec des reprises marquées d'une discontinuité HLS (D3) ; API de lecture en JSON et front React développé à part, à la place des pages serveur avec htmx (révision de D11) ; deux Edge dans le Compose de développement ; un seul conteneur par machine Edge pour le découpeur, le transcripteur et l'envoyeur, reliés par le seul volume de l'Edge (D2). Points laissés ouverts : section 10 du contrat.
- **2026-12-14** : fusion du contrat (#70), du découpeur (S1-2, #71), des gabarits HTML (S1-6, #68, devenus une maquette du front React) et des vidéos de test (S0-6 et S0-7, #56 et #57). Le sprint 1 n'est pas terminé à sa date prévue (13 décembre) : caméra simulée, transcripteur, envoyeur, réception Cloud, cas de test et front restent à faire ou à fusionner.
- **2026-12-15 — Répartition** : le travail passe à quatre agents de code (A, B, C, D), chacun dans sa propre session cloud ; Luciano relit et fusionne toutes les PR. Les blocs non commencés de Serena, Douglas et Ida sont repris par les agents ; **Serena et Douglas relisent et présentent leurs blocs** (ils doivent pouvoir les expliquer à la démo) ; **Ida garde le front React** (B6). L'agent D tient la plateforme, l'intégration (tests de bout en bout, banc k3s S2-6) et les documents partagés (journal, plan, contrat) : les autres agents mettent leurs décisions dans une section « À reporter dans le journal » de leurs PR, reportée ici après fusion. Point ouvert §10 du contrat tranché par Luciano : le 4e champ de `EventId` s'appelle `variante` (D3, PR #75).
  - Attribution : agent A = B3 transcripteur, B1 caméra simulée, B7 cas de test ; agent B = B4 envoyeur et buffer (S2-1) ; agent C = B5 réception Cloud ; agent D = plateforme, intégration, documents partagés ([SPRINTS.md](SPRINTS.md), [INTERFACES.md](INTERFACES.md)).
  - **Plan resserré** (décision de Luciano) : la fin n'est pas repoussée (date limite inconnue, pire cas de D12). S1 et S2 ensemble du 15 au 22 décembre ; S3 du 23 au 29 décembre, débat #58 au début ; S4 et S5 en parallèle du 30 décembre au 10 janvier (un agent chacun) ; S6 et S7 inchangés (11 – 17 et 18 – 24 janvier). Option écartée : tout décaler d'une semaine (fin au 31 janvier), parce que la date limite est inconnue et qu'il vaut mieux garder la marge en parallélisant.
  - Banc k3s (S2-6) : la VM de l'agent D n'a ni `netem` ni cgroup v2 ; Luciano valide trois adaptations (coupure par `tc` + eBPF équivalente à `netem loss 100 %`, cgroup v1 avec `fail-cgroupv1=false`, `restrict_oom_score_adj`), écrites dans le README du banc avant toute mesure.
- **2026-12-17 — Sprint 2** : S2-6 mesuré (13 passages dans k3d, session cloud de l'agent D, adaptations validées le 2026-12-15) : **k3s retenu** selon la règle ; KubeEdge non mesuré ; confirmation sur VM à faire, coût au repos en priorité (marge de 15 Mo sur la mémoire).
- **2026-12-15 — Sprints 1 et 2** : fusion de la caméra simulée (S1-1, PR #78) et de l'envoyeur (S1-5, PR #77). Décisions de Luciano du jour : index SQLite tenu par l'envoyeur seul (S2-1, option A) ; accès à la base du Cloud en SQL écrit à la main, sans ORM, et schéma validé (S1-4). Détails dans S1-a, D3, D4 et D11.
- **2026-12-16** : fusion de la réception F4 du Cloud (S1-4, PR #82) et de la conservation de l'original par une 4e sortie du découpeur (PR #86, décision de Luciano, option A). Détails dans D4 et D11.
- **2026-12-17 — Sprints 1 et 2** : fusion du buffer (S2-1, PR #80), du module d'envoi avec partage direct / rattrapage (S2-2, PR #95, décision de Luciano sur le partage), des tests de panne à travers un faux WAN (S2-4, PR #96), de la numérotation des morceaux d'original (PR #91), de l'API de lecture F5 (PR #90), des cas de test du son (S1-7, PR #81), de l'export SRT et WebVTT (S2-5, PR #98), du banc k3s (S2-6, PR #92) et du test de bout en bout (PR #94). Détails dans D1 bis, D3, D4, D10 et D11.
  - **Décisions de Luciano** : (a) débat #58 préparé par l'agent D, tranché avant S3-1 ; (b) bloc Cloud : S3-1 et S3-3 confiés à l'agent D après sa tâche en cours, l'agent C reste en pause ; (c) **S1 n'est pas fini sans le front React d'Ida** ; (d) modèle Whisper inclus dans l'image de l'Edge dès maintenant, par l'agent A (écart avec D6 et D12 corrigé) ; (e) confirmation du banc k3s sur une VM de 2 vCPU et 4 Go en S5-4, comme prévu ; (f) report au journal des sections « À reporter » des PR fusionnées (cette mise à jour).
- **2026-12-18 — Sprint 2** : fusion de l'ingestion des imports (#8, PR #100) et du test de coupure de 2 min sans perte (#99, PR #104). Le second a trouvé un défaut dans le test de bout en bout précédent : la caméra (non-root) ne lisait pas les vidéos de test et diffusait sa mire sans erreur ; le scénario nominal passait donc sans nos vidéos. Corrigé dans le test. Livrable de S2 « coupure de 2 min sans perte » prouvé par un test fonctionnel (pas encore par un essai mesuré). Débat #58 préparé sur l'issue (options, règle proposée avant mesure).
- **2026-12-22 — Sprint 3** : S3-1 attribué à l'agent C (décision de Luciano). Contrat F4 étendu, sur proposition de l'agent D validée par Luciano : audio en Opus et brut du mode Cloud-only (#114) ; l'agent B code les parties Edge.
- **2026-12-22 — Sprint 3** : **débat #58 tranché par la mesure S3-0 (#109) : option A**, turbo gardé dans un seul processus au Cloud de 4 Go. La mesure a été faite dans GitHub Actions, sur un nœud k3d limité à 4 Gio et 2 CPU, avec 5 passages par essai. L'essai 1 donne un D littéral : l'API avait redémarré pendant le déploiement (base pas prête en 60 s), et non faute de mémoire. Le banc a été corrigé avant l'essai 2 en démarrant PostgreSQL d'abord ; la règle est inchangée. L'essai 2 donne A, avec une mémoire de travail max de 2,88 Gio et aucun arrêt. Les données brutes des deux essais sont versionnées. Confirmation sur la VM en S5-4.
- **2026-12-22 — Sprint 3** : S3-3 (#22), la bascule 360p/480p de S0-3 est mise en œuvre au Cloud. La liste 480p emprunte le 360p quand le 480p a 2 segments de retard (réglable), et une entrée publiée reste figée (liste EVENT). `complet.m3u8` propose ensuite le 480p complet. Le lecteur du navigateur n'est pas testé avec la liste maîtresse et ses deux variantes : à vérifier en S5.
- **2026-12-22 — Sprint 1 terminé** : le front React (#148) est fusionné, donc S1 est complet (décision (c) du 2026-12-17). Le contrat F6 est corrigé (#152) : la frise du front lit aussi `360p/index.m3u8` et `480p/index.m3u8`, et dépend des noms de segments, de la forme des substitutions et des discontinuités.
- **2026-12-23 — Sprint 5** : chaîne des images (S5-3, #156, agent B) fusionnée. Les quatre images sont construites, analysées par Trivy, décrites par un SBOM et signées sans clé. Elles sont vérifiées comme au déploiement, y compris hors ligne. La piste cosign de D12 est tranchée : signature sans clé plutôt que paire de clés (D9). Report dans le journal : #158.
- **2026-12-23 — Report** (#161) : les décisions de mise en œuvre de 21 PR fusionnées les 22 et 23 décembre sont reportées dans les débats : D4 (priorités du buffer, imports), D5 (seuils de départ, déport appliqué), D7 (budget du transcripteur, Opus, retranscription au Cloud), D8 (métriques, collecte, eBPF, journaux, horloges, énergie), D9 (droits des conteneurs du Cloud) et D11 (file de travaux, éléments reçus, mode Cloud-only). Constat : l'Edge n'envoyait pas `PUT …/fin`, donc aucune vidéo ne passait à l'état « traitée » ni ne recevait `#EXT-X-ENDLIST`. **Décisions de Luciano le même jour** : B l'ajoute à l'envoyeur après le mTLS, et `dernier_segment` vaut en traitement `cloud` le numéro du dernier morceau de l'original ; refus `403 noeud_certificat` par Nginx pour le mTLS (S5-1, D9).
- **2026-12-23 — Plan des essais de S6** (#166) : PROTOCOLE.md reçoit, avant toute mesure, la section « Essais de S6 » : configuration des modes, perturbations, phases, ordre tiré au hasard, calcul de chaque grandeur, SLO, validité, dossier d'essai, règle de décision de D5. Deux points attendent l'accord de Luciano : la perturbation P4 et le WER par boucle. Le budget de la priorité 1 passe de 19 h à ≈ 30 h de machines.
- **2026-12-23 — Fin d'une vidéo** (#171) : décision de Luciano, la fin passe par un descripteur de type `fin` du schéma D (INTERFACES, section 5), mis en œuvre par B avec l'envoi de la fin.
- **2026-12-23 — Sprint 5 : mTLS** (S5-1, #167, agent B) fusionné : autorité de certification par Ansible, entrée mTLS de Nginx sur le port 8443, refus 403 `noeud_certificat` et 400 sans certificat valide. Report : #176.
- **2026-12-23 — Révocation d'un Edge** (#178, agent D) : liste de révocation lue par Nginx, commande `pki.sh revoquer`, révocation par le rôle `pki` (nœud et série, idempotente), test de bout en bout avec un vrai Nginx : l'Edge révoqué est refusé, l'autre envoie toujours. Option écartée : une nouvelle CA à chaque révocation.
- **2026-12-23 — Temps de reprise** (#188) : règle du point 6 des essais de S6 révisée avant toute mesure (fenêtres de 60 s, seuil = p95 des maxima nominaux), après un défaut trouvé par l'agent B sur données synthétiques. Décision de Luciano.
- **2026-12-23 — Sprint 5 : déploiement** (agent A) : services sur k3s avec images vérifiées par cosign et mTLS branché (#175) ; VM de test par Terraform sous KVM, déploiement sur 3 VM vérifié en CI (#190) ; variables d'essai par l'inventaire (#196) ; métriques sur les VM (#198) ; exporteur eBPF compatible avec le noyau 6.8 (#202) ; test d'arrivée du job Ansible valable en direct (#184). Restent : journaux et Grafana sur les VM, l'essai sans Internet (c2 : chrony et ufw viennent encore d'apt) et le redéploiement chronométré (c3).
- **2026-12-23 — Sprint 6 : script d'essai** (agent B) : analyse (#192), script d'essai avec pilotes Compose et k3s (#194, #200), envoi de la fin d'une vidéo (#181). Empreintes des vidéos des caméras en cours (#203). CI accélérée (#180) ; test du worker corrigé pour une base protégée par mot de passe (#186).
- **2026-12-23 — Blocs à deux langues** (#48) : décision de Luciano, l'expérience n'est faite que si tout est fini et finalisé dans les temps, sinon elle passe dans les perspectives du rapport. État des sprints ajouté à SPRINTS.md (#205).
- **2026-12-23 — Machines de la campagne de S6** (#207) : décision de Luciano, la campagne se fait dans GitHub Codespaces (4 cœurs, 16 Go) avec un seul Edge mesuré, le Cloud et une petite VM d'observation, en sessions de 4 à 5 h. D2 et PROTOCOLE.md (points 1, 3, 5 à 12, nouveau point 13 sur la reprise entre sessions) révisés avant toute mesure.
- **2026-12-23 — Fusion des PR pendant la nuit** : Luciano autorise l'agent C à fusionner les PR vertes jusqu'au 24 décembre à 8 h (Douala), avec des règles (section 1.8).
- **2026-12-23 — Test de charge du Cloud à deux flux** (T5, #221) : règle écrite avant toute mesure (PROTOCOLE.md). Issues de suivi de #207 créées : T1 #217, T2 #218, T3 #219, T4 #220, T5 #221, T6 #222.
- **2026-12-23 — Nuit du 23 au 24, PR fusionnées** : journaux et tableaux de bord sur les VM (#209, #212, #223) ; S6-4, règle et script, puis règle validée (#214, #235) ; script d'essai pour un seul Edge, reprise entre sessions et décomposition du retard (#225, #230, #232) ; Codespace, 2 machines et épinglage (#226) ; deux Edge pour les répétitions (#233) ; déploiement sans Internet (#237) ; redéploiement chronométré (#239). Doublons #217, #218 et #219 fermés le 24.
- **2026-12-24 — Report au journal et au protocole** (#240) : ces PR reportées (D2, D8, D10, D12) ; protocole, point 13 (règle 10 : arrêt après deux échecs du même essai ; remise à zéro comptée dans la marge de fin de session ; précisions des règles 5 et 6), point 9 (épinglage) et point 6 (décomposition), avant toute mesure.
- **2026-12-24 — Chiffrement du disque de l'Edge** (#59) : clé scellée dans le TPM proposée (D9), validée par Luciano le 2026-12-25, Clevis et Tang écartés (un redémarrage pendant une coupure du WAN bloquerait le buffer) ; règle du banc écrite avant toute mesure (PROTOCOLE.md) ; issues #220, #28 et #32 fermées comme livrées.
- **2026-12-24 — Squelette du rapport** (#38) : `docs/rapport/RAPPORT.md`, sections 2 à 7 rédigées d'après le journal et le protocole, résultats vides jusqu'aux mesures.
