"""Campagne en sessions et reprise (experiments/essai/reprise.py, protocole point 13)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from experiments.essai import plan
from experiments.essai import reprise as r

DEBUT = 1_800_000_000.0


def ecrire(runs: Path, e: plan.Essai, n: int, termine: bool = True,
           invalide: str | None = None, commit: str = "c0", epinglage: str | None = None,
           **plan_en_plus: object) -> Path:
    d = runs / f"2027011{n // 10}T{n % 10:02d}0000Z_{e.configuration}_b{e.bloc}"
    d.mkdir(parents=True)
    (d / "plan.json").write_text(json.dumps(e.plan() | plan_en_plus))
    (d / "version.json").write_text(json.dumps({"commit": commit}))
    (d / "session.json").write_text(json.dumps({"epinglage": epinglage}))
    if invalide:
        (d / "INVALIDE").write_text(invalide)
    if termine:
        (d / "TERMINE").write_text("x")
    return d


def p1() -> list[plan.Essai]:
    return plan.campagne("1") + plan.campagne("1bis")


def test_reprise_au_premier_essai_sans_dossier_valide(tmp_path: Path) -> None:
    essais = p1()
    for i, e in enumerate(essais[:4]):
        ecrire(tmp_path, e, i)
    suite = r.prochains(essais, tmp_path)
    assert suite[0] == essais[4] and len(suite) == len(essais) - 4
    # Ordre du point 5, puis la priorité 1 bis (règle 1).
    assert [r.cle(e) for e in suite] == [r.cle(e) for e in essais[4:]]
    assert suite[-1].priorite == "1bis"


def test_essai_coupe_marque_invalide_puis_relance_apres_son_bloc(tmp_path: Path) -> None:
    essais = p1()
    ecrire(tmp_path, essais[0], 0)
    coupe = ecrire(tmp_path, essais[1], 1, termine=False)
    assert r.marquer_interrompus(tmp_path) == [coupe]
    assert "interrompu" in (coupe / "INVALIDE").read_text()
    suite = r.prochains(essais, tmp_path)
    # Les 7 jamais tentés du bloc 1, puis l'invalide, puis le bloc 2 (règle 3).
    assert [r.cle(e) for e in suite[:8]] == [r.cle(e) for e in essais[2:9]] + [r.cle(essais[1])]
    assert suite[8].bloc == 2
    # Un dossier valide refait plus tard l'emporte sur l'invalide.
    ecrire(tmp_path, essais[1], 2)
    assert r.etat(essais, tmp_path)[r.cle(essais[1])] == "fait"


def test_bloc_fini_avec_la_session_invalides_en_tete_de_la_suivante(tmp_path: Path) -> None:
    essais = p1()
    for i, e in enumerate(essais[:9]):
        ecrire(tmp_path, e, i, invalide="horloge" if i == 3 else None)
    suite = r.prochains(essais, tmp_path)
    assert r.cle(suite[0]) == r.cle(essais[3]) and suite[1].bloc == 2


def test_repetitions_a_deux_edge_ignorees(tmp_path: Path) -> None:
    essais = p1()
    ecrire(tmp_path, essais[0], 0, repetition_deux_edges=True)
    assert r.prochains(essais, tmp_path)[0] == essais[0]


def test_fin_de_session_aucun_essai_ne_la_depasse(tmp_path: Path) -> None:
    essais = p1()
    # Pire cas d'un essai : 75 min, plus 10 min de remise à zéro par défaut, plus 10 min
    # d'export (règle 4, #240) : 95 min.
    assert r.duree_max_s(essais[0]) == 95 * 60
    assert r.duree_max_s(essais[0], remise_a_zero_s=25 * 60) == 110 * 60
    lances = []

    def lancer(e: plan.Essai, s: r.Session) -> Path:
        lances.append(e)
        return ecrire(tmp_path, e, len(lances), commit="c1")

    horloge = iter(DEBUT + 95 * 60 * k for k in range(100))
    s = r.Session("membre-1", DEBUT, fin=DEBUT + 4 * 3600)
    messages: list[str] = []
    r.session(essais, tmp_path, lancer, s, maintenant=lambda: next(horloge),
              journal=messages.append)
    # 4 h = 240 min : deux essais de 95 min tiennent (190 min), le troisième dépasserait.
    assert len(lances) == 2 and s.rang == 2
    assert "fin de session" in messages[-1]


def test_remise_a_zero_comptee_dans_la_marge(tmp_path: Path) -> None:
    # 90 min avant la fin : sans la remise à zéro (85 min), un essai serait lancé ; avec elle
    # (95 min), aucun (règle 4, #240).
    lances: list[plan.Essai] = []
    r.session(p1(), tmp_path, lambda e, s: lances.append(e) or ecrire(tmp_path, e, 0),
              r.Session("membre-1", DEBUT, fin=DEBUT + 90 * 60), maintenant=lambda: DEBUT,
              journal=lambda m: None)
    assert lances == []
    # Valeur relevée à la répétition (T6) plus courte : 2 min, marge de 87 min, l'essai tient.
    s = r.Session("membre-1", DEBUT, fin=DEBUT + 90 * 60, remise_a_zero_s=120)
    horloge = iter([DEBUT, DEBUT + 87 * 60])
    r.session(p1(), tmp_path, lambda e, s: lances.append(e) or ecrire(tmp_path, e, 1), s,
              maintenant=lambda: next(horloge), journal=lambda m: None)
    assert len(lances) == 1 and s.json()["remise_a_zero_s"] == 120
    with pytest.raises(ValueError, match="remise à zéro"):
        r.Session("membre-1", DEBUT, remise_a_zero_s=0)


def test_session_relance_puis_s_arrete_sur_un_essai_toujours_invalide(tmp_path: Path) -> None:
    essais = p1()[:9]
    poussees = []

    def lancer(e: plan.Essai, s: r.Session) -> Path:
        n = len(list(tmp_path.iterdir()))
        return ecrire(tmp_path, e, n, invalide="horloge" if r.cle(e) == r.cle(essais[2])
                      else None)

    messages: list[str] = []
    faits = r.session(essais, tmp_path, lancer, r.Session("membre-2", DEBUT),
                      apres=poussees.append, journal=messages.append)
    # Bloc 1 entier, puis l'invalide une seconde fois : arrêt, rien n'est sauté.
    assert len(faits) == 10 and poussees == faits
    assert "arrêt" in messages[-1]


def test_session_pousse_aussi_les_interrompus(tmp_path: Path) -> None:
    essais = p1()[:1]
    coupe = ecrire(tmp_path, essais[0], 0, termine=False)
    poussees = []
    r.session(essais, tmp_path, lambda e, s: ecrire(tmp_path, e, 1), r.Session("membre-1",
                                                                              DEBUT),
              apres=poussees.append, journal=lambda m: None)
    assert poussees[0] == coupe and len(poussees) == 2


def test_pseudonyme_obligatoire() -> None:
    with pytest.raises(ValueError, match="pseudonyme"):
        r.Session("luciano", DEBUT)
    s = r.Session("membre-3", DEBUT, epinglage="edge-a:0,1 cloud:2,3", hote={"coeurs": "4"})
    j = s.json()
    assert j["membre"] == "membre-3" and j["identifiant"] == "s20270115T0800Z"
    assert set(j) == {"identifiant", "membre", "debut", "fin_prevue", "hote", "epinglage",
                      "rang", "remise_a_zero_s"}
    assert j["remise_a_zero_s"] == 600


def test_lire_fin() -> None:
    assert r.lire_fin("2027-01-15T08:00Z") == DEBUT
    with pytest.raises(ValueError, match="UTC"):
        r.lire_fin("2027-01-15T09:00")


class Git:
    """Réponses de git simulées : `diff` et `ls-files` renvoient les fichiers donnés."""

    def __init__(self, changes: list[str], hors_suivi: tuple[str, ...] = ()) -> None:
        self.changes, self.hors_suivi, self.appels = changes, hors_suivi, []

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.appels.append(argv)
        sortie = {"diff": self.changes, "ls-files": list(self.hors_suivi)}.get(argv[3], [])
        return subprocess.CompletedProcess(argv, 0, "\n".join(sortie), "")


def test_refus_si_le_code_des_services_a_change(tmp_path: Path) -> None:
    ecrire(tmp_path, p1()[0], 0, commit="abc123", epinglage="edge-a:0,1")
    libre = Git(["docs/PROTOCOLE.md", "experiments/analyseur/rapport.py", "README.md"],
                ("experiments/runs/x/plan.json",))
    assert r.refus_de_demarrer(tmp_path, tmp_path, "edge-a:0,1", libre) == []
    assert libre.appels[0][3:] == ["diff", "--name-only", "abc123"]
    refus = r.refus_de_demarrer(tmp_path, tmp_path, "edge-a:0,1",
                                Git(["edge/envoyeur.py", "docs/JOURNAL.md"]))
    assert len(refus) == 1 and "edge/envoyeur.py" in refus[0] and "JOURNAL" not in refus[0]
    # Le script d'essai et le déploiement font partie de ce qui est mesuré.
    assert r.refus_de_demarrer(tmp_path, tmp_path, "edge-a:0,1",
                               Git(["experiments/essai/lancer.py"]))


def test_refus_si_l_epinglage_differe(tmp_path: Path) -> None:
    ecrire(tmp_path, p1()[0], 0, epinglage="edge-a:0,1 cloud:2,3")
    refus = r.refus_de_demarrer(tmp_path, tmp_path, None, Git([]))
    assert len(refus) == 1 and "épinglage" in refus[0]


def test_premiere_session_refusee_si_l_arbre_est_modifie(tmp_path: Path) -> None:
    git = Git(["cloud/api.py"])
    refus = r.refus_de_demarrer(tmp_path / "vide", tmp_path, None, git)
    assert "non commitées" in refus[0] and git.appels[0][3:] == ["diff", "--name-only", "HEAD"]


def test_pousser_reessaie_puis_signale(tmp_path: Path) -> None:
    dossier = tmp_path / "experiments" / "runs" / "essai"
    dossier.mkdir(parents=True)
    appels: list[list[str]] = []
    pushs = iter([1, 1, 0])

    def git(argv: list[str]) -> subprocess.CompletedProcess:
        appels.append(argv)
        code = next(pushs) if argv[3] == "push" else 0
        return subprocess.CompletedProcess(argv, code, "", "réseau")

    attentes: list[float] = []
    assert r.pousser(dossier, tmp_path, "campagne/s6", git, dormir=attentes.append) is None
    assert [a[3] for a in appels] == ["add", "commit", "push", "push", "push"]
    assert appels[1][-1] == "experiments/runs/essai" and attentes == [2.0, 4.0]
    assert appels[-1][-1] == "HEAD:campagne/s6"
    echec = r.pousser(dossier, tmp_path, "b", lambda a: subprocess.CompletedProcess(
        a, 0 if a[3] != "push" else 1, "", "refusé"), dormir=lambda s: None)
    assert echec and "refusé" in echec


def test_commande_campagne_refusee_sans_pseudonyme_ou_a_deux_edges(tmp_path: Path) -> None:
    from experiments.essai import __main__ as cli

    with pytest.raises(SystemExit):
        cli.main(["--runs", str(tmp_path), "campagne", "--membre", "luciano"])
    with pytest.raises(SystemExit):
        cli.main(["--deux-edges", "--runs", str(tmp_path), "campagne", "--membre", "membre-1"])
