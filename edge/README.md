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
| `EDGE_FLUX` | `cam1` | nom du flux, début de l'identifiant des vidéos |
| `EDGE_TITRE` | `Caméra 1` | titre des vidéos du flux |
| `EDGE_IMPORTS_DIR` | vide (ingestion arrêtée) | dossier des fichiers importés, sur son propre volume (`/data/imports` en dev) |
| `EDGE_CLOUD_URL` | `http://cloud:8000` | adresse du Cloud pour l'envoyeur |
| `EDGE_ENVOYEUR` | `true` | `false` : envoyeur non démarré |
| `EDGE_TRANSCRIPTEUR` | `true` | `false` : transcripteur arrêté |
| `EDGE_WHISPER_MODELE` | `small` | modèle faster-whisper (D7) |
| `EDGE_WHISPER_DOSSIER` | `/modeles` dans l'image | où le modèle est téléchargé et gardé (volume `whisper-modeles` en dev) |
| `EDGE_WHISPER_THREADS` | `0` | fils de calcul de Whisper, `0` = choix de CTranslate2 |

## Découpeur

Un seul ffmpeg par flux : segments HLS de 6 s en 360p et 480p (image clé toutes les 2 s, débit plafonné), blocs audio WAV 16 kHz mono de 30 s, et un descripteur JSON par élément terminé dans `a-envoyer/` ou `a-transcrire/`. Si ffmpeg s'arrête (coupure de la caméra, plantage), il est relancé avec une attente croissante ; la vidéo reste la même et la numérotation continue (nouvelle « reprise »). Après un redémarrage du conteneur, le découpeur reprend la vidéo en cours grâce à `flux/<flux>.json` et `etat.json`.

**Original** (D1, D4 ; décision du 2026-12-16) : le même ffmpeg recopie aussi la source sans la réencoder (`-c copy`), en morceaux d'environ 6 s coupés sur ses images clés : `videos/<video>/original/orig_NNNNNN.ts`, numérotés comme les segments sans jamais revenir en arrière (compteur `prochain_original` de `etat.json`, passé à ffmpeg à chaque relance), avec leurs bornes dans `original/morceaux-rN.csv` (secondes depuis le début de la reprise N, même horloge que les segments). Les bornes des morceaux suivent les images clés de la caméra, pas celles des segments (en direct, décalage constaté d'environ 1 s, selon le moment où l'Edge se branche) : pour rattraper un segment, on prend les morceaux qui couvrent son intervalle. Une recopie ne décode rien, donc ne coûte presque pas de CPU ; le disque suit le débit de la caméra. Pas d'original pour la mire. Chaque morceau terminé reçoit un descripteur (type `original`) dans `originaux/` ; il n'est jamais envoyé : le buffer s'en sert pour protéger l'original puis le supprimer (S2-3). Le découpeur ne republie pas un morceau dont le fichier a déjà disparu (traité par le buffer), et ses compteurs avancent d'après les listes de ffmpeg, même quand `etat.json` a pris du retard après un arrêt brutal.

Si la sortie de l'original tombe en panne (disque plein, dossier disparu), le comportement dépend de la version de ffmpeg : la 6.1 continue le 360p, le 480p et l'audio et ne signale l'erreur qu'à son arrêt (l'original manque jusqu'à la reprise suivante) ; le découpeur le repère et journalise « original en retard ou en panne » quand le 480p a 3 segments d'avance (`RETARD_ORIGINAL_MAX`), une fois par reprise ; la 8.x s'arrête entièrement, et le découpeur la relance (nouvelle reprise, dossier `original/` recréé). Version de l'image (Debian bookworm, 5.1) non vérifiée. Risque : avec un disque d'originaux plein, une version qui s'arrête relancerait ffmpeg en boucle et le direct serait perdu ; la parade relève du buffer (S2-3).

Essai rapide hors conteneur (ffmpeg installé) :

```
python -c "from pathlib import Path; from edge.decoupeur import *; \
Decoupeur(ConfigDecoupeur('edge-a', 'cam1', 'Essai', 'mire:40', Path('/tmp/buffer'), temps_reel=False)).executer_reprise()"
ls /tmp/buffer/a-envoyer /tmp/buffer/a-transcrire
```

Tests : `pytest tests/test_decoupeur.py` (ignorés si ffmpeg est absent).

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

Pas encore fait : passer `normalise.mp4` au découpeur (vidéo en mode `import`) et afficher la progression (D1 ter).

