# Plan de travail par sprint

Sprints d'une semaine, à partir du lundi 23 novembre 2026. **Plan décalé d'une semaine le 2026-12-04** : le sprint 0 est prolongé jusqu'au 6 décembre et les sprints 1 à 7 commencent une semaine plus tard. La date limite du projet n'est pas connue : **les dates sont indicatives, l'ordre des sprints fait foi.**

**Plan resserré le 2026-12-15** (décision de Luciano) : le sprint 1 n'était pas fini au 13 décembre, mais **la fin du projet n'est pas repoussée** (date limite inconnue, logique du pire cas de D12). Avec quatre agents en parallèle : S1 et S2 sont menés ensemble du 15 au 22 décembre ; S3 du 23 au 29 décembre, en commençant par le débat #58 ; S4 et S5 en parallèle du 30 décembre au 10 janvier (`observability/` et `deploy/`, un agent chacun) ; S6 et S7 gardent leurs dates. **Option écartée** : tout décaler d'une semaine (fin au 31 janvier), car la date limite est inconnue et le pire cas est qu'elle tombe sur la date prévue ; mieux vaut garder la marge et paralléliser ce qui touche des dossiers différents.

Répartition jusqu'au 2026-12-14 : **Luciano** ([mentalist011101](https://github.com/mentalist011101)) porte les tâches complexes ; **esmirida** ([esmirida](https://github.com/esmirida)) prend des tâches plus légères. **Luciano approuve et fusionne toutes les PR.** Le binôme est encouragé à lire les PR de Luciano pour comprendre le système et pouvoir le présenter à la démo, sans que ce soit bloquant.

**Répartition du 2026-12-15** : quatre agents de code travaillent en parallèle, chacun dans sa session cloud ; Luciano relit et fusionne toutes les PR.

**Décisions du 2026-12-17** : S3-1 et S3-3 passent à l'agent D, et l'agent C reste en pause. **S1 n'est fini qu'avec le front React d'Ida** (B6) : la tranche de bout en bout est prouvée jusqu'à l'API de lecture F5, il manque la page web. Le banc k3s est confirmé sur une VM de 2 vCPU et 4 Go en S5-4.

| Agent | Lot |
|---|---|
| A | B3 transcripteur (S1-3), B1 caméra simulée (S1-1), B7 cas de test (S1-7) |
| B | B4 envoyeur (S1-5), buffer (S2-1) |
| C | B5 réception Cloud (S1-4) |
| D | Plateforme, intégration (tests de bout en bout, banc k3s S2-6), documents partagés (journal, plan, contrat d'interfaces) ; **bloc Cloud S3-1 et S3-3** (décision du 2026-12-17, l'agent C restant en pause) |

Les blocs non commencés de Serena, Douglas et Ida sont repris par les agents ; **Serena et Douglas relisent et présentent leurs blocs** (B1 et B4 pour Serena, B5 pour Douglas) ; **Ida garde le front React** (B6). Détail des blocs : [`INTERFACES.md`](INTERFACES.md), section 2.

Chaque ligne correspond à une issue GitHub, rangée dans le jalon du sprint.

## État au 2026-12-23

Relevé par l'agent D à partir des PR fusionnées, des issues et du journal (#205). « Proposé » signale une attribution que Luciano n'a pas encore décidée.

