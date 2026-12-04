"""Points de santé communs : /healthz (vivant) et /readyz (prêt).

- /healthz répond 200 tant que le processus tourne et répond : l'orchestrateur le
  redémarre sinon (« liveness »).
- /readyz répond 200 seulement si le service peut faire son travail (base joignable,
  dossier de buffer accessible…), 503 sinon : on ne lui envoie pas de trafic tant qu'il
  n'est pas prêt (« readiness »).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import APIRouter
from fastapi.responses import JSONResponse


@dataclass(frozen=True)
class Readiness:
    ready: bool
    detail: str


ReadinessCheck = Callable[[], Readiness]


def health_router(check: ReadinessCheck) -> APIRouter:
    router = APIRouter()

    @router.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz")
    def readyz() -> JSONResponse:
        result = check()
        return JSONResponse(
            status_code=200 if result.ready else 503,
            content={"status": "ready" if result.ready else "not_ready", "detail": result.detail},
        )

    return router
