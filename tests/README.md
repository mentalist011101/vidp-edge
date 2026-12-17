# tests/

Tests automatisés lancés par `pytest` en local et en CI.

- `tests/cloud/` : tests du Cloud contre PostgreSQL (`CLOUD_TEST_DATABASE_URL`), ignorés sans base.
- `tests/spikes/` : tests des scripts d'expérience (analyse du banc k3s, etc.).
- `tests/e2e/` : **test de bout en bout** de la tranche minimale (issue #93). Il lance le Compose de développement avec la caméra simulée en lecture unique, d'abord avec un Edge, puis avec les deux. Il vérifie ensuite qu'arrivent au Cloud des segments 360p et 480p, au moins un sous-titre et une liste HLS lisible par `ffprobe`. Il est ignoré sauf si `VIDP_E2E=1` est défini, et tourne en CI dans un job séparé. Il faut Docker, `ffmpeg` et `ffprobe` ; `espeak-ng` est conseillé pour la voix de test. Ce test ne mesure rien.

```bash
VIDP_E2E=1 uv run pytest tests/e2e -v
```

Tant que le transcripteur de l'Edge (issue #10) n'est pas fusionné, la vérification du sous-titre est marquée « échec attendu » (`xfail`). Elle s'active d'elle-même dès que `edge/transcripteur.py` existe.
