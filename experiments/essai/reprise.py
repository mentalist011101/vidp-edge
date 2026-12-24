"""Campagne en sessions de 4 à 5 h et reprise d'une session à l'autre (protocole, point 13).

L'état de la campagne, ce sont les dossiers d'essais (règle 2) : un essai est fait quand son
dossier porte `TERMINE` et pas `INVALIDE`. Il n'y a pas de fichier d'état à part.

- Au démarrage, un dossier sans `TERMINE` ni `INVALIDE` vient d'un essai coupé : il est marqué
  `INVALIDE` (« interrompu »).
- La session reprend au premier bloc non fini, dans l'ordre du plan (règle 1). Dans ce bloc :
  d'abord les essais jamais tentés, dans l'ordre, puis les invalides (règle 3 : relancés juste
  après leur bloc, ou au début de la session suivante si le bloc s'est fini avec la session).
- Aucun essai n'est lancé s'il peut dépasser la fin de la session : durée maximale de l'essai,
  plus sa remise à zéro, plus 10 min d'export (règle 4, complétée le 2026-12-24 par #240). Un
  essai n'est jamais coupé volontairement.
- Démarrage refusé si le code diffère de celui de la campagne pour autre chose que l'analyse ou
  la documentation, ou si l'épinglage des VM diffère (règle 5, point 9).
- `session.json` dans chaque dossier (règle 6), sans nom de compte réel.
- Chaque dossier terminé ou invalide est poussé sur la branche de la campagne (règle 7).
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from experiments.essai import plan as p

TERMINE, INVALIDE = "TERMINE", "INVALIDE"
INTERROMPU = "interrompu (ni TERMINE ni INVALIDE au démarrage de la session, point 13)"
EXPORT_S = 600.0  # règle 4 : 10 min d'export après la vidange
# Règle 4 (#240) : remise à zéro comptée dans la marge ; 10 min par défaut, à remplacer par la
# plus longue remise à zéro relevée à la répétition T6 (#222), option --remise-a-zero-min.
REMISE_A_ZERO_S = 600.0
PSEUDONYME = re.compile(r"membre-[0-9]+")
# Règle 5 : changer seulement l'analyse ou la documentation ne recommence pas la campagne.
CHEMINS_LIBRES = ("docs/", "experiments/analyseur/", "experiments/runs/", "spikes/", "tests/")
ESSAIS_DE_SUITE_INVALIDES = 2  # même essai invalide deux fois dans la session : arrêt


Executeur = Callable[[list[str]], subprocess.CompletedProcess]


def _executer(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, check=False)  # noqa: S603


# --- État de la campagne : les dossiers ---------------------------------------------------


def cle(essai: p.Essai) -> tuple[str, int, str]:
    return essai.priorite, essai.bloc, essai.configuration


def _plan(dossier: Path) -> dict | None:
    try:
        return json.loads((dossier / "plan.json").read_text())
    except (OSError, ValueError):
        return None


def dossiers(runs: Path) -> list[tuple[Path, dict]]:
    """Dossiers d'essais de la campagne, triés par nom (donc par heure de début). Les
    répétitions à deux Edge n'en font pas partie (point 1)."""
    if not runs.exists():
        return []
    sortie = []
    for d in sorted(x for x in runs.iterdir() if x.is_dir()):
        pl = _plan(d)
        if pl is not None and not pl.get("repetition_deux_edges"):
            sortie.append((d, pl))
    return sortie


def marquer_interrompus(runs: Path) -> list[Path]:
    """Règle 2 : un dossier sans `TERMINE` ni `INVALIDE` est marqué `INVALIDE`."""
    marques = []
    for d, _ in dossiers(runs):
        if not (d / TERMINE).exists() and not (d / INVALIDE).exists():
            (d / INVALIDE).write_text(INTERROMPU + "\n")
            marques.append(d)
    return marques


def etat(essais: list[p.Essai], runs: Path) -> dict[tuple[str, int, str], str]:
    """Essai du plan → « fait », « invalide » (tenté, aucun dossier valide) ou « a_faire »."""
    vus: dict[tuple[str, int, str], str] = {}
    for d, pl in dossiers(runs):
        k = (str(pl.get("priorite", "1")), int(pl["bloc"]), f"{pl['mode']}-{pl['perturbation']}")
        fait = (d / TERMINE).exists() and not (d / INVALIDE).exists()
        if fait or vus.get(k) != "fait":
            vus[k] = "fait" if fait else "invalide"
    return {cle(e): vus.get(cle(e), "a_faire") for e in essais}


