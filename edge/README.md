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
| `EDGE_CLOUD_URL` | `http://cloud:8000` | adresse du Cloud pour l'envoyeur |
| `EDGE_ENVOYEUR` | `true` | `false` : envoyeur non démarré |
| `EDGE_TRANSCRIPTEUR` | `true` | `false` : transcripteur arrêté |
| `EDGE_WHISPER_MODELE` | `small` | modèle faster-whisper (D7) |
| `EDGE_WHISPER_DOSSIER` | `/modeles` dans l'image | où le modèle est téléchargé et gardé (volume `whisper-modeles` en dev) |
| `EDGE_WHISPER_THREADS` | `0` | fils de calcul de Whisper, `0` = choix de CTranslate2 |

## Découpeur

Un seul ffmpeg par flux : segments HLS de 6 s en 360p et 480p (image clé toutes les 2 s, débit plafonné), blocs audio WAV 16 kHz mono de 30 s, et un descripteur JSON par élément terminé dans `a-envoyer/` ou `a-transcrire/`. Si ffmpeg s'arrête (coupure de la caméra, plantage), il est relancé avec une attente croissante ; la vidéo reste la même et la numérotation continue (nouvelle « reprise »). Après un redémarrage du conteneur, le découpeur reprend la vidéo en cours grâce à `flux/<flux>.json` et `etat.json`.

**Original** (D1, D4 ; décision du 2026-12-16) : le même ffmpeg recopie aussi la source sans la réencoder (`-c copy`), en morceaux d'environ 6 s coupés sur ses images clés : `videos/<video>/original/orig_rN_NNNNNN.ts`, avec leurs bornes dans `original/morceaux-rN.csv` (secondes depuis le début de la reprise N, même horloge que les segments). Les bornes des morceaux suivent les images clés de la caméra, pas celles des segments (en direct, décalage constaté d'environ 1 s, selon le moment où l'Edge se branche) : pour rattraper un segment, on prend les morceaux qui couvrent son intervalle. Une recopie ne décode rien, donc ne coûte presque pas de CPU ; le disque suit le débit de la caméra. Pas d'original pour la mire. Ces fichiers n'ont pas encore de descripteur (contrat à compléter) ; leur protection et leur suppression relèvent du buffer (S2-3).

Si la sortie de l'original tombe en panne (disque plein, dossier disparu), le comportement dépend de la version de ffmpeg : la 6.1 continue le 360p, le 480p et l'audio et ne signale l'erreur qu'à son arrêt (l'original manque jusqu'à la reprise suivante) ; le découpeur le repère et journalise « original en retard ou en panne » quand le 480p a 3 segments d'avance (`RETARD_ORIGINAL_MAX`), une fois par reprise ; la 8.x s'arrête entièrement, et le découpeur la relance (nouvelle reprise, dossier `original/` recréé). Version de l'image (Debian bookworm, 5.1) non vérifiée. Risque : avec un disque d'originaux plein, une version qui s'arrête relancerait ffmpeg en boucle et le direct serait perdu ; la parade relève du buffer (S2-3).

Essai rapide hors conteneur (ffmpeg installé) :

```
python -c "from pathlib import Path; from edge.decoupeur import *; \
Decoupeur(ConfigDecoupeur('edge-a', 'cam1', 'Essai', 'mire:40', Path('/tmp/buffer'), temps_reel=False)).executer_reprise()"
ls /tmp/buffer/a-envoyer /tmp/buffer/a-transcrire
```

Tests : `pytest tests/test_decoupeur.py` (ignorés si ffmpeg est absent).

## Transcripteur

Il lit les descripteurs `audio` de `a-transcrire/`, du plus ancien au plus récent. Pour chaque bloc : détection de voix (VAD Silero de faster-whisper), langue choisie entre `fr` et `en`, transcription faster-whisper `small` en int8 sur CPU (faisceau 1, VAD, `condition_on_previous_text=False`). Il écrit `videos/<video>/st/blk_NNNNNN.json` (schéma S, temps ramenés à la vidéo), dépose le descripteur `st` dans `a-envoyer/`, puis range le descripteur `audio` dans `transcrit/`. Un bloc sans voix est quand même envoyé, avec `voix` = `false` et aucun segment ; le modèle n'est chargé qu'au premier bloc qui contient de la voix.

Après un arrêt, un bloc dont le descripteur `st` existe déjà (dans `a-envoyer/` ou `envoye/`) n'est pas retranscrit : le Cloud ne reçoit jamais deux versions différentes du même bloc.

Tests : `pytest tests/test_transcripteur.py`. Ils utilisent un faux moteur, sauf pour la détection de voix sur un bloc silencieux ; le modèle `small` n'y est pas téléchargé.

## Envoyeur

Parcourt `a-envoyer/` et envoie chaque élément au Cloud par un `PUT` adressé par sa clé (`docs/INTERFACES.md`, section 7) : la vidéo (`video.json`), puis les sous-titres (les plus récents d'abord), puis les segments 360p, puis 480p. Les éléments d'une vidéo attendent que la vidéo soit confirmée, sinon le Cloud répondrait 404.

| Réponse | Effet |
|---|---|
| 200, 201 | confirmé : descripteur déplacé dans `envoye/` |
| 409, 422 | erreur journalisée, pas de nouvel essai ; le descripteur reste dans `a-envoyer/` (rien n'est jeté) |
| autre code, délai dépassé, Cloud injoignable | nouvel essai après 2 s |

Le `PUT` est idempotent : si la confirmation se perd, le rejeu reçoit 200 « déjà reçu ». Tranche minimale : un envoi à la fois, délai fixe ; backoff exponentiel et envois simultanés en S2-2, état des éléments refusés en SQLite en S2-1 (aujourd'hui en mémoire : un redémarrage les retente une fois).

Tests : `pytest tests/test_envoyeur.py` (faux Cloud : 201, 200 au rejeu, 503 une fois sur trois).

Image : `edge/Dockerfile` (ffmpeg de Debian inclus ; le modèle de Whisper est téléchargé au premier usage dans `/modeles`).
