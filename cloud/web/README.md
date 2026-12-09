# Page web v0 (S1-6)

Gabarits HTML statiques de l'interface VidP-Edge, branchés sur des données d'exemple.
Ils serviront de base quand l'API sera disponible.

## Contenu

```
cloud/web/
├── index.html          liste des vidéos (cartes avec titre, site, durée, langue, état)
├── lecture.html        page de lecture : lecteur hls.js + transcription à côté
├── donnees/
│   └── videos.json     données d'exemple (simulent la réponse de l'API)
└── README.md
```

Le dossier `exemple/` (flux HLS de test) n'est **pas versionné** : une vidéo ne se commite pas.
Voir « Fabriquer le flux HLS d'exemple » plus bas.

## Lancer les pages

Les pages chargent `donnees/videos.json` avec `fetch`, ce qui ne marche pas en ouvrant
le fichier par double-clic. Il faut un petit serveur local.

Depuis la racine du dépôt :

```bash
cd cloud/web
python -m http.server 8080
```

Puis ouvrir <http://localhost:8080/>.

## Fabriquer le flux HLS d'exemple

Sans `exemple/`, la page de lecture affiche « Impossible de lire la vidéo »,
et la transcription reste visible. Pour tester la lecture, depuis `cloud/web/` :

```bash
mkdir -p exemple/360p
ffmpeg -i chemin/vers/video.mp4 \
  -vf scale=-2:360 -c:v libx264 -preset veryfast -c:a aac \
  -f hls -hls_time 6 -hls_playlist_type vod \
  -hls_segment_filename exemple/360p/seg_%03d.ts \
  exemple/360p/index.m3u8
```

Le chemin `exemple/360p/index.m3u8` est celui que contient `donnees/videos.json`.

## Format des données

Chaque vidéo de `donnees/videos.json` a la forme suivante :

```json
{
  "id": "v1",
  "titre": "Présentation du projet",
  "etat": "traitee",
  "site": "Edge A",
  "duree": "03:12",
  "langue": "fr",
  "hls": "exemple/360p/index.m3u8",
  "transcription": [ { "t": 0, "texte": "..." } ]
}
```

- `etat` : `traitee` ou `en_cours`.
- `t` : début de la ligne de transcription, en secondes.

## Limites de cette v0

- Les données viennent d'un fichier statique, pas de l'API. Le branchement viendra avec l'API.
- Tailwind et hls.js sont chargés depuis un CDN, **de façon provisoire**.
  La décision D11 prévoit Tailwind en exécutable autonome.
- Hors périmètre, prévus dans d'autres issues : export des sous-titres (S2-5)
  et bascule de qualité 360p/480p (S3-3).
