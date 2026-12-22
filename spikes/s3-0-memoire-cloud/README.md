# S3-0 — Mémoire du Cloud complet dans 4 Go (débat #58)

Issue #109. Mesure demandée par Luciano le 2026-12-22 pour trancher le débat #58 avant S3-1.

## Question

Le Cloud complet tient-il dans une machine de 4 Go (pire cas de D12) avec **un** processus de retranscription **large-v3-turbo** ? Ce Cloud comprend le serveur k3s, PostgreSQL, l'API, Nginx et le processus de retranscription.

Contexte et options : commentaire du débat sur l'issue #58. Mesures et calculs déjà connus :
- turbo a occupé 2,2 à 2,7 Go par processus dans S0-1 ter ;
- la documentation de k3s donne ≈ 1,6 Go pour un serveur qui porte une charge ;
- la somme calculée fait 3,6 à 4,3 Go avant le reste du Cloud.

## Règle de décision (validée par Luciano le 2026-12-22, écrite avant toute mesure)

- **Option A** (turbo gardé, un seul processus de retranscription) si, **sur chacun des 5 passages** :
  - la mémoire maximale de l'ensemble reste **≤ 3,6 Gio** (90 % de l'enveloppe de 4 Gio) ;
  - **et aucun processus n'est tué**.
- **Sinon, option D** : retranscription désactivée en pire cas, déclarée ; le brouillon de l'Edge reste le seul sous-titre. turbo reste la configuration nominale, sur un Cloud plus grand.
- Le verdict est rapporté **sans ajustement** de la règle ni du seuil.

## Définitions (précisions de méthode de l'agent D, écrites avant la mesure)