def prochains(essais: list[p.Essai], runs: Path) -> list[p.Essai]:
    """Essais restants dans l'ordre de passage : bloc par bloc, les jamais tentés du bloc
    dans l'ordre, puis ses invalides (règles 1 et 3)."""
    e = etat(essais, runs)
    sortie = []
    blocs = list(dict.fromkeys((x.priorite, x.bloc) for x in essais))
    for b in blocs:
        du_bloc = [x for x in essais if (x.priorite, x.bloc) == b]
        sortie += [x for x in du_bloc if e[cle(x)] == "a_faire"]
        sortie += [x for x in du_bloc if e[cle(x)] == "invalide"]
    return sortie


# --- Règle 4 : fin de session ------------------------------------------------------------


def duree_max_s(essai: p.Essai, echelle: float = 1.0,
                remise_a_zero_s: float = REMISE_A_ZERO_S) -> float:
    """Pire cas d'un essai (point 4), plus sa remise à zéro, plus l'export (règle 4) :
    75 + 10 + 10 = 95 min par défaut. La remise à zéro dure le temps réel du déploiement, même
    avec des durées raccourcies : elle n'est pas multipliée par `echelle`."""
    return (sum(essai.phases_s.values()) + p.duree_perturbation(essai, echelle)
            + remise_a_zero_s + EXPORT_S * echelle)


def lire_fin(texte: str) -> float:
    """Heure de fin de session en UTC, ISO 8601 avec « Z » (« 2026-12-24T05:00Z »)."""
    if not texte.endswith("Z"):
        raise ValueError(f"heure de fin en UTC attendue, avec « Z » : {texte!r}")
    return datetime.fromisoformat(texte[:-1] + "+00:00").timestamp()


# --- Règle 5 : même code et même épinglage que la campagne --------------------------------


def commit_de_campagne(runs: Path) -> str | None:
    """Commit du premier essai de la campagne (`version.json`), ou None si elle commence."""
    for d, _ in dossiers(runs):
        try:
            return json.loads((d / "version.json").read_text())["commit"]
        except (OSError, ValueError, KeyError):
            continue
    return None


def ecarts_de_code(campagne: str, racine: Path, executer: Executeur = _executer) -> list[str]:
    """Fichiers changés depuis le commit de la campagne (commités ou non), hors analyse et
    documentation : chacun recommencerait la campagne (règle 5)."""
    def git(*args: str) -> list[str]:
        r = executer(["git", "-C", str(racine), *args])
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} : {r.stderr.strip()[-300:]}")
        return [ligne for ligne in r.stdout.splitlines() if ligne.strip()]

    changes = set(git("diff", "--name-only", campagne))  # commits et arbre de travail
    changes |= set(git("ls-files", "--others", "--exclude-standard"))
    return sorted(f for f in changes
                  if not f.startswith(CHEMINS_LIBRES) and not f.endswith(".md"))


def epinglage_de_campagne(runs: Path) -> tuple[bool, str | None]:
    """(trouvé, épinglage) du premier `session.json` de la campagne."""
    for d, _ in dossiers(runs):
        try:
            return True, json.loads((d / "session.json").read_text()).get("epinglage")
        except (OSError, ValueError):
            continue
    return False, None


def refus_de_demarrer(runs: Path, racine: Path, epinglage: str | None,
                      executer: Executeur = _executer) -> list[str]:
    """Raisons de ne pas mesurer dans cette session (règle 5) ; vide si tout concorde."""
    raisons = []
    campagne = commit_de_campagne(runs)
    # Première session : le commit de la campagne sera HEAD ; il ne doit rien rester à côté.
    ecarts = ecarts_de_code(campagne or "HEAD", racine, executer)
    if ecarts:
        quoi = (f"code différent de celui de la campagne ({campagne[:12]})" if campagne
                else "modifications non commitées")
        raisons.append(f"{quoi} hors analyse et documentation : {', '.join(ecarts[:10])}")
    trouve, attendu = epinglage_de_campagne(runs)
    if trouve and epinglage != attendu:
        raisons.append(f"épinglage des VM {epinglage!r} au lieu de {attendu!r} (point 9)")
    return raisons


# --- Règle 6 : session.json ---------------------------------------------------------------


@dataclass
class Session:
    """Une session : écrite dans `session.json` de chacun de ses essais."""

    membre: str
    debut: float
    fin: float | None = None
    epinglage: str | None = None
    hote: dict = field(default_factory=dict)
    rang: int = 0
    remise_a_zero_s: float = REMISE_A_ZERO_S  # compté dans la marge de fin (règle 4)

    def __post_init__(self) -> None:
        if not PSEUDONYME.fullmatch(self.membre):
            raise ValueError("pseudonyme attendu, de la forme « membre-1 » : aucun nom de "
                             "compte réel dans le dépôt (point 10)")
        if self.remise_a_zero_s <= 0:
            raise ValueError("durée de la remise à zéro attendue positive (règle 4)")

    @property
    def identifiant(self) -> str:
        return "s" + datetime.fromtimestamp(self.debut, UTC).strftime("%Y%m%dT%H%MZ")

    def json(self) -> dict:
        def iso(t: float | None) -> str | None:
            return None if t is None else datetime.fromtimestamp(t, UTC).isoformat()
        return {"identifiant": self.identifiant, "membre": self.membre,
                "debut": iso(self.debut), "fin_prevue": iso(self.fin),
                "hote": self.hote, "epinglage": self.epinglage, "rang": self.rang,
                "remise_a_zero_s": self.remise_a_zero_s}


