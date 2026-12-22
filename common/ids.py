"""Identifiant d'un événement : nœud, vidéo, segment, variante (D3, D8)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

_FORBIDDEN = "/"


@dataclass(frozen=True)
class EventId:
    """Identifie un envoi de façon unique ; sert aussi de clé dans les journaux.

    `variante` : `360p` ou `480p` (segment vidéo), `st` (sous-titres, `segment` = numéro du bloc
    audio), `audio` (bloc audio WAV, interne à l'Edge, jamais envoyé), `opus` (même bloc compressé,
    envoyé au Cloud), `original` (morceau de l'original). `segment` et `variante` sont
    absents pour un événement qui concerne toute la vidéo. Nom tranché le 2026-12-15 (contrat,
    section 10) : le même mot que dans les chemins de F4 et les descripteurs.
    """

    node: str
    video: str
    segment: int | None = None
    variante: str | None = None

    def __post_init__(self) -> None:
        for name in ("node", "video", "variante"):
            value = getattr(self, name)
            if value is not None and (not value or _FORBIDDEN in value):
                raise ValueError(f"{name} invalide : {value!r}")
        if self.segment is not None and self.segment < 0:
            raise ValueError(f"segment invalide : {self.segment}")

    def key(self) -> str:
        """Forme texte stable : edge-a/video-42/17/480p (champs absents : « - »)."""
        parts = [self.node, self.video, self.segment, self.variante]
        return "/".join("-" if p is None else str(p) for p in parts)

    def log_fields(self) -> dict[str, object]:
        """Champs à joindre à un journal : logger.info(..., extra=event.log_fields())."""
        return {"event": self.key(), **{k: v for k, v in asdict(self).items() if v is not None}}
