# tests/

Tests automatisés lancés par `pytest` en local et en CI.

- `tests/cloud/` : tests du Cloud contre PostgreSQL (`CLOUD_TEST_DATABASE_URL`), ignorés sans base.
- `tests/spikes/` : tests des scripts d'expérience (analyse du banc k3s, etc.).
- `tests/e2e/` : **tests de bout en bout** de la tranche minimale. Ils lancent le Compose de développement avec la caméra simulée en lecture unique. Ils sont ignorés sauf si `VIDP_E2E=1` est défini. En CI, ils tournent dans le workflow « Bout en bout » (`.github/workflows/e2e.yml`), en deux parties parallèles (la coupure de 2 min, le reste) : à chaque fusion dans `main`, et sur une PR seulement si un fichier dont ils dépendent change. Il faut Docker, `ffmpeg` et `ffprobe` ; `espeak-ng` est conseillé pour la voix de test. Ces tests ne mesurent rien : aucun temps n'est relevé.
  - **Nominal** (issue #93), avec un Edge puis avec les deux. Il vérifie qu'arrivent au Cloud des segments 360p et 480p, au moins un sous-titre et une liste HLS lisible par `ffprobe`. Il vérifie aussi l'API de lecture F5 : la vidéo figure dans la liste, et son détail donne la liste HLS et la transcription.
  - **Coupure de 2 min** (issue #99, livrable du sprint 2). Le Cloud n'est joignable des Edge que par un réseau Docker « wan » (`tests/e2e/docker-compose.coupure.yml`). Pendant 2 min, `edge-a` en est débranché (`docker network disconnect`, sans `tc`), puis il est rebranché. Le test vérifie quatre choses :
    - pendant la coupure, rien n'arrive de `edge-a`, qui continue de produire, et `edge-b` continue d'envoyer ;
    - à la fin de la vidéo, chaque élément publié par chaque Edge (segments 360p et 480p, sous-titres) est au Cloud ;
    - les numéros se suivent sans trou ;
    - les compteurs de pertes du buffer valent zéro.

```bash
VIDP_E2E=1 uv run pytest tests/e2e -v
```

Variables utiles : `VIDP_E2E_BUILD=0` (images déjà construites), `VIDP_E2E_PROJET` (nom du projet Compose), `VIDP_E2E_DELAI_S` (attente maximale par vérification, 240 s par défaut). Il y a aussi `VIDP_E2E_SOUS_TITRES=0`, qui ne vérifie pas les sous-titres, pour un réseau qui ne joint pas Hugging Face : le modèle du transcripteur est téléchargé à la construction de l'image Edge.