def hote(executer: Executeur = _executer) -> dict:
    """Machine qui porte les VM (le Codespace) : processeur et topologie, sans son nom (le nom
    d'un Codespace contient celui du compte)."""
    def lire(*argv: str) -> str:
        r = executer(list(argv))
        return r.stdout.strip() if r.returncode == 0 else ""
    memoire = re.search(r"MemTotal:\s+(\d+)", lire("cat", "/proc/meminfo"))
    return {"lscpu": lire("lscpu"), "coeurs": lire("nproc"),
            "memoire_ko": int(memoire.group(1)) if memoire else None}


# --- Règle 7 : données sorties après chaque essai -----------------------------------------


def en_retard(racine: Path, branche: str, executer: Executeur = _executer) -> int:
    """Commits de la branche de la campagne absents d'ici (essais d'une autre session) ; 0 si
    la branche n'existe pas encore."""
    r = executer(["git", "-C", str(racine), "fetch", "-q", "origin", branche])
    if r.returncode != 0:
        return 0
    r = executer(["git", "-C", str(racine), "rev-list", "--count", "HEAD..FETCH_HEAD"])
    return int(r.stdout.strip() or 0) if r.returncode == 0 else 0


def pousser(dossier: Path, racine: Path, branche: str, executer: Executeur = _executer,
            essais: int = 4, attente_s: float = 2.0,
            dormir: Callable[[float], None] = time.sleep) -> str | None:
    """Commit du dossier, puis push sur la branche de la campagne (réessais avec attente
    croissante). Renvoie None, ou l'erreur : l'essai reste sur le disque du Codespace."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return executer(["git", "-C", str(racine), *args])

    relatif = dossier.resolve().relative_to(racine.resolve())
    r = git("add", "--", str(relatif))
    if r.returncode == 0:
        r = git("commit", "-q", "-m", f"exp: essai {dossier.name}", "--", str(relatif))
    if r.returncode != 0:
        return f"commit de {dossier.name} : {r.stderr.strip()[-300:]}"
    for i in range(essais):
        r = git("push", "-q", "origin", f"HEAD:{branche}")
        if r.returncode == 0:
            return None
        dormir(attente_s * 2**i)
    return f"push de {dossier.name} : {r.stderr.strip()[-300:]}"


# --- La session ---------------------------------------------------------------------------


def session(essais: list[p.Essai], runs: Path, lancer_un: Callable[[p.Essai, Session], Path],
            s: Session, maintenant: Callable[[], float] = time.time, echelle: float = 1.0,
            apres: Callable[[Path], None] | None = None,
            journal: Callable[[str], None] = print) -> list[Path]:
    """Lance les essais restants tant qu'ils tiennent avant la fin de la session."""
    for d in marquer_interrompus(runs):
        journal(f"{d.name} : marqué INVALIDE (interrompu)")
        if apres:
            apres(d)
    faits: list[Path] = []
    invalides_de_suite: dict[tuple[str, int, str], int] = {}
    while True:
        restants = prochains(essais, runs)
        if not restants:
            journal("campagne terminée : tous les essais du plan ont un dossier valide")
            return faits
        e = restants[0]
        if (s.fin is not None
                and maintenant() + duree_max_s(e, echelle, s.remise_a_zero_s) > s.fin):
            journal(f"fin de session : {e.configuration} (bloc {e.bloc}) ne tient plus avant "
                    "la fin prévue ; il ouvrira la prochaine session")
            return faits
        s.rang += 1
        dossier = lancer_un(e, s)
        faits.append(dossier)
        if apres:
            apres(dossier)
        if (dossier / INVALIDE).exists():
            invalides_de_suite[cle(e)] = invalides_de_suite.get(cle(e), 0) + 1
            if invalides_de_suite[cle(e)] >= ESSAIS_DE_SUITE_INVALIDES:
                journal(f"arrêt : {e.configuration} (bloc {e.bloc}) invalide "
                        f"{ESSAIS_DE_SUITE_INVALIDES} fois dans la session ; c'est l'expérience "
                        "qui échoue, à examiner avant de reprendre (aucun essai n'est sauté)")
                return faits
