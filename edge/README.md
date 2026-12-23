# edge/

Services du nœud Edge : source (rejeu à vitesse réelle), ingestion, branche image (ffmpeg), branche son (VAD, faster-whisper), politique adaptative, buffer (fichiers + SQLite), module d'envoi.

Décisions : D1, D3, D4, D5, D7 (voir `docs/JOURNAL.md`). Contrat entre les blocs : `docs/INTERFACES.md`.

## Un seul conteneur par Edge

`python -m edge` lance l'API de santé (`/healthz`, `/readyz`) et, dans le même processus, les blocs du pipeline, chacun dans son fil d'exécution (`blocs.py`). Les blocs ne communiquent que par le volume de l'Edge (`EDGE_BUFFER_DIR`), jamais par appel direct.

| Bloc | Fichier | État |
|---|---|---|
| Découpeur (S1-2) | `decoupeur.py` | fait |
| Transcripteur brouillon (S1-3) | `transcripteur.py` | fait |
| Envoyeur (S1-5) | `envoyeur.py` | fait (tranche minimale) |

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `EDGE_NODE_ID` | obligatoire | identité du nœud (`edge-a`, `edge-b`) |
| `EDGE_BUFFER_DIR` | `/data/buffer` | volume de l'Edge |
| `EDGE_SOURCE_URL` | vide (découpeur arrêté) | `rtsp://camera:8554/cam1`, un fichier vidéo, `mire` (image et son de test de ffmpeg) ou `mire:<durée en s>` |
| `EDGE_SOURCE_FINIE` | déduit de la source | `true` : la source s'arrête pour de bon ; quand ffmpeg finit sans erreur, la vidéo est terminée (`fin.json`, `PUT …/fin`) et n'est plus relancée. Déduit : oui pour un fichier ou `mire:<durée>`, non pour RTSP et `mire`. `true` avec une caméra `CAMERA_BOUCLE=0` |
| `EDGE_FLUX` | `cam1` | nom du flux, début de l'identifiant des vidéos |
| `EDGE_TITRE` | `Caméra 1` | titre des vidéos du flux |
| `EDGE_IMPORTS_DIR` | vide (ingestion arrêtée) | dossier des fichiers importés, sur son propre volume (`/data/imports` en dev) |
| `EDGE_IMPORT_TEMPS_REEL` | `true` | fichiers importés découpés à vitesse réelle (charge d'une caméra de plus) ; `false` : aussi vite que possible |
| `EDGE_CLOUD_URL` | `http://cloud:8000` | adresse du Cloud pour l'envoyeur |
| `EDGE_TLS_CA` | — | mTLS (S5-1), avec `EDGE_CLOUD_URL` en `https://` : CA qui a signé le certificat du Cloud (sinon celles du système) |
| `EDGE_TLS_CERT`, `EDGE_TLS_CLE` | — | certificat et clé de cet Edge, montés en fichiers ; son CN doit être `EDGE_NODE_ID` |
| `EDGE_ENVOYEUR` | `true` | `false` : envoyeur non démarré |
| `EDGE_ENVOIS_SIMULTANES` | `2` | envois simultanés vers le Cloud (S2-2) |
| `EDGE_PART_RATTRAPAGE` | `0.3` | part des octets donnée au rattrapage (S2-2) |
| `EDGE_PLAFOND_ENVOI_MO` | `256` | jauge des paliers : octets en attente d'envoi (S2-3) |
| `EDGE_PLAFOND_ORIGINAUX_MO` | `4096` | espace des morceaux de l'original (S2-3) |
| `EDGE_TRAITEMENT` | `edge` | `cloud` : baseline Cloud-only, l'Edge ne garde que l'original et l'envoie (#117) |
| `EDGE_AUDIO_OPUS` | `true` | l'audio des blocs est encodé en Opus et envoyé au Cloud (#116), qui le retranscrit ; condition du déport (S3-2). `false` : ni retranscription au Cloud ni déport (#136) |
| `EDGE_POLITIQUE_RETARD_HAUT_S` / `_BAS_S` | `90` / `45` | retard de traitement : Edge débordé / de nouveau à l'aise (S3-2) |
| `EDGE_POLITIQUE_AUTONOMIE_BASSE_S` / `_HAUTE_S` | `300` / `600` | autonomie du buffer : lien mauvais / de nouveau bon (S3-2) |
| `EDGE_POLITIQUE_DUREE_MIN_S` | `60` | durée minimale d'une décision (S3-2) |
| `EDGE_TRANSCRIPTEUR` | `true` | `false` : transcripteur arrêté |
| `EDGE_WHISPER_MODELE` | `small` | modèle faster-whisper (D7) |
| `EDGE_WHISPER_DOSSIER` | `/opt/whisper` dans l'image | dossier des modèles ; `small` y est inclus (`<dossier>/small/model.bin`). Hors de l'image, le modèle y est téléchargé au premier usage |
| `EDGE_WHISPER_THREADS` | `0` | fils de calcul de Whisper, `0` = choix de CTranslate2 |
| `EDGE_BUDGET_BLOC_S` | `15` | budget de calcul d'un bloc de 30 s (D7) quand le lien vers le Cloud est disponible |
| `EDGE_FENETRE_LIEN_S` | `60` | lien jugé disponible si le Cloud a confirmé un élément depuis moins de ce délai |
| `EDGE_RETARD_MAX_S` | vide | garde-fou de D7 : bloc en attente depuis plus longtemps non transcrit ; vide = désactivé (seuil de D5 à mesurer) |

## Découpeur

Un seul ffmpeg par flux : segments HLS de 6 s en 360p et 480p (image clé toutes les 2 s, débit plafonné), blocs audio WAV 16 kHz mono de 30 s, et un descripteur JSON par élément terminé dans `a-envoyer/` ou `a-transcrire/`. Si ffmpeg s'arrête (coupure de la caméra, plantage), il est relancé avec une attente croissante ; la vidéo reste la même et la numérotation continue (nouvelle « reprise »). Après un redémarrage du conteneur, le découpeur reprend la vidéo en cours grâce à `flux/<flux>.json` et `etat.json`.

**Original** (D1, D4 ; décision du 2026-12-16) : le même ffmpeg recopie aussi la source sans la réencoder (`-c copy`), en morceaux d'environ 6 s coupés sur ses images clés : `videos/<video>/original/orig_NNNNNN.ts`, numérotés comme les segments sans jamais revenir en arrière (compteur `prochain_original` de `etat.json`, passé à ffmpeg à chaque relance), avec leurs bornes dans `original/morceaux-rN.csv` (secondes depuis le début de la reprise N, même horloge que les segments). Les bornes des morceaux suivent les images clés de la caméra, pas celles des segments (en direct, décalage constaté d'environ 1 s, selon le moment où l'Edge se branche) : pour rattraper un segment, on prend les morceaux qui couvrent son intervalle. Une recopie ne décode rien, donc ne coûte presque pas de CPU ; le disque suit le débit de la caméra. Pas d'original pour la mire. Chaque morceau terminé reçoit un descripteur (type `original`) dans `originaux/` ; il n'est jamais envoyé : le buffer s'en sert pour protéger l'original puis le supprimer (S2-3). Le découpeur ne republie pas un morceau dont le fichier a déjà disparu (traité par le buffer), et ses compteurs avancent d'après les listes de ffmpeg, même quand `etat.json` a pris du retard après un arrêt brutal.

Si la sortie de l'original tombe en panne (disque plein, dossier disparu), le comportement dépend de la version de ffmpeg : la 6.1 continue le 360p, le 480p et l'audio et ne signale l'erreur qu'à son arrêt (l'original manque jusqu'à la reprise suivante) ; le découpeur le repère et journalise « original en retard ou en panne » quand le 480p a 3 segments d'avance (`RETARD_ORIGINAL_MAX`), une fois par reprise ; la 8.x s'arrête entièrement, et le découpeur la relance (nouvelle reprise, dossier `original/` recréé). Version de l'image (Debian trixie, 7.1) non vérifiée. Risque : avec un disque d'originaux plein, une version qui s'arrête relancerait ffmpeg en boucle et le direct serait perdu ; la parade relève du buffer (S2-3).

Essai rapide hors conteneur (ffmpeg installé) :

```
python -c "from pathlib import Path; from edge.decoupeur import *; \
Decoupeur(ConfigDecoupeur('edge-a', 'cam1', 'Essai', 'mire:40', Path('/tmp/buffer'), temps_reel=False)).executer_reprise()"
ls /tmp/buffer/a-envoyer /tmp/buffer/a-transcrire
```

**Fin de la vidéo** (#169 ; contrat, section 7 : « fin n'est envoyée que si le flux s'arrête pour de bon ») : quand la source est **finie** et que ffmpeg s'arrête sans erreur (code 0), la vidéo est terminée. Le découpeur écrit `videos/<video>/fin.json`, le corps du `PUT …/fin` (`{"dernier_segment", "fin"}`), une seule fois. Il dépose ensuite son descripteur (type `fin`) dans `a-envoyer/`, puis ne relance plus ffmpeg : il ne rejoue pas la source.

- **Source finie :** un fichier ou `mire:<durée>` ; non pour RTSP ni `mire`. Pour une caméra sans boucle (`CAMERA_BOUCLE=0`), il faut le déclarer par `EDGE_SOURCE_FINIE=true` : une caméra RTSP qui plante et redémarre fait aussi sortir ffmpeg avec le code 0 (constaté avec MediaMTX). Une caméra en boucle n'envoie donc jamais de fin.
- **`dernier_segment` :** le numéro du dernier segment ; en traitement `cloud`, celui du dernier morceau de l'original (décision de Luciano du 2026-12-23).
- **Import :** même chose à la fin du fichier, avant `decoupe.json`.
- **Après un redémarrage du conteneur :** une vidéo terminée n'est pas rouverte ; le découpeur reste au repos. Pour une nouvelle vidéo, changer `EDGE_FLUX` ou effacer `flux/<flux>.json`.
- **Limite :** un import découpé avant cette version n'aura pas de fin.

Tests : `pytest tests/test_decoupeur.py` (ignorés si ffmpeg est absent).

## Traitement « cloud » : baseline Cloud-only (#117)

`EDGE_TRAITEMENT=cloud` (contrat, section 7 ; décision de Luciano du 2026-12-22). L'Edge n'analyse rien, et le Cloud fait tout avec le même modèle final qu'en Edge-first (D7 : comparaison juste).

- `video.json` porte `traitement` = `cloud`. Le traitement est fixé à la création de la vidéo : une vidéo reprise après un redémarrage garde le sien, même si la variable a changé.
- Le découpeur lance un ffmpeg à une seule sortie : l'original, en morceaux d'environ 6 s, recopié sans réencodage (`-c copy`). Il n'y a ni 360p, ni 480p, ni WAV, donc le transcripteur n'a rien à faire. La mire n'a pas de flux encodé à recopier : elle est encodée une fois, comme le ferait une caméra (H.264, image clé toutes les 2 s, AAC).
- Chaque descripteur `original` va dans `a-envoyer/` au lieu de `originaux/`. L'envoyeur l'envoie par l'appel des segments, `PUT /api/v1/segments/{node}/{video}/original/{n}`, avec les mêmes en-têtes, et le partage direct / rattrapage s'applique.
- La fin de la vidéo (`fin_s` de `etat.json`) suit les morceaux de l'original : une reprise après une coupure reprend après le dernier morceau.

Limites :
- les paliers ne diffèrent pas les morceaux de l'original (le Cloud-only est la référence de comparaison, il n'a pas de dégradation) ;
- le plafond des originaux (S2-3) ne s'applique pas : les morceaux envoyés restent sur le disque de l'Edge ;
- les fichiers importés suivent encore le traitement « edge ».

## Ingestion des imports (S1-1)

Un fichier vidéo de n'importe quel format, déposé dans `$EDGE_IMPORTS_DIR/entree/`, est inspecté par `ffprobe` puis ramené au format interne, celui de la caméra simulée. Sans exigence de temps réel (S1-a) :

- H.264 8 bits, sans images B ;
- petit côté ≤ 720, sans agrandissement ;
- rotation du téléphone appliquée, pixels carrés, entrelacement retiré ;
- 30 images/s au plus, à cadence fixe ;
- une image clé toutes les 2 s ;
- son AAC 48 kHz stéréo, pris sur la piste par défaut.

Un fichier n'est pris que quand sa taille ne bouge plus. Les noms commençant par `.` ou finissant par `.tmp` ou `.part` sont ignorés : copier sous un tel nom, puis renommer.

Chaque fichier finit dans l'un de deux dossiers. Le fichier déposé y est toujours gardé, tel quel, en `source.<ext>` :

- `acceptes/<id>/` : `normalise.mp4` et `ingestion.json`, qui contient ce que ffprobe a vu, le fichier produit et les avertissements de ffmpeg. Un fichier en partie abîmé est accepté pour ce qui se décode, avec `incomplet: true` quand la sortie dure moins de 90 % de la durée annoncée ;
- `quarantaine/<id>/` : `raison.json`. Les raisons possibles sont :
  - `illisible` : ffprobe n'y comprend rien (fichier vide, coupé avant son index, pas une vidéo) ;
  - `sans-image` : son seul, ou MP3 avec pochette ;
  - `doublon` : même contenu déjà accepté ;
  - `echec-normalisation` ;
  - `delai-depasse`.

`bilan.json` compte les fichiers acceptés, les incomplets et les quarantaines par raison. Rien n'est supprimé. `<id>` = nom du fichier ramené à `[a-z0-9-]` + 12 caractères du SHA-256. Un arrêt pendant un traitement remet le fichier dans `entree/`.

En dev :

```
docker compose -f docker-compose.dev.yml cp video.mov edge-a:/data/imports/entree/
docker compose -f docker-compose.dev.yml exec edge-a cat /data/imports/bilan.json
```

Découpe des imports (`edge/importeur.py`, #113) : chaque dossier de `acceptes/`, du plus ancien au plus récent et un à la fois, est passé au découpeur. La vidéo s'appelle `imp-<id>`, en mode `import`, avec pour titre le nom du fichier déposé ; ses segments et blocs suivent le même chemin que le direct (transcription, envoi). Il n'y a pas de morceaux d'original : l'original est `source.<ext>`, déjà gardé tel quel. Lecture à vitesse réelle par défaut (`EDGE_IMPORT_TEMPS_REEL`). Le fichier fini, `decoupe.json` est écrit et le fichier n'est plus repris ; après un arrêt, la découpe repart à la fin du dernier segment publié. Un fichier qui échoue 5 fois de suite est laissé de côté jusqu'au redémarrage (journal d'erreur, rien n'est supprimé).

Imports et buffer plein (D4 : « ralentir la lecture du fichier », pas de paliers) : quand la jauge des paliers (`etat-buffer.json`) atteint 50 % (entrée du palier 1), l'importeur arrête proprement ffmpeg et n'en lance plus ; il reprend à la fin du dernier segment publié quand la jauge redescend à 30 % (sortie du palier 1). L'import avance ainsi au rythme de l'envoi, sans que la pause compte comme un échec. ffmpeg est arrêté et non suspendu : avec `-re`, il rattraperait d'un coup le temps de la pause.

Pas encore fait : afficher la progression (D1 ter) ; ralentir la lecture des imports sous pression du buffer au lieu de changer de palier (D4).

Tests : `pytest tests/test_ingestion.py`. Les fichiers de test sont fabriqués par ffmpeg avec les caractéristiques de la matrice : webcam H.264, téléphone vertical HEVC 10 bits avec rotation, sans son. S'y ajoutent les cas difficiles : images/s variables, deux pistes son, entrelacé, anamorphosé, WebM, fichiers coupés, son seul, MP3 avec pochette, fichier vide ou aléatoire.

## Transcripteur

Il lit les descripteurs `audio` de `a-transcrire/`, du plus ancien au plus récent. Pour chaque bloc : détection de voix (VAD Silero de faster-whisper), langue choisie entre `fr` et `en`, transcription faster-whisper `small` en int8 sur CPU (faisceau 1, VAD, `condition_on_previous_text=False`). Il écrit `videos/<video>/st/blk_NNNNNN.json` (schéma S, temps ramenés à la vidéo), dépose le descripteur `st` dans `a-envoyer/`, puis range le descripteur `audio` dans `transcrit/`. Un bloc sans voix est quand même envoyé, avec `voix` = `false` et aucun segment ; le modèle n'est chargé qu'au premier bloc qui contient de la voix.

Le journal « bloc transcrit » dit pourquoi un bloc a, ou n'a pas, de texte (champs hors schéma S) : `parole_s` (parole trouvée par la VAD), `langue_detectee` et `proba_detectee`, `segments_bruts` (segments rendus par Whisper avant le retrait des textes vides), `rejets_compression` et `rejets_logprob` (passes de décodage refusées, chacune relancée à une température plus haute avec 5 hypothèses : le chemin coûteux), `fenetres_ecartees` (fenêtres jetées par le filtre « pas de parole » de faster-whisper : `no_speech_prob` > 0,6 et probabilité moyenne < -1), et, s'il y a des segments, `temperature_max`, `no_speech_max` et `logprob_min`. Ces compteurs viennent des messages de débogage de faster-whisper 1.2, qui ne sortent pas dans les journaux du service.

Budget de D7 : Whisper tourne dans un processus à part (`MoteurIsole`), lancé au premier bloc et arrêté sur-le-champ si un bloc dépasse `EDGE_BUDGET_BLOC_S` (15 s) alors que le lien vers le Cloud est disponible (une confirmation depuis moins de `EDGE_FENETRE_LIEN_S`, 60 s, lue sur la date du dossier `envoye/`). Le bloc part alors comme brouillon abandonné (`voix` = `true`, aucun segment : à transcrire au Cloud, docs/INTERFACES.md section 6) et le journal dit « brouillon abandonné ». Lien coupé : le bloc est terminé. Le processus est relancé au bloc suivant, modèle rechargé (temps compté dans ce bloc). Garde-fou : `EDGE_RETARD_MAX_S` (désactivé par défaut, seuil de D5 à mesurer) saute Whisper pour un bloc trop en retard.

Après un arrêt, un bloc dont le descripteur `st` existe déjà (dans `a-envoyer/` ou `envoye/`) n'est pas retranscrit : le Cloud ne reçoit jamais deux versions différentes du même bloc.

Tests : `pytest tests/test_transcripteur.py`. Ils utilisent un faux moteur, sauf pour la détection de voix sur un bloc silencieux ; le modèle `small` n'y est pas téléchargé.

## Audio des blocs en Opus (#116)

`audio.py` (bloc `audio`, actif par défaut ; `EDGE_AUDIO_OPUS=false` l'arrête). Le Cloud retranscrit tous les blocs avec son modèle final (D7 révisé) ; il reçoit pour cela l'audio de chaque bloc, en Opus dans un conteneur Ogg, 24 kbit/s, mono, au lieu du WAV de 16 kHz (≈ 256 kbit/s). Contrat de l'agent D sur #20, validé par Luciano le 2026-12-22.

- Entrée : les descripteurs WAV (`audio`, variante `audio`) de `a-transcrire/` et de `transcrit/`, lus sans être déplacés. Le bloc ne dépend donc pas du transcripteur : l'audio part aussi quand le brouillon est abandonné, quand le transcripteur est désactivé, ou quand le flux est déporté (S3-2).
- Sortie : `videos/<video>/audio/blk_NNNNNN.opus` (ffmpeg écrit un `.tmp`, renommé ensuite, D4), puis un descripteur `audio`, variante `opus` (clé `<node>/<video>/<bloc>/opus`), déposé dans `a-envoyer/`.
- Envoi : `PUT /api/v1/audio/{node}/{video}/{bloc}`, `Content-Type: audio/ogg`, avec les en-têtes de F4. Ordre : vidéo → sous-titres → 360p → audio → 480p. Les blocs audio sont partagés entre direct et rattrapage, comme les segments.
- Paliers : dès le palier 1, l'audio est différé avec le 480p ; le brouillon reste alors le sous-titre (dégradation déclarée). Son fichier est toujours gardé, puisqu'il ne se refait pas depuis l'original.
- Reprise : un bloc dont le descripteur `opus` existe déjà (`a-envoyer/` ou `envoye/`) n'est pas réencodé ; un `.tmp` laissé par un arrêt est réécrit. Un bloc raté (WAV absent, ffmpeg en erreur) est journalisé et ignoré jusqu'au redémarrage.

Coût en CPU de l'encodage : non mesuré.

Tests : `pytest tests/test_audio.py` (ffmpeg réel : flux Opus mono, conteneur Ogg, durée du bloc).

## Envoyeur

Parcourt `a-envoyer/` et envoie chaque élément au Cloud par un `PUT` adressé par sa clé (`docs/INTERFACES.md`, section 7) : la vidéo (`video.json`), sa fin quand elle est terminée (`fin.json`, `PUT …/fin`, #169), puis les sous-titres (les plus récents d'abord), puis les segments 360p, puis 480p. Les éléments d'une vidéo attendent que la vidéo soit confirmée, sinon le Cloud répondrait 404.

| Réponse | Effet |
|---|---|
| 200, 201 | confirmé : descripteur déplacé dans `envoye/` |
| 409, 422 | erreur journalisée, pas de nouvel essai ; le descripteur reste dans `a-envoyer/` (rien n'est jeté) |
| autre code, délai dépassé, Cloud injoignable | nouvel essai après 2 s |

Le `PUT` est idempotent : si la confirmation se perd, le rejeu reçoit 200 « déjà reçu ».

Module d'envoi (S2-2) :

| Mécanisme | Réglage (défaut) |
|---|---|
| Envois simultanés : des fils d'envoi ne font que le HTTP ; seul le fil de l'envoyeur écrit dans la base | `EDGE_ENVOIS_SIMULTANES` (2) |
| Délai de connexion court, puis délai par opération réseau (un gros segment sur un lien lent n'est pas coupé tant qu'il progresse) | 3 s, 10 s |
| Connexion réutilisée ; nouvelle connexion après toute erreur (S0-2) | — |
| Backoff du lien : Cloud injoignable → plus d'envoi pendant 0,5 s, 1 s, 2 s… plafonné à 5 s, puis une seule requête « sonde » jusqu'au premier succès | 0,5 s → 5 s |
| Backoff de l'élément : réponse non confirmée (5xx, 404…) → nouvel essai après 1 s, 2 s, 4 s… plafonné à 60 s | 1 s → 60 s |
| Aléa de ±20 % sur chaque délai (deux Edge ne réessaient pas en même temps) | 20 % |

### Partage du débit direct / rattrapage (D4)

Après une coupure, l'Edge a du retard à rattraper alors que de nouveaux segments continuent
d'arriver. Sans règle, le retard passerait d'abord et le direct prendrait de plus en plus de
retard ; à l'inverse, le retard ne se viderait jamais tant que le lien reste juste.

| Règle | Réglage (défaut) |
|---|---|
| Un segment produit il y a plus de 12 s (deux segments) est du rattrapage, sinon du direct | 12 s |
| Le rattrapage reçoit 30 % des octets envoyés sur une fenêtre glissante de 30 s, le direct le reste | `EDGE_PART_RATTRAPAGE` (0,3), 30 s |
| Une file vide laisse tout le débit à l'autre : rien n'attend pour rien | — |
| Vidéo et sous-titres passent avant, hors partage ; dans chaque file, 360p avant 480p, puis le plus ancien d'abord | — |

Le partage décide de l'ordre de départ des envois ; il ne bride pas le débit lui-même. Avec
plusieurs envois simultanés, la part de 30 % est donc approchée. Les valeurs sont des points de
départ, à mesurer (S6). La colonne `flux` de la base note le flux de chaque élément envoyé.

## Buffer (S2-1)

`buffer.py` : les fichiers font foi pour le contenu (descripteurs et données, écrits par les producteurs en `.tmp` puis renommés), la base `buffer.sqlite3` (à la racine du volume) pour l'état. L'envoyeur est le seul à écrire dans la base : il y inscrit chaque nouveau descripteur, puis suit l'élément (`en_attente`, `differe` depuis S2-3, `confirme`, `refuse`, `perdu`, essais, prochain essai). Schéma version 3 depuis #116 : l'audio Opus prend la priorité 3, le 480p passe à 4. Une base en version 1 ou 2 est migrée à l'ouverture. Journal WAL et `synchronous=FULL`.

Au démarrage, avant les autres blocs, la vérification remet fichiers et base en accord : descripteur `.tmp` complet publié (incomplet : compté perdu), élément confirmé encore dans `a-envoyer/` déplacé sans nouvel envoi, fichier absent ou empreinte fausse comptés perdus, descripteurs non inscrits inscrits.

Pertes (produits − reçus une seule fois), par raison, dans la table `compteurs` : `fichier_absent`, `empreinte`, `refuse` (409, 422), `descripteur_absent`, `descripteur_illisible`, `descripteur_incomplet`, et depuis S2-3 `original_absent`, `rattrapage_echoue`. Rien n'est jeté : le descripteur d'un élément perdu reste dans `a-envoyer/`.

Lire l'état d'un Edge :

```
sqlite3 /data/buffer/buffer.sqlite3 "SELECT etat, count(*), sum(octets) FROM elements GROUP BY etat; SELECT * FROM compteurs"
```

Tests : `pytest tests/test_buffer.py` (dont arrêts brutaux par `kill -9` à chaque étape).

## Paliers de dégradation et originaux (S2-3)

`paliers.py`, appelé par l'envoyeur au plus une fois par seconde. Principe de D4 : « ne pas produire ce qu'on ne pourra pas envoyer », mais rien n'est jeté.

**Jauge** : octets en attente d'envoi, divisés par `EDGE_PLAFOND_ENVOI_MO`.

| Palier | Entrée | Sortie | Ce qui part |
|---|---|---|---|
| 0 | — | — | tout |
| 1 | jauge ≥ 50 % | jauge < 30 % | vidéo, sous-titres, 360p (le 480p et l'audio Opus sont différés) |
| 2 | jauge ≥ 80 % | jauge < 60 % | vidéo et sous-titres seulement (360p, 480p et audio différés) |

Le palier monte aussitôt. Il ne redescend qu'après au moins 60 s dans le palier, et sous le seuil de sortie (hystérésis : on n'oscille pas autour d'un seuil). Les segments en cours d'envoi ne sont jamais différés.

**Segment différé** : il sort de la file d'envoi. Si des morceaux de l'original le couvrent entièrement, son fichier est supprimé ; sinon (mire, morceau pas encore publié), le fichier est gardé. Son descripteur reste dans `a-envoyer/`, donc le découpeur ne le republie pas.

**Rattrapage, après la crise** : il commence quand le palier est revenu à 0 depuis au moins 60 s et que la jauge est sous 30 %. Les segments différés reviennent dans la file un par un, 360p avant 480p, le plus ancien d'abord :
- tels quels si leur fichier est là ;
- sinon réencodés depuis les morceaux de l'original, avec les mêmes réglages que le découpeur (un seul ffmpeg à la fois, dans un fil à part).

Ils partent ensuite comme du rattrapage (partage de S2-2). Le rattrapage se met en pause dès que la jauge repasse 30 %. Un réencodage raté est réessayé 30 s plus tard ; après 5 échecs, le segment est compté perdu (`rattrapage_echoue`). Un segment différé qu'on ne peut plus refaire (ni fichier, ni original) est compté perdu (`original_absent`).

Le plafond doit valoir au moins une dizaine de segments. Sinon, un seul segment remis dans la file ferait remonter le palier.

**Originaux** : chaque morceau (file `originaux/`) est indexé dans la table `originaux`.
- **Protection** : un morceau est protégé tant qu'un segment 360p ou 480p qui le chevauche n'est pas définitif (confirmé, refusé ou perdu).
- **Suppression** : au-delà de `EDGE_PLAFOND_ORIGINAUX_MO`, les morceaux non protégés sont supprimés, les plus anciens d'abord, jusqu'à 90 % du plafond. Le descripteur reste.
- **Refus visible** : s'il ne reste que des morceaux protégés au-dessus du plafond, les nouvelles vidéos sont refusées. Le journal l'indique en erreur, et le découpeur ne commence pas de nouvelle vidéo tant que dure le refus (il réessaie avec son attente croissante).

État lisible à tout moment dans `etat-buffer.json` (racine du volume) : palier, jauge, éléments et octets en attente, segments différés, octets d'originaux, refus des nouvelles vidéos.

Pas encore fait : les fichiers importés devraient ralentir leur lecture au lieu de changer de palier (D4). Il n'y a pas encore d'importation : les paliers s'appliquent aux vidéos en direct. ffmpeg continue de produire le 480p pendant les paliers, puisque changer ses sorties imposerait de le relancer : le palier économise le lien et la place du buffer, pas le CPU.

Tests : `pytest tests/test_paliers.py` (avec ffmpeg : réencodage réel, et critère de fin de S2-3 : découpeur plus rapide que le lien, paliers, puis rattrapage depuis l'original, zéro perte).

## Politique adaptative (S3-2)

`politique.py`, évaluée par le fil de l'envoyeur au plus une fois toutes les 5 s. Une décision par flux (le flux d'une vidéo est son identifiant sans l'horodatage : `cam1-20261222-091100` → `cam1`), selon la grille de D5 :

| Edge | Lien | Décision | Effet aujourd'hui |
|---|---|---|---|
| à l'aise | bon ou mauvais | `edge` | tout sur l'Edge ; si le lien est mauvais, les paliers (S2-3) s'en chargent |
| débordé | bon | `deport` | le transcripteur ne lance plus Whisper pour ce flux (#132) ; le Cloud transcrit ses blocs depuis l'audio Opus. Avec `EDGE_AUDIO_OPUS=false`, décidé et publié, sans effet |
| débordé | mauvais | `degrade` | paliers, retard assumé (limite déclarée) |

Signaux, tous lus sur place (D5 : on ne sonde pas le lien) :
- **autonomie du buffer** (signal principal) : temps avant que les octets en attente atteignent `EDGE_PLAFOND_ENVOI_MO`, au rythme où ils montent sur les 60 dernières secondes (pente des moindres carrés : une alternance rapide de débit s'annule). Le lien est aussi jugé mauvais quand l'envoyeur le voit coupé ou qu'un palier est actif. Après une coupure, il faut 10 s d'observation avant de le juger de nouveau bon ;
- **retard de traitement** : âge du plus ancien bloc audio qui attend le transcripteur dans `a-transcrire/` ;
- **confiance de Whisper** : `logprob` moyen des 4 derniers blocs transcrits de la vidéo en cours ; un bloc est « douteux » sous −1 (seuil de rejet par défaut de faster-whisper). Il est signalé sans action : le Cloud retranscrit déjà tous les blocs (D7 révisé).

**Déport** (#132) : pour un flux déporté, le transcripteur ne lance pas Whisper. Il lit la décision dans `politique.json` à chaque bloc. La VAD seule dit si le bloc contient de la parole ; s'il en contient, il part comme un brouillon abandonné (`voix` = true, aucun segment), comme avec le budget de D7, et le Cloud le transcrit à partir de son audio Opus. Le retard du flux redescend donc vite, et la politique le rend à l'Edge après la durée minimale. Sans audio Opus (`EDGE_AUDIO_OPUS=false`), le Cloud n'aurait rien à transcrire : la décision `deport` reste publiée, avec `applique` = false, et Whisper continue.

**Stabilité** : deux seuils par signal (hystérésis), et une décision tient au moins `EDGE_POLITIQUE_DUREE_MIN_S`.

**Visibilité** : chaque changement est journalisé (`décision de politique`, avec la raison, l'action et les signaux), et l'état de chaque flux est écrit dans `politique.json` à la racine du volume (décision, `applique`, action, raison, nombre de changements, signaux, `maj` en UTC).

Les seuils sont des valeurs de départ, à fixer par la mesure (D5, S6).

Tests : `pytest tests/test_politique.py` (critère de fin de S3-2 : décisions stables quand le débit du lien varie fort et vite, et qui suivent les tendances durables).

Tests : `pytest tests/test_envoyeur.py` (faux Cloud : 201, 200 au rejeu, 503 une fois sur trois).

Image : `edge/Dockerfile` (ffmpeg de Debian inclus). Le modèle `small` de faster-whisper est **inclus dans l'image** (D6 ; D12 : pas d'Internet à la démo) : téléchargé à la construction depuis `Systran/faster-whisper-small`, à la révision mesurée par S0-1 (`536b066…`, arguments `WHISPER_*` du Dockerfile), dans `/opt/whisper/small`. À l'exécution, `HF_HUB_OFFLINE=1` interdit tout accès à Hugging Face : un modèle absent est une erreur, pas un téléchargement. L'image grossit de la taille du modèle (taille non mesurée ici).

## Métriques (S4-1, partie A)

`GET /metrics` rend les métriques au format texte de Prometheus (bibliothèque `prometheus-client`, D8). Définies dans `edge/metriques.py` :

| Métrique | Type | Sens |
|---|---|---|
| `vidp_edge_elements_publies_total{type,variante,mode}` | compteur | descripteurs déposés par le découpeur (segment, audio, original) |
| `vidp_edge_retard_publication_secondes{variante}` | histogramme | direct : publication d'un segment − fin de ses images dans la vidéo |
| `vidp_edge_reprises_ffmpeg_total{mode}` | compteur | lancements de ffmpeg (une relance = une reprise) |
| `vidp_edge_blocs_transcrits_total{resultat}` | compteur | blocs traités : `texte`, `sans_voix`, `abandonne` |
| `vidp_edge_brouillons_abandonnes_total{cause}` | compteur | brouillons abandonnés (D7) : `budget` ou `retard` |
| `vidp_edge_calcul_bloc_secondes` | histogramme | `calcul_s` de chaque bloc |
| `vidp_edge_retard_transcription_secondes` | histogramme | sous-titres prêts − bloc audio prêt (attente et calcul) |
| `vidp_edge_imports_total{resultat}` | compteur | fichiers importés : `accepte` ou raison de la quarantaine |
| `vidp_edge_imports_decoupes_total` | compteur | imports découpés en entier |
| `vidp_edge_imports_pauses_total` | compteur | pauses des imports, buffer trop plein (D4) |

Aucun libellé par vidéo ni par segment, pour garder un nombre de séries borné ; l'identifiant de l'événement est dans les journaux. Les compteurs repartent de zéro au redémarrage du conteneur (comportement normal de Prometheus, que `rate()` absorbe). Pas encore fait : les horodatages transportés avec l'événement jusqu'au Cloud (changement de contrat).

### Partie B (#143) : envoyeur, buffer, paliers, politique, audio

| Métrique | Type | Sens |
|---|---|---|
| `vidp_edge_envois_total{variante, issue}` | compteur | réponses aux envois : `confirme` (201), `deja_recu` (200), `refuse` (409, 422), `erreur_cloud` (autre code, nouvel essai), `reseau` (Cloud injoignable) |
| `vidp_edge_octets_confirmes_total{variante, flux}` | compteur | octets confirmés, par part du débit : `direct`, `rattrapage` (S2-2) ; `hors_partage` pour la vidéo et les sous-titres |
| `vidp_edge_sejour_secondes{variante}` | histogramme | **étape « attente et envoi »** : confirmation du Cloud − `produit` du descripteur ; une coupure s'y voit (seuils jusqu'à 1 h) |
| `vidp_edge_duree_requete_secondes` | histogramme | durée d'un PUT qui a reçu une réponse |
| `vidp_edge_attente_elements`, `vidp_edge_attente_octets` | jauges | backlog du protocole : éléments et octets en attente d'envoi (jauge des paliers) |
| `vidp_edge_palier` | jauge | palier actif (0, 1, 2) |
| `vidp_edge_lien_coupe` | jauge | 1 quand l'envoyeur voit le Cloud injoignable |
| `vidp_edge_originaux_octets` | jauge | espace des morceaux de l'original |
| `vidp_edge_pertes{raison}` | jauge | pertes cumulées par raison, **lues dans les compteurs du buffer** (S2-1) : contrairement à un compteur Prometheus, elles survivent à un redémarrage, comme la définition des pertes du protocole |
| `vidp_edge_decision{flux, decision}` | jauge | décision de la politique (S3-2) : 1 pour la décision en cours, 0 pour les autres |
| `vidp_edge_changements_decision_total{flux, decision}` | compteur | changements de décision |
| `vidp_edge_blocs_opus_total{resultat}` | compteur | blocs audio encodés en Opus (`encode`) ou en échec (`echec`) |

Les jauges sont mises à jour par le fil de l'envoyeur au plus une fois par période des paliers (5 s). Le libellé `flux` de la politique est le nom de la caméra : une valeur par caméra, donc un nombre de séries borné.