- **Enveloppe de 4 Go** : le conteneur du nœud k3d, limité à **4 Gio** de mémoire (`--servers-memory 4g`) et à **2 CPU** (`docker update --cpus 2`). « Go » se lit ici Gio (2³⁰ octets), l'unité de la limite de Docker.
- **Mémoire de l'ensemble** : **mémoire de travail** (*working set*) du cgroup du nœud, c'est-à-dire `memory.current` − `inactive_file` (lu dans `memory.stat`).
  - C'est la définition de Kubernetes et de cAdvisor, celle qui sert à l'éviction des pods.
  - Elle exclut le cache de fichiers inactif, que le noyau récupère avant de tuer un processus. Le banc k3s a montré que ce cache peut peser lourd (485 Mo au plus pour l'agent, RSS ≤ 130 Mo).
  - Elle est échantillonnée chaque seconde, pendant le repos puis pendant la retranscription.
  - Rapportées aussi, sans entrer dans la règle : `memory.current` brut, `memory.peak` et la mémoire anonyme (`anon`).
- **Processus tué**, l'un de ces cas suffit :
  - compteur `oom_kill` de `memory.events` du nœud qui augmente pendant le passage ;
  - un pod évincé ou en `OOMKilled`, ou un pod du Cloud (espace `vidp`) redémarré. Les redémarrages des pods d'installation de k3s (`helm-install-*`), fréquents au démarrage, ne comptent pas ;
  - une retranscription qui n'a pas traité ses 12 blocs.
- **Passage** :
  1. cluster neuf ;
  2. Cloud déployé et prêt ;
  3. **60 s de repos** ;
  4. un processus de retranscription traite **12 blocs de 30 s** (6 blocs, deux tours) ;
  5. cluster supprimé.

## Charge

| Composant | Version | Rôle |
|---|---|---|
| Serveur k3s | `rancher/k3s:v1.35.11-k3s1` (comme le banc S2-6), **composants fournis par défaut gardés** (Traefik, metrics-server, CoreDNS, local-path) | Cas défavorable : le déploiement pourra en retirer |
| PostgreSQL | `postgres:17.12-alpine` (comme le Compose de dev) | Base du Cloud, au repos |
| API | image `cloud/Dockerfile` du dépôt | Au repos (pas de réception pendant la mesure) |
| Nginx | `nginx:1.27-alpine`, proxy simple vers l'API, sans TLS | Entrée du Cloud |
| Retranscription | faster-whisper 1.2.1, CTranslate2 4.9.1, `dropbox-dash/faster-whisper-large-v3-turbo@0a363e9…` ; int8, **2 fils**, faisceau 5, langue choisie entre fr et en, VAD, `condition_on_previous_text=False` | Réglages de S0-1 ter |

Blocs audio : le **texte de lecture des vidéos de test** (`donnees/texte/texte-lecture.md`) lu par une voix de synthèse (espeak-ng, français), en WAV 16 kHz mono, découpé en blocs de 30 s.

## Adaptations et limites (déclarées avant la mesure)

1. **Lieu** : GitHub Actions (runner `ubuntu-24.04`, 4 vCPU, 16 Go, cgroup v2), pas notre VM. Hugging Face est injoignable depuis la session de l'agent D, et la CI y accède. Le processeur du runner n'est pas choisi ; il est relevé dans chaque passage.
2. **Un cgroup n'est pas une VM** :
   - le système de la VM (noyau, systemd, journald, sshd) n'est pas compté ; la marge de 0,4 Gio entre 3,6 et 4 Gio lui est laissée ;
   - **la confirmation se fait sur une VM de 2 vCPU et 4 Go en S5-4** (décision du 2026-12-17).
3. **Voix de synthèse au lieu de C1** : C1 est hors du dépôt (Google Drive). La mémoire de Whisper dépend surtout du modèle et de la durée fixe des blocs (30 s) ; le texte décodé peut la faire varier un peu.
4. **API au repos** : la réception des Edge pendant la retranscription n'est pas simulée. S3-1 ajoutera cette charge ; si la marge est faible, il faudra mesurer de nouveau.
5. **Un seul nœud** : pas d'agents Edge dans le cluster. D'après la documentation de k3s, le serveur seul avec une charge (1 596 Mo) et le serveur avec un agent sans charge (1 428 Mo) restent du même ordre.
6. **Temps de calcul par bloc** : relevé pour information (retard de la file, D12), hors règle.

## Fichiers

| Fichier | Rôle |
|---|---|
| `fabriquer_blocs.sh` | Blocs audio de 30 s à partir du texte de lecture |
| `retranscription/Dockerfile`, `retranscription/retranscrire.py` | Image du processus de retranscription (modèle inclus) |
| `manifestes/cloud.yaml`, `manifestes/retranscription.yaml` | Cloud et tâche de retranscription dans k3s |
| `echantillonner.py` | Lecture du cgroup du nœud chaque seconde |
| `mesurer.sh` | Campagne de 5 passages |
| `analyse.py` | Verdict selon la règle, à partir des données brutes |
| `results/essai-N/` | Données brutes d'un essai : un dossier par passage, et `resultat.json` |

Lancement : workflow `.github/workflows/s3-0-memoire-cloud.yml` (à la main ou par un envoi sur une branche `exp/` qui touche ce dossier).

## Résultat

**Verdict retenu : A**, celui de l'essai 2. L'essai 1 a donné un D littéral, causé par un défaut d'ordre de démarrage du banc et non par la mémoire. La correction a été écrite avant l'essai 2 ; la règle, le seuil, les définitions et l'analyse n'ont pas changé. Dans les deux essais, la mémoire de travail reste sous 3,6 Gio et `oom_kill` reste à 0. À confirmer sur la VM de 4 Go (S5-4).

### Essai 1 (2026-12-22, run GitHub Actions 51019643154) : verdict littéral D, banc défectueux

Données brutes : `results/essai-1/`, analysées par `analyse.py` sans aucun changement. Processeur du runner : AMD EPYC 7763 (2 CPU alloués au nœud).

| Passage | Mémoire de travail max (Gio) | au repos | pendant la retranscription | `anon` max | `oom_kill` | Blocs | Calcul médian par bloc | Pod redémarré |
|---|---|---|---|---|---|---|---|---|
| 1 | 2,442 | 1,014 | 2,442 | 2,169 | 0 | 12/12 | 36,8 s | API, 1 fois |
| 2 | 2,363 | 1,005 | 2,363 | 2,085 | 0 | 12/12 | 38,0 s | API, 1 fois |
| 3 | 2,316 | 0,996 | 2,316 | 2,102 | 0 | 12/12 | 39,4 s | API, 1 fois |
| 4 | 2,427 | 0,999 | 2,427 | 2,055 | 0 | 12/12 | 38,4 s | API, 1 fois |
| 5 | 2,409 | 1,019 | 2,409 | 2,089 | 0 | 12/12 | 37,0 s | API, 1 fois |

**Verdict appliqué par le script : D.** Le seuil de mémoire passe dans les 5 passages. Mais la définition de « processus tué » compte tout redémarrage d'un pod du Cloud, et le pod de l'API a redémarré une fois par passage.

**Cause, d'après les données brutes (`pods.json`, `evenements.txt`, `echantillons.csv`)** : ce n'est pas un manque de mémoire.
- Le conteneur s'est terminé avec le code **1** (`Error`), et non 137 (`OOMKilled`).
- Il s'est arrêté environ 2 min 12 s après son lancement, **pendant le déploiement**, avant le repos et la retranscription.
- La mémoire de travail du nœud valait alors environ 1,0 Gio, et le compteur `oom_kill` du nœud est resté à 0.
- Explication : l'API attend la base 60 s au démarrage, puis s'arrête pour que l'orchestrateur la relance. C'est le comportement prévu (`cloud/db.py`, `migrer_avec_attente` ; D6). Sur un nœud de 2 CPU où tout démarre en même temps, PostgreSQL n'était pas prêt en 60 s (sonde `pg_isready` en échec).
- Ce redémarrage ne dit donc rien de la question posée. Il vient du banc, qui lance l'API en même temps que la base.

**Autres constats (hors règle)** :
- `memory.current` brut monte jusqu'à 3,85-4,0 Gio : le cache de fichiers remplit l'enveloppe. C'est attendu, et c'est pourquoi la règle porte sur la mémoire de travail.
- `memory.peak` vaut 4 Gio dès le début de chaque passage, à cause de l'import des images dans le nœud. Il est inutilisable ici : vider le cache ne remet pas ce compteur à zéro.
- RSS maximal du processus turbo : **1 630 Mo**, contre 2 164 à 2 674 Mo dans S0-1 ter. Ce n'est pas le même processeur, ni le même script. Constat, sans explication vérifiée.
- Temps de calcul : environ 37 à 39 s par bloc de 30 s avec 2 CPU, soit plus lent que le temps réel. La file de retranscription prend donc du retard sous charge continue (D12 : retard affiché).

### Correction du banc (écrite le 2026-12-22, avant l'essai 2)

- **Seul changement** : `mesurer.sh` déploie d'abord PostgreSQL (étiquette `etape=base`), attend qu'il soit prêt, puis déploie l'API et Nginx.
- `mesurer.sh` garde en plus les journaux de chaque conteneur du Cloud, et ceux de l'exécution précédente si un conteneur a redémarré.
- **La règle, le seuil, les définitions et `analyse.py` ne changent pas.** Un redémarrage d'un pod du Cloud compte toujours comme un processus tué.
- Raison : le verdict doit répondre à la question (la mémoire de l'ensemble), pas à un défaut d'ordre de démarrage du banc. Dans le déploiement réel, l'API démarrera aussi après une base déjà prête (S5-4).
- Les données de l'essai 1 restent versionnées, avec leur verdict littéral D.

### Essai 2 (2026-12-22, run GitHub Actions 51037502406, commit `16b6b44`) : verdict A

Données brutes : `results/essai-2/`. `analyse.py` est inchangé, et rejoué en local il donne le même `resultat.json`. Processeur du runner : **Intel Xeon 6975P-C** (2 CPU alloués au nœud). Ce n'est pas le processeur de l'essai 1 : GitHub Actions ne permet pas de le choisir.

| Passage | Mémoire de travail max (Gio) | au repos | pendant la retranscription | `anon` max | `oom_kill` | Blocs | Calcul médian par bloc | Pod redémarré |
|---|---|---|---|---|---|---|---|---|
| 1 | 2,822 | 0,997 | 2,822 | 2,576 | 0 | 12/12 | 16,5 s | aucun |
| 2 | 2,871 | 1,003 | 2,871 | 2,584 | 0 | 12/12 | 16,6 s | aucun |
| 3 | 2,879 | 1,042 | 2,879 | 2,601 | 0 | 12/12 | 16,4 s | aucun |
| 4 | 2,822 | 1,012 | 2,822 | 2,577 | 0 | 12/12 | 16,4 s | aucun |
| 5 | 2,818 | 0,991 | 2,818 | 2,567 | 0 | 12/12 | 16,6 s | aucun |

**Verdict appliqué par le script : A** (turbo dans un seul processus).
- Mémoire de travail ≤ 3,6 Gio : oui, dans les 5 passages. Le maximum vaut **2,879 Gio**, soit une marge de 0,72 Gio sous le seuil et de 1,12 Gio sous l'enveloppe.
- Aucun processus tué : `oom_kill` à 0, aucun pod évincé ni `OOMKilled`, aucun redémarrage dans `vidp`, 12 blocs sur 12.
- L'API a démarré du premier coup dans chaque passage : la base était prête avant elle.

**Écart entre les deux essais (constats, sans explication vérifiée)** :
- Sur le Xeon, le processus turbo monte à **2 040 Mo** de RSS, contre 1 630 Mo sur l'EPYC. La mémoire de travail maximale suit cet écart : 2,82-2,88 Gio, contre 2,32-2,44 Gio. Hypothèse non vérifiée : CTranslate2 choisit des noyaux de calcul différents selon le processeur, avec des tampons différents.
- Le calcul passe de 37-39 s à 16,4-16,6 s par bloc de 30 s. Sur ce Xeon, turbo suit donc le temps réel avec 2 CPU ; sur l'EPYC, non. **Le retard de retranscription dépend fortement du processeur du Cloud** : à mesurer sur la VM réelle (S5-4), et à prévoir affiché dans tous les cas (D12).
- La mémoire au repos ne change pas (environ 1,0 Gio dans les deux essais).
- Le bloc 5 est retranscrit en anglais (`langue: en`) dans les deux essais. C'est un défaut de la voix synthétique et du choix de langue, sans effet sur la mémoire. Cela confirme que la qualité ne se mesure pas avec ce banc.

**Limites du verdict** :
- La marge mesurée dépend du processeur : 1,16 Gio sous le seuil sur l'EPYC, 0,72 Gio sur le Xeon. Un autre processeur peut donner un autre chiffre. Il faut confirmer sur la VM de 4 Go (S5-4) avec ce même script, et repasser à D si la règle y échoue.
- Le nœud est un cgroup dans une VM de GitHub, pas une VM de 4 Go : le noyau et le système de la VM n'y sont pas comptés (voir « Adaptations et limites »).
- L'API reste au repos pendant la mesure. Une charge d'envois simultanés n'est pas mesurée ici.
- Si, en production, l'API démarre avant que la base soit prête, elle redémarrera une fois, comme à l'essai 1. C'est le comportement prévu (D6), sans lien avec la mémoire.
- Chaque passage attend jusqu'à 300 s les pods de `kube-system`. Cette attente ne peut pas réussir, car les pods `helm-install` se terminent sans jamais être prêts. Le script continue ensuite, comme à l'essai 1. Le seul effet est sur la durée du banc.
