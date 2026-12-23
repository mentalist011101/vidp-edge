"""Schémas échangés entre les blocs de la tranche minimale (docs/INTERFACES.md).

Importés par l'Edge et le Cloud : un champ changé ici change des deux côtés à la fois.
Chaque schéma a un exemple valide dans common/exemples/.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common.ids import EventId

# Identifiants utilisables dans un chemin d'URL et un nom de fichier.
IDENT = r"^[a-z0-9][a-z0-9-]*$"
HORODATAGE = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$"

# 4e champ de EventId (contrat, sections 3 et 10) : 360p et 480p pour les segments vidéo, st pour
# les sous-titres d'un bloc ; audio pour les blocs audio WAV (internes à l'Edge, jamais envoyés) ;
# opus pour le même bloc compressé en Opus, envoyé au Cloud pour la retranscription (2026-12-22) ;
# original pour les morceaux de l'original (2026-12-16), envoyés seulement en traitement « cloud ».
Variante = Literal["360p", "480p", "audio", "opus", "original", "st", "fin"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VideoMeta(_Strict):
    """Schéma V : video.json, écrit une fois au début de la vidéo."""

    schema_: Literal[1] = Field(1, alias="schema")
    node: str = Field(pattern=IDENT)
    video: str = Field(pattern=IDENT)
    titre: str
    mode: Literal["direct", "import"]
    debut: str = Field(pattern=HORODATAGE)
    segment_s: int = 6
    bloc_audio_s: int = 30
    variantes: list[Literal["360p", "480p"]] = ["360p", "480p"]
    audio: bool
    # Qui analyse la vidéo (2026-12-22, contrat section 7) : « edge » (Edge-first, défaut, qui garde
    # lisibles les video.json écrits avant ce champ) ou « cloud » (baseline Cloud-only : l'Edge
    # n'envoie que les morceaux de l'original, le Cloud transcode et transcrit).
    traitement: Literal["edge", "cloud"] = "edge"


class Reprise(_Strict):
    """Un démarrage de ffmpeg dans une vidéo."""

    reprise: int = Field(ge=0)
    lancee: str = Field(pattern=HORODATAGE)
    premier_segment: int = Field(ge=0)
    premier_bloc: int = Field(ge=0)
    premier_original: int = Field(0, ge=0)  # 0 pour un etat.json écrit avant le 2026-12-16
    # Position (s) du début de la reprise dans la vidéo : le temps écoulé depuis `debut`, mais
    # jamais moins que `fin_s` au moment du lancement, pour que les positions ne reculent pas.
    decalage_s: float = Field(ge=0)


class EtatDecoupeur(_Strict):
    """Schéma E : etat.json, interne au découpeur."""

    schema_: Literal[1] = Field(1, alias="schema")
    prochain_segment: int = Field(0, ge=0)
    prochain_bloc: int = Field(0, ge=0)
    prochain_original: int = Field(0, ge=0)  # morceaux de l'original (2026-12-16)
    fin_s: float = Field(0.0, ge=0)  # position de la fin du dernier segment publié
    reprises: list[Reprise] = []


class Descripteur(_Strict):
    """Schéma D : un élément prêt, déposé dans a-transcrire/, a-envoyer/ ou originaux/."""

    schema_: Literal[1] = Field(1, alias="schema")
    # « fin » (contrat section 5, 2026-12-23) : vidéo terminée, variante « fin », sans numéro,
    # clé edge-a/<video>/-/fin, fichier videos/<video>/fin.json = corps du PUT …/fin.
    type: Literal["video", "segment", "audio", "original", "st", "fin"]
    cle: str
    node: str = Field(pattern=IDENT)
    video: str = Field(pattern=IDENT)
    numero: int | None = Field(default=None, ge=0)
    variante: Variante | None = None
    reprise: int | None = Field(default=None, ge=0)
    fichier: str
    octets: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    debut_s: float | None = Field(default=None, ge=0)
    duree_s: float | None = Field(default=None, ge=0)
    produit: str = Field(pattern=HORODATAGE)

    @model_validator(mode="after")
    def _fin_coherente(self) -> Descripteur:
        """`type` = `fin` ⇔ `variante` = `fin` ; une fin n'a pas de numéro (contrat, section 5)."""
        if (self.type == "fin") != (self.variante == "fin") or (
                self.type == "fin" and self.numero is not None):
            raise ValueError("fin : type et variante « fin », sans numéro")
        return self

    @model_validator(mode="after")
    def _cle_coherente(self) -> Descripteur:
        if self.cle != self.event_id().key():
            raise ValueError(f"cle {self.cle!r} différente de {self.event_id().key()!r}")
        return self

    def event_id(self) -> EventId:
        return EventId(self.node, self.video, segment=self.numero, variante=self.variante)

    def nom_fichier(self) -> str:
        """Nom du descripteur : la clé, « / » remplacé par « __ »."""
        return self.cle.replace("/", "__") + ".json"


class SegmentTexte(_Strict):
    debut_s: float = Field(ge=0)
    fin_s: float = Field(ge=0)
    texte: str
    logprob: float


class SousTitres(_Strict):
    """Schéma S : sous-titres d'un bloc audio (fichier st/ et corps d'API)."""

    schema_: Literal[1] = Field(1, alias="schema")
    node: str = Field(pattern=IDENT)
    video: str = Field(pattern=IDENT)
    bloc: int = Field(ge=0)
    reprise: int = Field(ge=0)
    debut_s: float = Field(ge=0)
    duree_s: float = Field(ge=0)
    version: Literal["brouillon", "finale"]
    modele: str
    voix: bool
    langue: Literal["fr", "en"] | None
    proba_langue: float | None = Field(default=None, ge=0, le=1)
    incertain: bool = False
    segments: list[SegmentTexte]
    produit: str = Field(pattern=HORODATAGE)
    calcul_s: float = Field(ge=0)
