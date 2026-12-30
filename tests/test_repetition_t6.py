"""Répétition T6 en une commande (#258, deploy/terraform/repetition_t6.sh).

Le script est sourcé dans bash ; les étapes lourdes (KVM, Terraform, Ansible, essai) sont
remplacées par des commandes factices. On vérifie l'enchaînement, l'arrêt sous le seuil de
disque libre et le compte rendu.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "deploy" / "terraform" / "repetition_t6.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("setsid") is None,
                                reason="bash et setsid (util-linux) requis")


def bash(code: str, tmp_path: Path, **env: str) -> subprocess.CompletedProcess:
    """Source le script (sans lancer main) puis exécute `code`."""
    environnement = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
                     "VIDP_T6_DISQUE": str(tmp_path), "VIDP_T6_INTERVALLE": "1", **env}
    (tmp_path / "home").mkdir(exist_ok=True)
    return subprocess.run(["bash", "-c", f"source {SCRIPT}\n{code}"],  # noqa: S603, S607
                          capture_output=True, text=True, env=environnement, timeout=120,
                          check=False)


def etapes(sortie: Path) -> dict[str, list[str]]:
    lignes = (sortie / "etapes.tsv").read_text().splitlines()
    return {ligne.split("\t")[0]: ligne.split("\t") for ligne in lignes}


# Étapes factices : tout réussit, sauf celles listées dans ECHECS.
FACTICES = """
eteindre_vm() { echo "VM éteintes" >> "$SORTIE/vm-eteintes"; }
depart() { echo commit=abc123 > "$SORTIE/version.txt"; }
factice() { case " ${ECHECS:-} " in *" $1 "*) echo échec; return 3 ;; esac; echo ok; }
for f in verifications outils hote images epinglage swtpm deploiement cloud_4go essai \\
    remise_a_zero; do
  eval "$f() { factice $f; }"
done
"""


def test_syntaxe() -> None:
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)  # noqa: S603, S607


def test_toutes_les_etapes_dans_l_ordre_et_compte_rendu(tmp_path) -> None:
    sortie = tmp_path / "t6"
    r = bash(FACTICES + f'export ECHECS=""; main --sortie {sortie}', tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    vues = etapes(sortie)
    assert list(vues) == ["depart", "verifications", "outils", "hote", "images", "epinglage",
                          "swtpm", "deploiement", "cloud_4go", "essai", "remise_a_zero"]
    for nom, ligne in vues.items():
        assert ligne[4] == "réussie", nom
        assert ligne[1].endswith("Z") and "." in ligne[1]   # UTC à la milliseconde
        assert float(ligne[3]) >= 0
    rapport = (sortie / "rapport.md").read_text()
    assert "`abc123`" in rapport
    assert "| Cloud en 4 Go (#58) | réussie |" in rapport
    assert "Arrêt pour inactivité" in rapport and "non testable" in rapport
    assert (sortie / "rapport.json").exists() and (sortie / "df-fin.txt").exists()
    assert (sortie / "journaux" / "deploiement.log").read_text().strip() == "ok"


def test_echec_du_deploiement_saute_la_suite_et_le_dit(tmp_path) -> None:
    sortie = tmp_path / "t6"
    r = bash(FACTICES + f'export ECHECS=deploiement; main --sortie {sortie}', tmp_path)
    assert r.returncode != 0
    vues = etapes(sortie)
    assert vues["deploiement"][4] == "échouée" and "code 3" in vues["deploiement"][5]
    for nom in ("cloud_4go", "essai", "remise_a_zero"):
        assert vues[nom][4:] == ["non lancée", "déploiement non terminé"]
    assert "| Cloud en 4 Go (#58) | non lancée (déploiement non terminé) |" in (
        sortie / "rapport.md").read_text()


def test_verifications_en_echec_n_installent_rien(tmp_path) -> None:
    sortie = tmp_path / "t6"
    r = bash(FACTICES + f'export ECHECS=verifications; main --sortie {sortie}', tmp_path)
    assert r.returncode != 0
    assert list(etapes(sortie)) == ["depart", "verifications"]
    assert (sortie / "rapport.md").exists()


def test_sans_essai(tmp_path) -> None:
    sortie = tmp_path / "t6"
    r = bash(FACTICES + f'export ECHECS=""; main --sortie {sortie} --sans-essai', tmp_path)
    assert r.returncode == 0, r.stderr
    assert etapes(sortie)["essai"][4:] == ["non lancée", "--sans-essai"]


def test_arret_sous_le_seuil_de_disque_libre(tmp_path) -> None:
    """Seuil plus grand que l'espace libre : l'étape en cours est arrêtée, les VM éteintes,
    les étapes suivantes ne sont pas lancées."""
    sortie = tmp_path / "t6"
    code = FACTICES + (
        'deploiement() { sleep 60; }\n'
        f'export ECHECS=""; main --sortie {sortie}')
    r = bash(code, tmp_path, VIDP_T6_SEUIL_LIBRE=str(10**18))
    assert r.returncode != 0
    assert (sortie / "ARRET_DISQUE").exists()
    # Selon l'instant du premier relevé, l'étape en cours est arrêtée ou aucune n'a démarré ;
    # dans les deux cas, rien ne réussit après l'arrêt.
    statuts = [ligne[4] for ligne in etapes(sortie).values()]
    assert statuts.count("arrêtée") <= 1, statuts
    premier = next(i for i, s in enumerate(statuts) if s != "réussie")
    assert statuts[premier] in ("arrêtée", "non lancée")
    assert set(statuts[premier + 1:]) <= {"non lancée"}, statuts
    assert (sortie / "vm-eteintes").exists()
    assert "Arrêt pour disque plein" in (sortie / "rapport.md").read_text()


def test_arret_tue_tout_le_groupe_de_l_etape(tmp_path) -> None:
    """Les processus lancés par l'étape (Terraform, Ansible) meurent avec elle."""
    sortie = tmp_path / "t6"
    code = FACTICES + (
        f'deploiement() {{ sleep 300 & echo $! > {tmp_path}/fils; wait; }}\n'
        f'export ECHECS=""; main --sortie {sortie}\n'
        f'sleep 1; ! kill -0 "$(cat {tmp_path}/fils)" 2>/dev/null')
    r = bash(code, tmp_path, VIDP_T6_SEUIL_LIBRE=str(10**18))
    assert r.returncode == 0, "le processus fils de l'étape tourne encore"


