# edge/

Services du nœud Edge : source (rejeu à vitesse réelle), ingestion, branche image (ffmpeg), branche son (VAD, faster-whisper), politique adaptative, buffer (fichiers + SQLite), module d'envoi.

Décisions : D1, D3, D4, D5, D7 (voir `docs/JOURNAL.md`). Implémentation à partir du sprint 1.

Aujourd'hui : configuration (`settings.py`), application HTTP avec `/healthz` et `/readyz` (`app.py`), lancement par `python -m edge`. Image : `edge/Dockerfile`.
