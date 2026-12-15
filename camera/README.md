# Caméra simulée (B1, S1-1)

Rediffuse nos vidéos comme des **caméras IP** : l'Edge s'y connecte en RTSP par TCP, comme à une vraie caméra (décision S1-a ; contrat F1 dans [`docs/INTERFACES.md`](../docs/INTERFACES.md), section 4).

- **MediaMTX** : serveur RTSP. Un chemin par Edge : `cam1` (edge-a) et `cam2` (edge-b).
- **ffmpeg** (dans la même image, `bluenviron/mediamtx:…-ffmpeg`) lit la vidéo **à vitesse réelle** (`-re`), **en boucle** (`-stream_loop -1`), **sans réencodage** (`-c copy`), et la publie sur MediaMTX.

RTSP (*Real Time Streaming Protocol*) est le protocole qu'utilisent les caméras IP pour livrer leur flux. Par TCP, aucun paquet n'est perdu entre la caméra et l'Edge : une perte fausserait les mesures.

| Fichier | Rôle |
|---|---|
| `mediamtx.yml` | Configuration : RTSP par TCP seulement, lecture ouverte, publication réservée au conteneur, un chemin par caméra |
| `diffuser.sh` | Lancé par MediaMTX pour chaque chemin : diffuse `videos/<chemin>.mp4`, ou une mire si la vidéo manque |
| `preparer_source.sh` | Conversion faite **une fois, à l'avance** d'une vidéo quelconque en flux de caméra |
| `videos/` | Vidéos préparées (`cam1.mp4`, `cam2.mp4`), **hors Git** |

## Préparer une vidéo

Le direct exige du H.264 ≤ 720p (S1-a) : une source HEVC 1080p comme C6 ne se décode pas en temps réel sur 2 cœurs (S0-4). On la convertit donc une fois :

```bash
camera/preparer_source.sh /chemin/C6.mp4 camera/videos/cam2.mp4
```

Sortie : H.264 profil high sans images B, petit côté ≤ 720 pixels (jamais agrandi, rotation du téléphone appliquée), ≤ 30 images/s à cadence constante, une image clé toutes les 2 s, son AAC 48 kHz (absent si la source n'en a pas). Le script affiche les empreintes SHA-256 de l'entrée et de la sortie ; avec la même version de ffmpeg, la même entrée donne le même fichier.

**Hypothèses déclarées** (S1-a) : une caméra IP se règle ainsi (H.264 ≤ 720p, pas d'images B pour limiter la latence, image clé régulière). La qualité de conversion (`slow`, CRF 20) n'est pas mesurée : elle doit seulement rester meilleure que le 480p que l'Edge en tirera.

Une vidéo verticale devient du 720×1280 : le découpeur la réduit ensuite en hauteur (360 et 480 pixels de haut), donc en images très étroites. Voir la PR qui introduit ce dossier.

## Lancer

```bash
docker compose -f docker-compose.dev.yml up camera
ffprobe -rtsp_transport tcp rtsp://localhost:8554/cam1          # codec et résolution
ffmpeg -rtsp_transport tcp -i rtsp://localhost:8554/cam1 -t 20 -f null -   # 20 s sans erreur
```

| Variable | Défaut | Effet |
|---|---|---|
| `CAMERA_VIDEOS_DIR` | `./camera/videos` | Dossier des vidéos préparées, monté en lecture seule |
| `CAMERA_BOUCLE` | `1` | `0` : une seule lecture puis fin du flux (essai de bout en bout qui se termine) |

Sans vidéo, chaque chemin diffuse une mire de 60 s (image `testsrc2` 720p et son à 440 Hz) fabriquée au démarrage dans `/tmp` (une dizaine de secondes).

Le conteneur tourne en utilisateur non-root, système de fichiers en lecture seule (D9).

## Simuler une panne de la caméra

```bash
docker compose -f docker-compose.dev.yml stop camera     # caméra arrêtée : connexion fermée
docker compose -f docker-compose.dev.yml start camera
docker compose -f docker-compose.dev.yml pause camera    # caméra muette : connexion ouverte, plus rien
docker compose -f docker-compose.dev.yml unpause camera
```

Dans les deux cas, le découpeur de l'Edge relance ffmpeg et ouvre une **reprise** : même vidéo, numérotation continue (contrat, section 3). Une caméra muette est détectée au bout de 10 s sans données (`SILENCE_SOURCE_S` dans `edge/decoupeur.py`) ; sans ce délai, ffmpeg attendrait sans fin.

## Tests

`tests/test_camera.py` : conversion d'une source HEVC 1080p verticale ; puis, avec Docker, la caméra lancée comme dans le Compose, lue par le découpeur, arrêtée puis figée, avec reprise et numérotation continue. Les tests Docker sont sautés si Docker ou l'image manquent ; ils durent environ une minute et demie (temps réel).
