# cloud/

Services du Cloud : API de réception (FastAPI, mTLS via Nginx), PostgreSQL (métadonnées, idempotence, file de travaux), construction des listes HLS, workers (Cloud-only, déport, retranscription), page web (Tailwind, htmx, hls.js).

Décisions : D3, D5, D9, D11. Implémentation à partir du sprint 1.

Aujourd'hui : configuration (`settings.py`), application HTTP avec `/healthz` et `/readyz` (`app.py`, prêt quand PostgreSQL répond), lancement par `python -m cloud`. Image : `cloud/Dockerfile`.
