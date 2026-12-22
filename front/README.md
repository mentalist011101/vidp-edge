# Front de VidP-Edge (B6)

Application React qui lit l'API de lecture du Cloud (F5) et ses listes HLS (F6), décrites dans [`docs/INTERFACES.md`](../docs/INTERFACES.md), sections 8 et 9.

- `/` : liste des vidéos (directs d'abord), avec état, début, durée, retard du Cloud et langue.
- `/videos/{node}/{video}` : lecteur HLS (hls.js), transcription à côté, export SRT et WebVTT.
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
uv run python front/outils/donnees_demo.py
```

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
| `src/routes.tsx` | Routes ; page de lecture chargée à part |
| `src/pages/` | Liste, lecture, page introuvable |
| `src/composants/` | Mise en page, lecteur, transcription, pastilles, états |
| `outils/donnees_demo.py` | Vidéos de démonstration pour un Cloud de développement |