def test_sortie_dans_le_depot_refusee(tmp_path) -> None:
    r = bash(FACTICES + f'main --sortie {RACINE}/t6', tmp_path)
    assert r.returncode == 2 and "hors du dépôt" in r.stderr


def test_rapport_pic_de_disque_et_sous_etapes(tmp_path) -> None:
    sortie = tmp_path / "t6"
    (sortie / "redeploiement" / "20261230T100000Z_redeploiement").mkdir(parents=True)
    (sortie / "redeploiement" / "20261230T100000Z_redeploiement" / "etapes.json").write_text(
        '{"etapes": [{"nom": "vm", "duree_s": 120.5}, {"nom": "site", "duree_s": 1800.0}]}')
    (sortie / "etapes.tsv").write_text(
        "deploiement\t2026-12-30T10:00:00.000Z\t2026-12-30T10:40:00.000Z\t2400.000\tréussie\t\n"
        "remise_a_zero\t2026-12-30T12:00:00.000Z\t2026-12-30T12:07:00.000Z\t420.000\tréussie\t\n")
    (sortie / "pic-disque.txt").write_text("pic_octets=17300000000\n9000000000 /x/vidp-pool\n")
    (sortie / "disque.tsv").write_text("2026-12-30T10:00:00.000Z\t9000000000\n"
                                       "2026-12-30T10:30:00.000Z\t2500000000\n")
    (sortie / "taille-essai.txt").write_text("123456789\t/x/essais/HY-P2\n")
    r = bash(f'SORTIE={sortie}; ESSAI=HY:P2; rapport', tmp_path)
    assert r.returncode == 0, r.stderr
    rapport = (sortie / "rapport.md").read_text()
    assert "Pic (disques des VM, image Ubuntu, cache du poste) : 17.3 Go" in rapport
    assert "Espace libre le plus bas sous le disque surveillé : 2.5 Go" in rapport
    assert "| vm | 120.5 |" in rapport and "| site | 1800.0 |" in rapport
    assert "durée : 420.000 s" in rapport
    assert "123456789" in rapport
    assert "Arrêt pour disque plein : non" in rapport
