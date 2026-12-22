# Front de VidP-Edge (B6)

Application React qui lit l'API de lecture du Cloud (F5) et ses listes HLS (F6), décrites dans [`docs/INTERFACES.md`](../docs/INTERFACES.md), sections 8 et 9.

- `/` : liste des vidéos.
  - Carte « le pipeline, maintenant » : un lien animé par site Edge vers le Cloud, coloré selon le retard.
  - Statistiques : vidéos, directs, retard maximal, durée archivée.
  - Filtre par site ; sections « En direct » (courbe du retard de chaque flux) et « Vidéos traitées ».
- `/videos/{node}/{video}` : lecture d'une vidéo.
  - Lecteur HLS (hls.js) ; transcription à côté, avec recherche, version (brouillon de l'Edge ou finale du Cloud) et export SRT ou WebVTT.
  - Frise des segments reçus : 480p publié, 360p à sa place (bascule), 480p attendu, coupures de la caméra ; un clic place la lecture.
  - Courbe du retard du Cloud ; parcours en cinq étapes, de la caméra à la page.
- Tout vient de l'API F5 et des listes HLS F6 déjà publiées pour le lecteur (`maitre.m3u8`, puis `360p/index.m3u8` et `480p/index.m3u8` pour la frise). Les courbes du retard sont tracées dans le navigateur à partir des réponses reçues depuis l'ouverture de la page : l'API ne donne que la valeur courante.
- Liste et détail sont rechargés toutes les 5 s (F5) : le retard et la transcription évoluent en direct. Pendant une coupure, la page garde la dernière réponse et le dit.
- Une vidéo en cours se lit depuis le début ; « Aller au direct » rejoint le bord du direct.

Style : celui du portfolio de Luciano (fond « papier », encre, accents rouille et braise ; titres Archivo, texte Inter, étiquettes JetBrains Mono, accroches Newsreader), défini dans `src/index.css`.

## Outils

| Outil | Rôle |
|---|---|
| [Vite](https://vite.dev) | Serveur de développement et compilation |
| React, React Router | Pages et navigation |
| TypeScript | Types de l'API vérifiés à la compilation |
| Tailwind CSS | Styles |
| hls.js (version allégée) | Lecture HLS ; chargé seulement avec la page de lecture |
| Fontsource | Polices incluses dans l'application |
| Vitest, Testing Library | Tests |

**Sans Internet à la démo (D12)** : tout est compilé dans `dist/` (polices et hls.js compris), aucune ressource n'est chargée depuis un CDN.

## Développer

Node.js 22. Depuis `front/` :

```bash
npm ci
```

Le Cloud du Compose de dev, et des vidéos de démonstration (trois vidéos, de vrais segments HLS et des sous-titres, envoyés par l'API de réception F4) :

```bash
docker compose -f docker-compose.dev.yml up -d --build postgres cloud
```

```bash
uv run python front/outils/donnees_demo.py --continu 60
```

Avec `--continu 60`, le premier direct reçoit un segment de plus toutes les 6 s pendant 6 min. Le deuxième direct montre une bascule (480p manquants remplacés par le 360p) ; le premier, une coupure de la caméra.

Puis le serveur de développement, sur <http://localhost:5173> :

```bash
npm run dev
```

Le serveur de Vite relaie `/api` et `/media` vers le Cloud (`http://localhost:8001` par défaut, autre adresse avec `VIDP_CLOUD_URL`), comme Nginx en déploiement : une seule origine, pas de CORS.

## Vérifier et compiler

```bash
npm run lint
```

```bash
npm test
```

```bash
npm run build      # dist/ : fichiers statiques servis par Nginx sous /
```

En déploiement, Nginx sert `dist/` sous `/`, l'API sous `/api/v1` et les vidéos sous `/media`, et renvoie `index.html` pour tout autre chemin (application d'une seule page).

## Fichiers

| Fichier | Rôle |
|---|---|
| `src/api.ts` | Types et client de l'API F5 |
| `src/interrogation.ts` | Rechargement toutes les 5 s, en pause quand l'onglet est caché |
| `src/format.ts` | Mise en forme (durée, retard, dates), réplique en cours, tri |
| `src/frise.ts` | Lecture des listes HLS (F6) et frise des segments |
| `src/series.ts` | Courbes : valeurs mesurées à chaque réponse de l'API |
| `src/recherche.tsx` | Recherche dans la transcription (sans accents ni capitales) |
| `src/sites.ts` | Regroupement des vidéos par site Edge |
| `src/routes.tsx` | Routes ; page de lecture chargée à part |
| `src/pages/` | Liste, lecture, page introuvable |
| `src/composants/` | Mise en page, lecteur, transcription, pastilles, états |
| `outils/donnees_demo.py` | Vidéos de démonstration pour un Cloud de développement |