| Sprint | Fait (PR) | Reste | Qui | Bloqué par |
|---|---|---|---|---|
| S0 | Tout (spikes, squelette, vidéos de test) | — | — | — |
| S1 | Tout, front React compris (#148) : S1 close le 2026-12-22 | — | — | — |
| S2 | Buffer, envoi, paliers, tests de panne, coupure de 2 min sans perte (#80, #95, #96, #103, #104) ; export SRT et WebVTT par l'API (#98) | — | — | — |
| S3 | Workers, mode Cloud-only, politique adaptative, déport, bascule 360p/480p, retranscription au Cloud ; #58 tranché, option A (#135) | Confirmer #58 (mémoire du Cloud) sur une vraie VM de 2 vCPU et 4 Go | A, au premier déploiement réel | Choix des machines (S6) |
| S4 | Métriques (#131, #133, #145), Prometheus et exporteurs (#146, #198), eBPF (#150, #202), Loki (#151), chrony (#155), énergie (#157) | **S4-5 : tableaux de bord Grafana** de la démo (aucun dans le dépôt) ; journaux (Fluent Bit, Loki) sur les VM | A (en cours) | — |
| S5 | mTLS et révocation (#167, #182), durcissement du Cloud (#139), images signées (#156), Ansible et k3s (#162, #175, #196), Terraform et 3 VM en CI (#190) | c2 : essai sans Internet (chrony et ufw viennent encore d'apt) ; c3 : redéploiement chronométré ; S5-2 : droits des conteneurs de l'Edge, isolement de `tc` et de l'eBPF, SSH par clé ; S5-5 : README de redéploiement testé par quelqu'un qui n'a pas écrit le code | A (c2, c3) ; S5-2 : A ou C (proposé) ; S5-5 : esmirida | S5-5 attend c3 |
| S6 | Protocole (#168, #174, #189), analyse et script d'essai (#192, #194, #200), empreintes des vidéos (#204) ; campagne sur 2 VM mesurées dans Codespaces (#207, #210) | Tâches T1 à T6 ci-dessous ; confirmations sur VM (k3s de D6, #58) ; **campagnes** priorité 1 puis 1bis ; SLO figés après le nominal (règle écrite) ; **banc du chiffrement du disque de l'Edge (D9), pas commencé** : règle à écrire avant de mesurer ; S6-4 : WER selon la taille du modèle et effet du VAD sur l'énergie, pas commencé ; analyse, puis décisions tranchées par la mesure (D5, D7, D9, D11) | Campagnes : B (script), esmirida (cahier d'essais) ; chiffrement : D (règle) et B (script) (proposé) ; S6-4 : B (proposé) ; analyse : D (proposé) | **Décisions de Luciano** : où tourner les essais (machines du professeur, KVM sur un poste, VM payantes), processeur réel des VM pour l'énergie ; copier cam1 et cam2 sur la machine qui lance Ansible |
| S7 | — | Rapport (S7-1), répétition de la démo (S7-2, après c3 et Grafana), vidéo (S7-3), relectures (R-1) ; #48 (blocs à deux langues) seulement s'il reste du temps, sinon dans les perspectives | Luciano, D (architecture, menace, protocole), esmirida | Résultats de S6 |

Issues livrées, **fermées le 2026-12-23** à la demande de Luciano, chacune avec un commentaire qui cite les PR qui la livrent : #19 (#98, #148), #20 (#119, #122, #124, #126, #127, #128), #23 (#148, qui remplace htmx), #24 (#131, #133, #145), #25 (#146, #150, #155, #198, #202), #34 (#192, #194, #200, #204). Restent ouvertes : #58, jusqu'à la confirmation sur VM, et #48, seulement si le temps le permet, sinon dans les perspectives.

### Tâches de suivi de #207 : campagne sur 2 VM mesurées dans Codespaces (proposées le 2026-12-23)

Issues créées le 2026-12-23 (#217 à #222). A et B ont ouvert leurs propres issues pour T1 à T3 (#215, #224, #227, #228) : #217, #218 et #219 faisaient doublon : fermées le 2026-12-24 à la demande de Luciano. Attribution décidée par Luciano le même jour : B sur T1 et T2, A sur T3 après les tableaux de bord Grafana, D puis C sur T5 (règle écrite : PROTOCOLE.md, « Test de charge du Cloud à deux flux »).

| Tâche | Contenu | Agent proposé | Dépend de |
|---|---|---|---|
| T1 (#217 ; travail suivi par B dans #215 et #228, PR #225). Script d'essai et analyse : un seul Edge par défaut | `edge-b` facultatif (pilote, empreintes, analyse), option à deux Edge pour les répétitions ; décomposition du retard (point 6) ; plus de témoin dans le temps de reprise | B | #210 |
| T2 (#218 ; suivi par B dans #227). Reprise d'une campagne entre sessions | Point 13 : `TERMINE`, essais coupés marqués `INVALIDE`, reprise au premier essai non fait, invalides relancés après leur bloc, heure de fin de session, `session.json`, refus si le commit diffère, envoi de chaque dossier | B | #210, T1 |
| T3 (#219 ; suivi par A dans #224, PR #226). Déploiement pour Codespaces et CI à 2 machines | `codespace.tfvars` (2/4, 2/4, 1/1,5), épinglage selon `lscpu`, procédure de session ; CI : Cloud en 4 Go (#58), déploiement à 2 machines (observation sur le Cloud) | A | #210 |
| T4 (#220). Variante à deux Edge pour les répétitions de la démo | tfvars à deux Edge (C1 et C6) dans un Codespace, procédure de répétition ; chiffres non comptés | A (option du script : B, dans T1) | T1, T3 |
| T5 (#221). Test de charge du Cloud à deux flux | D écrit la règle avant toute mesure, puis C écrit l'injecteur (client F4, mTLS, rejoue depuis `edge-a`, services de l'Edge arrêtés, les sorties d'un vrai Edge au rythme d'un ou de deux flux) ; après les priorités 1 et 1 bis, sinon perspectives | D (règle, fait) puis C (injecteur) | #210 |
| T6 (#222). Répétition complète dans un Codespace (point 12) | Durée du déploiement, topologie et épinglage, Cloud en 4 Go, taille d'un dossier, arrêt pour inactivité, disque ; chiffres non comptés | Luciano ou un membre, A en appui | T1, T2, T3 |
| #59 (S6-2), banc du chiffrement de l'Edge | Clé dans le TPM proposée et règle écrite le 2026-12-24 (PROTOCOLE.md, « Banc du chiffrement du disque de l'Edge ») ; puis second disque et vTPM (A), option du script et analyse (B) ; mesure en 2 sessions, priorité 3 | D (débat et règle), puis A et B | Validation de la clé par Luciano ; vTPM dans le Codespace (T6) |
| #30 (S5-2), fin du durcissement | Livré : Cloud (#139). Reste : droits des conteneurs de l'Edge, isolement de `tc` et de l'eBPF, SSH par clé | A ou C | — |

Ordre conseillé : T1 et T3 en parallèle, puis T2, puis T6, puis la campagne. T5, #59 et #30 ne bloquent pas la campagne.

## Vue d'ensemble

| Sprint | Dates | Objectif | Livrable de fin de sprint |
|---|---|---|---|
| S0 | 23 nov. – 6 déc. (prolongé d'une semaine) | Fondations et levée des risques | Hypothèses critiques vérifiées ; squelette du dépôt et CI ; premières vidéos de test |
| S1 | 7 – 22 déc. (prolongé ; avec S2 à partir du 15) | Tranche verticale en régime nominal | Une vidéo traverse tout le pipeline (un Edge → Cloud → page web) |
| S2 | 15 – 22 déc. (avec S1) | Buffer et mode déconnecté | Coupure de 2 min sans perte, prouvée par un test |
| S3 | 23 – 29 déc. (débat #58 au début) | Politique adaptative et traitement au Cloud | Les 3 modes (Cloud-only, Edge-first, hybride) fonctionnent |
| S4 | 30 déc. – 10 janv. (avec S5) | Observabilité et énergie | Métriques, journaux, horodatages et énergie visibles dans Grafana |
| S5 | 30 déc. – 10 janv. (avec S4) | Sécurité et déploiement automatisé | Redéploiement complet depuis une machine vierge, chronométré |
| S6 | 11 – 17 janv. | Campagnes de mesure | Données brutes et résultats des scénarios obligatoires |
| S7 | 18 – 24 janv. | Rapport et démo | Rapport technique, vidéo, démo répétée |

## Détail des tâches

### Sprint 0 — Fondations et levée des risques

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S0-1 | Spike : vitesse et WER de faster-whisper base et small sur 2 cœurs (Codespace), audio français | Luciano | D7 | Temps de transcription par bloc de 30 s et WER mesurés ; recommandation base/small notée dans le journal |
| S0-2 | Spike : `tc`/netem et eBPF dans un Codespace (brider à 5 Mbit/s, couper, compter les octets par destination) | Luciano | D2, D8 | Faisabilité documentée ; si impossible, plan B pour développer la partie réseau |
| S0-3 | Spike : bascule 360p/480p avec hls.js (segment 360p substitué dans la liste 480p, marque de discontinuité) | Luciano | D1, D11 | Option A validée ou repli C adopté ; journal mis à jour |
| S0-4 | Spike : débits réels du 360p et du 480p avec la commande ffmpeg de D7 (débit plafonné, image clé toutes les 2 s) | Luciano | D4, D7 | Débits et tailles de segments mesurés ; l'hypothèse « 2,3 Mbit/s par Edge » est confirmée ou corrigée |
| S0-5 | Squelette technique : paquets `edge` et `cloud`, `pyproject.toml`, CI verte, environnement de développement en conteneurs | Luciano | D6 | `ruff` et `pytest` passent en CI ; un service vide répond sur `/healthz` |
| S0-6 | Écrire le texte de lecture des vidéos de test (~3 min en français + ~30 s en anglais) et la matrice des conditions d'enregistrement | esmirida | D7 | Texte de lecture dans `donnees/texte/texte-lecture.md` et matrice dans `donnees/texte/matrice-conditions.md` |
| S0-7 | Enregistrer les 3 premières vidéos de test (pièce calme à la webcam, téléphone vertical, pièce bruyante) et calculer leur empreinte SHA-256 | esmirida | D7 | Vidéos déposées hors Git (lien dans `donnees/videos/videos-test.md`), empreintes listées dans `donnees/videos/empreinte-sha-256.md` |

### Sprint 1 — Tranche verticale en régime nominal

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S1-1 | Caméra simulée (MediaMTX + rediffusion en boucle par ffmpeg, RTSP par TCP, dans `docker-compose.dev.yml`) + ingestion des imports (`ffprobe`, normalisation, quarantaine des fichiers illisibles, comptée) | Agent A (Serena relit et présente) | D1, D7, S1-a | Flux RTSP lisible ; fichiers acceptés ou mis en quarantaine proprement ; tests automatisés |
| S1-2 | Edge : découpage par un seul ffmpeg à trois sorties (segments HLS 360p et 480p de 6 s, blocs audio 16 kHz mono de 30 s), horodatage UTC du début du flux, numérotation des segments et des blocs, relance automatique | Luciano | D7, S1-a | Segments réguliers ; blocs audio alignés sur la vidéo (écart mesuré) ; reprise après une coupure de la caméra ; tests automatisés |
| S1-3 | Edge : branche son (16 kHz mono, VAD, faster-whisper, blocs de 30 s, langue, confiance) | Agent A | D1, D7 | Sous-titres horodatés produits ; blocs sans voix sautés |
| S1-4 | Cloud : API FastAPI + PostgreSQL (schéma, identifiants uniques, réponse « déjà reçu ») + construction des listes HLS | Agent C (Douglas relit et présente) | D3, D11 | Un envoi rejoué ne crée pas de doublon ; listes HLS valides |
| S1-5 | Edge : envoi HTTP simple vers le Cloud (sans buffer avancé) pour relier la chaîne de bout en bout | Agent B (Serena relit et présente) | D3 | Une vidéo traverse le pipeline et devient lisible |
| S1-6 | Page web v0 : gabarits HTML avec Tailwind (liste des vidéos, page de lecture avec hls.js et transcription à côté), sur données d'exemple. Fait (#68) ; les gabarits servent de maquette au front React (B6, Ida), qui lit l'API JSON (révision de D11 du 2026-12-11) | esmirida | D11 | Pages statiques propres, prêtes à être branchées sur l'API |
| S1-7 | Fabriquer avec ffmpeg, à partir de C1, C6 et C9, les cas de test manquants (vidéo sans piste son, longs silences insérés, bruit ajouté), par script, avec empreintes SHA-256 | Agent A | D7 | Un script versionné produit les cas de test à partir des vidéos C1, C6, C9 ; empreintes SHA-256 des sources et des fichiers produits listées |

Aucune nouvelle vidéo n'est enregistrée pour l'instant (décision du 2026-12-04) ; si un besoin apparaît, on en discutera.

### Sprint 2 — Buffer et mode déconnecté

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S2-1 | Buffer : fichiers + SQLite, écriture `.tmp` puis renommage, priorités, vérification au redémarrage, métrique de pertes | Agent B | D4 | Redémarrage brutal de l'Edge sans perte ni fichier corrompu |
| S2-2 | Module d'envoi : confirmations, backoff exponentiel, envois simultanés limités, partage du débit direct / rattrapage | Luciano | D3, D4 | Coupure simulée : reprise automatique, ordre respecté |
| S2-3 | Paliers de dégradation, rattrapage depuis l'original, conservation des originaux (protection, suppression, refus visible) | Luciano | D4 | Lien plus lent que la production : paliers activés puis rattrapage |
| S2-4 | Tests de panne : coupure de 2 min, confirmation perdue, coupure pendant une écriture | Luciano | D4, D10 | Tests automatisés verts ; pertes = 0 |
| S2-5 | Export des sous-titres en SRT et WebVTT (point d'API + bouton sur la page) | esmirida | D11 | Fichiers exportés valides, lus par un lecteur vidéo |
| S2-6 | Banc d'essai k3s dans k3d avec une charge témoin (D6, règle dans `spikes/s2-6-banc-k3s/`), KubeEdge mesuré en repli si k3s échoue ; confirmation sur VM dès qu'il y en a | Agent D | D6, D10 | Décision tranchée selon la règle écrite à l'avance ; si la confirmation sur VM échoue, D6 rouvert |

### Sprint 3 — Politique adaptative et traitement au Cloud

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S3-0 | Mesure de la mémoire du Cloud complet dans 4 Go (débat #58, #109) | Agent D | D7, D12 | **Fait le 2026-12-22 : option A** (turbo, un seul processus) ; confirmation sur VM en S5-4 |
| S3-1 | Workers Cloud + file PostgreSQL `SKIP LOCKED` avec durée limite ; mode Cloud-only ; envoi de segments bruts | Agent C (décision de Luciano du 2026-12-22) | D5, D11 | Mode Cloud-only fonctionnel avec le même modèle que l'Edge |
| S3-2 | Politique adaptative : signaux, règles, hystérésis, déport d'un flux, retranscription des blocs douteux | Luciano | D5 | Décisions visibles et stables sous variation du débit |
| S3-3 | Lecture pendant le traitement et bascule 360p/480p selon le résultat de S0-3 | Agent D | D1, D11 | Une vidéo en cours se lit depuis le début |
| S3-4 | Page web : retard affiché et transcription rafraîchis avec htmx | esmirida | D1, D11 | Le retard évolue en direct pendant une coupure simulée |

### Sprint 4 — Observabilité et énergie

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S4-1 | Horodatages par étape et métriques applicatives (latences par étape, buffer, palier, décisions, pertes) | Luciano | D8 | Durée de chaque étape disponible en métrique |
| S4-2 | Prometheus en mode agent sur les Edge, node_exporter, cAdvisor, exporteur eBPF (octets par destination), chrony | Luciano | D8 | Aucune métrique perdue pendant une coupure ; écart d'horloge mesuré |
| S4-3 | Fluent Bit → Loki ; identifiant d'événement dans chaque journal | Luciano | D8 | Recherche des journaux d'un événement par son identifiant |
| S4-4 | Énergie selon SCI : modèles Cloud Carbon Footprint et Boavizta par conteneur ; énergie par résultat utile | Luciano | D8 | Énergie par résultat calculée avec les deux modèles |
| S4-5 | Tableaux de bord Grafana de la démo (retard par flux, buffer, palier, octets WAN, énergie), à partir de la liste de métriques fournie par Luciano | esmirida | D8 | Tableau lisible qui montre une perturbation et la récupération |

### Sprint 5 — Sécurité et déploiement automatisé

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S5-1 | mTLS : autorité de certification et certificats par Edge générés par Ansible, vérification nœud / certificat ; secrets avec Ansible Vault | Luciano | D9 | Un faux Edge est refusé ; aucun secret en clair dans le dépôt |
| S5-2 | Durcissement : conteneurs non-root en lecture seule, `tc`/eBPF isolés, pare-feu, SSH par clé | Luciano | D9 | Vérification des droits de chaque conteneur documentée |
| S5-3 | GitHub Actions : construction des images, Trivy, SBOM, signature cosign ; vérification au déploiement, images par empreinte | Luciano | D6, D9 | Une image non signée est refusée au déploiement |
| S5-4 | Ansible (rôles edge, cloud, observation, inventaire quelconque), Terraform, plan B de copie des images | Luciano | D2, D6 | Déploiement sur 4, 3 ou 2 machines sans changer le code |
| S5-5 | README de redéploiement : rédaction, puis test sur une machine vierge en suivant uniquement le README (chronométré) | esmirida | Livrables | Redéploiement réussi par quelqu'un qui n'a pas écrit le code |

### Sprint 6 — Campagnes de mesure

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S6-1 | Script d'essai unique (phases, `tc`, charge, export) et analyse (percentiles, bootstrap par essai, différences) | Luciano | D10 | Un essai complet se lance et s'analyse en une commande |
| S6-2 | Banc du chiffrement (D9) ; fixation des SLO après le nominal (le banc k3s est passé en S2-6 le 2026-12-08) | Luciano | D9, D10 | Décisions tranchées selon les règles écrites à l'avance |
| S6-3 | Lancer et surveiller les campagnes selon le script ; tenir le cahier d'essais (dates, incidents, anomalies) | esmirida | D10 | Campagnes de priorité 1 complètes, cahier à jour |
| S6-4 | WER par taille de modèle sur nos vidéos ; effet du VAD sur l'énergie | Luciano | D7, D8 | Résultats avec intervalles |

### Sprint 7 — Rapport et démo

| ID | Tâche | Responsable | Lien | Critère de fin |
|---|---|---|---|---|
| S7-1 | Rapport technique : architecture, modèle de menace, protocole, résultats, limites et risques résiduels | Luciano | Livrables | Rapport complet |
| S7-2 | Répétition de la démo : redéploiement chronométré, régime nominal, perturbation, violation du SLO, récupération | Luciano | Livrables | Deux répétitions réussies |
| S7-3 | Vidéo de présentation (enregistrement et montage) et relecture du rapport | esmirida | Livrables | Vidéo finale ; relecture faite |

### Tâche permanente

| ID | Tâche | Responsable | Critère de fin |
|---|---|---|---|
| R-1 | Lire les PR de Luciano et poser ses questions en commentaire (non bloquant) | esmirida | Le binôme sait expliquer chaque partie du système à la démo |