Tests : `pytest tests/test_ingestion.py`. Les fichiers de test sont fabriqués par ffmpeg avec les caractéristiques de la matrice : webcam H.264, téléphone vertical HEVC 10 bits avec rotation, sans son. S'y ajoutent les cas difficiles : images/s variables, deux pistes son, entrelacé, anamorphosé, WebM, fichiers coupés, son seul, MP3 avec pochette, fichier vide ou aléatoire.

## Transcripteur

Il lit les descripteurs `audio` de `a-transcrire/`, du plus ancien au plus récent. Pour chaque bloc : détection de voix (VAD Silero de faster-whisper), langue choisie entre `fr` et `en`, transcription faster-whisper `small` en int8 sur CPU (faisceau 1, VAD, `condition_on_previous_text=False`). Il écrit `videos/<video>/st/blk_NNNNNN.json` (schéma S, temps ramenés à la vidéo), dépose le descripteur `st` dans `a-envoyer/`, puis range le descripteur `audio` dans `transcrit/`. Un bloc sans voix est quand même envoyé, avec `voix` = `false` et aucun segment ; le modèle n'est chargé qu'au premier bloc qui contient de la voix.

Le journal « bloc transcrit » dit pourquoi un bloc a, ou n'a pas, de texte (champs hors schéma S) : `parole_s` (parole trouvée par la VAD), `langue_detectee` et `proba_detectee`, `segments_bruts` (segments rendus par Whisper avant le retrait des textes vides), `rejets_compression` et `rejets_logprob` (passes de décodage refusées, chacune relancée à une température plus haute avec 5 hypothèses : le chemin coûteux), `fenetres_ecartees` (fenêtres jetées par le filtre « pas de parole » de faster-whisper : `no_speech_prob` > 0,6 et probabilité moyenne < -1), et, s'il y a des segments, `temperature_max`, `no_speech_max` et `logprob_min`. Ces compteurs viennent des messages de débogage de faster-whisper 1.2, qui ne sortent pas dans les journaux du service.

Pas encore fait : le budget de 15 s par bloc de D7 (abandon du brouillon quand le WAN est disponible, garde-fou de retard cumulé).

Après un arrêt, un bloc dont le descripteur `st` existe déjà (dans `a-envoyer/` ou `envoye/`) n'est pas retranscrit : le Cloud ne reçoit jamais deux versions différentes du même bloc.

Tests : `pytest tests/test_transcripteur.py`. Ils utilisent un faux moteur, sauf pour la détection de voix sur un bloc silencieux ; le modèle `small` n'y est pas téléchargé.

## Envoyeur

Parcourt `a-envoyer/` et envoie chaque élément au Cloud par un `PUT` adressé par sa clé (`docs/INTERFACES.md`, section 7) : la vidéo (`video.json`), puis les sous-titres (les plus récents d'abord), puis les segments 360p, puis 480p. Les éléments d'une vidéo attendent que la vidéo soit confirmée, sinon le Cloud répondrait 404.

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

`buffer.py` : les fichiers font foi pour le contenu (descripteurs et données, écrits par les producteurs en `.tmp` puis renommés), la base `buffer.sqlite3` (à la racine du volume) pour l'état. L'envoyeur est le seul à écrire dans la base : il y inscrit chaque nouveau descripteur, puis suit l'élément (`en_attente`, `confirme`, `refuse`, `perdu`, essais, prochain essai). Journal WAL et `synchronous=FULL`.

Au démarrage, avant les autres blocs, la vérification remet fichiers et base en accord : descripteur `.tmp` complet publié (incomplet : compté perdu), élément confirmé encore dans `a-envoyer/` déplacé sans nouvel envoi, fichier absent ou empreinte fausse comptés perdus, descripteurs non inscrits inscrits.

Pertes (produits − reçus une seule fois), par raison, dans la table `compteurs` : `fichier_absent`, `empreinte`, `refuse` (409, 422), `descripteur_absent`, `descripteur_illisible`, `descripteur_incomplet`. Rien n'est jeté : le descripteur d'un élément perdu reste dans `a-envoyer/`.

Lire l'état d'un Edge :

```
sqlite3 /data/buffer/buffer.sqlite3 "SELECT etat, count(*), sum(octets) FROM elements GROUP BY etat; SELECT * FROM compteurs"
```

Tests : `pytest tests/test_buffer.py` (dont arrêts brutaux par `kill -9` à chaque étape).

Tests : `pytest tests/test_envoyeur.py` (faux Cloud : 201, 200 au rejeu, 503 une fois sur trois).

Image : `edge/Dockerfile` (ffmpeg de Debian inclus ; le modèle de Whisper est téléchargé au premier usage dans `/modeles`).
