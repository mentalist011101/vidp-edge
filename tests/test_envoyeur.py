"""Envoyeur (S1-5) contre un faux Cloud (docs/INTERFACES.md, section 7).

Le faux Cloud répond 201 au premier PUT d'une clé, 200 « déjà reçu » au rejeu, 503 une fois sur
trois, et 404 à un élément dont la vidéo n'est pas encore reçue. Critère du contrat : tout finit
dans envoye/ et rien n'est renvoyé après confirmation.
"""

from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from common.timeutil import utc_now
from edge.decoupeur import ConfigDecoupeur, Decoupeur
from edge.envoyeur import (
    DIRECT,
    HORS_PARTAGE,
    RATTRAPAGE,
    ConfigEnvoyeur,
    Envoyeur,
    Partage,
    Reponse,
    backoff,
    requete,
)
from tests.outils_envoi import (
    NODE,
    VIDEO,
    FauxCloud,
    chemin,
    deposer,
    deposer_original,
    deposer_tout,
    faux_cloud,
)


@pytest.fixture
def cloud() -> Iterator[tuple[FauxCloud, str]]:
    with faux_cloud() as c:
        yield c


def envoyeur(racine: Path, url: str, **kw: float) -> Envoyeur:
    kw.setdefault("delai_requete_s", 2.0)
    kw.setdefault("lien_base_s", 0.0)
    kw.setdefault("alea", 0.0)
    return Envoyeur(ConfigEnvoyeur(racine=racine, cloud_url=url,
                                   essai_base_s=kw.pop("delai", 0.0), **kw))


def vider(e: Envoyeur, passes: int = 50) -> None:
    for _ in range(passes):
        e.passe()
        if not e.a_envoyer():
            return


# --- Tests ----------------------------------------------------------------------------------


def test_tout_finit_dans_envoye_sans_renvoi_apres_confirmation(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    etat, url = cloud
    tous = deposer_tout(tmp_path)
    vider(envoyeur(tmp_path, url))

    assert list((tmp_path / "a-envoyer").iterdir()) == []
    assert sorted(p.name for p in (tmp_path / "envoye").iterdir()) == sorted(
        d.nom_fichier() for d in tous)
    assert 503 in [c for _, c in etat.journal], "le faux Cloud doit avoir répondu 503"
    for d in tous:
        codes = etat.codes(chemin(d))
        assert codes.count(201) == 1
        # Plus aucune requête après la confirmation.
        assert codes[-1] in (200, 201) and sum(c in (200, 201) for c in codes) == 1
        assert etat.recus[chemin(d)] == (tmp_path / d.fichier).read_bytes()


def test_ordre_video_sous_titres_360p_audio_480p(
        tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer_tout(tmp_path, segments=3, blocs=3)
    for n in range(2):
        deposer(tmp_path, "audio", n, "opus")
    envoyeur(tmp_path, url, envois_simultanes=1).passe()  # un à la fois : ordre exact
    ordre = [p for p, _ in etat.journal]
    assert ordre == [
        f"/api/v1/videos/{NODE}/{VIDEO}",
        *(f"/api/v1/sous-titres/{NODE}/{VIDEO}/{n}" for n in (2, 1, 0)),  # récents d'abord
        *(f"/api/v1/segments/{NODE}/{VIDEO}/360p/{n}" for n in range(3)),
        *(f"/api/v1/audio/{NODE}/{VIDEO}/{n}" for n in range(2)),  # contrat de #20
        *(f"/api/v1/segments/{NODE}/{VIDEO}/480p/{n}" for n in range(3)),
    ]
    assert 404 not in [c for _, c in etat.journal]


def test_elements_attendent_la_video(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    deposer(tmp_path, "segment", 0, "360p")
    etat.imposes[chemin(video)] = 503
    e = envoyeur(tmp_path, url)
    for _ in range(3):
        e.passe()
    # Aucun segment tenté tant que la vidéo n'est pas confirmée : pas de 404 inutile.
    assert {p for p, _ in etat.journal} == {chemin(video)}
    del etat.imposes[chemin(video)]
    vider(e)
    assert list((tmp_path / "a-envoyer").iterdir()) == []


def test_rejeu_apres_confirmation_perdue(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Le Cloud a reçu l'élément mais la confirmation s'est perdue : 200 au rejeu, confirmé."""
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    etat.recus[chemin(video)] = (tmp_path / video.fichier).read_bytes()
    assert envoyeur(tmp_path, url).passe() == 1
    assert etat.codes(chemin(video)) == [200]
    assert (tmp_path / "envoye" / video.nom_fichier()).exists()


@pytest.mark.parametrize("code", [403, 409, 422])
def test_refus_journalise_sans_nouvel_essai(
    tmp_path: Path, cloud: tuple[FauxCloud, str], code: int, caplog: pytest.LogCaptureFixture
) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 0, "480p")
    etat.imposes[chemin(seg)] = code
    e = envoyeur(tmp_path, url)
    for _ in range(5):
        e.passe()
    assert etat.codes(chemin(seg)) == [code]
    assert (tmp_path / "a-envoyer" / seg.nom_fichier()).exists()  # rien n'est jeté (D4)
    refus = [r for r in caplog.records if r.levelname == "ERROR"]
    assert refus and refus[0].event == seg.cle and refus[0].http == code
    # Refusé = perte au sens du protocole, avec sa raison ; même après un redémarrage.
    assert e.buffer.pertes()["refuse"] == 1
    redemarre = envoyeur(tmp_path, url)
    redemarre.passe()
    assert etat.codes(chemin(seg)) == [code]
    assert redemarre.buffer.pertes()["refuse"] == 1


def test_cloud_injoignable_puis_revenu(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    tous = deposer_tout(tmp_path, segments=2, blocs=1)
    # Port fermé : connexion refusée, rien ne bouge, pas d'exception.
    hors_ligne = envoyeur(tmp_path, "http://127.0.0.1:9", delai_requete_s=0.5)
    assert hors_ligne.passe() == 0
    assert len(list((tmp_path / "a-envoyer").iterdir())) == len(tous)
    vider(envoyeur(tmp_path, url))
    assert len(list((tmp_path / "envoye").iterdir())) == len(tous)


def test_delai_avant_nouvel_essai(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    etat.imposes[chemin(video)] = 503
    e = envoyeur(tmp_path, url, delai=60)
    e.passe()
    e.passe()
    assert etat.codes(chemin(video)) == [503]


def test_entetes_et_corps_du_segment(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 17, "480p", contenu=b"\x47" * 188 * 10)
    vider(envoyeur(tmp_path, url))
    entetes = etat.entetes[chemin(seg)]
    assert entetes["Content-Type"] == "video/mp2t"
    assert entetes["X-VidP-Sha256"] == seg.sha256
    assert float(entetes["X-VidP-Duree-S"]) == 6.0
    assert float(entetes["X-VidP-Debut-S"]) == 102.0
    assert entetes["X-VidP-Reprise"] == "0"
    assert entetes["X-VidP-Produit"] == seg.produit
    assert etat.recus[chemin(seg)] == b"\x47" * 188 * 10


def test_original_envoye_par_l_appel_des_segments(
        tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Traitement « cloud » (#117) : le morceau de l'original part comme un segment."""
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer(tmp_path, "video")
    d = deposer_original(tmp_path, 3, 18.0, contenu=b"\x47" * 188)
    (tmp_path / "originaux" / d.nom_fichier()).rename(tmp_path / "a-envoyer" / d.nom_fichier())
    vider(envoyeur(tmp_path, url))
    p = f"/api/v1/segments/{NODE}/{VIDEO}/original/3"
    assert etat.codes(p) == [201] and etat.recus[p] == b"\x47" * 188
    h = etat.entetes[p]
    assert h["Content-Type"] == "video/mp2t" and h["X-VidP-Sha256"] == d.sha256
    assert (float(h["X-VidP-Debut-S"]), float(h["X-VidP-Duree-S"])) == (18.0, 6.0)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")
def test_cloud_only_chaque_morceau_arrive_une_fois(
        tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Critère de fin de #117 : en traitement « cloud », la vidéo annonce `traitement` = cloud
    et chaque morceau de l'original arrive au Cloud une fois, malgré les 503."""
    etat, url = cloud
    d = Decoupeur(ConfigDecoupeur(node=NODE, flux="cam1", titre="Cam", source="mire:20",
                                  racine=tmp_path, temps_reel=False, traitement="cloud"))
    assert d.executer_reprise() == 0
    vider(envoyeur(tmp_path, url))
    assert not list((tmp_path / "a-envoyer").glob("*.json"))
    video = d.video.video
    [corps] = [c for p, c in etat.recus.items() if p == f"/api/v1/videos/{NODE}/{video}"]
    assert json.loads(corps)["traitement"] == "cloud"
    morceaux = sorted(p for p in etat.recus if "/original/" in p)
    assert len(morceaux) == len(list((tmp_path / "videos" / video / "original").glob("*.ts")))
    assert all(etat.codes(p).count(201) == 1 for p in morceaux)
    assert not [p for p in etat.recus if "/360p/" in p or "/480p/" in p or "/audio/" in p]



def test_entetes_et_corps_de_l_audio(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer(tmp_path, "video")
    d = deposer(tmp_path, "audio", 4, "opus", contenu=b"OggS-bloc-4")
    vider(envoyeur(tmp_path, url))
    p = f"/api/v1/audio/{NODE}/{VIDEO}/4"
    assert etat.codes(p) == [201] and etat.recus[p] == b"OggS-bloc-4"
    h = etat.entetes[p]
    assert h["Content-Type"] == "audio/ogg" and h["X-VidP-Sha256"] == d.sha256
    assert (h["X-VidP-Debut-S"], h["X-VidP-Duree-S"]) == ("120.0", "30.0")
    assert (h["X-VidP-Reprise"], h["X-VidP-Produit"]) == ("0", d.produit)


def test_ignore_tmp_et_descripteur_illisible(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    e = envoyeur(tmp_path, url)
    (tmp_path / "a-envoyer" / "x.json.tmp").write_text("{}")
    (tmp_path / "a-envoyer" / "casse.json").write_text("{pas du json")
    assert e.a_envoyer() == []
    assert e.passe() == 0
    assert etat.journal == []
    assert e.buffer.pertes()["descripteur_illisible"] == 1  # compté, pas ignoré en silence


def test_fichier_absent_non_reessaye(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    (tmp_path / video.fichier).unlink()
    e = envoyeur(tmp_path, url)
    e.passe()
    e.passe()
    assert etat.journal == []
    assert (tmp_path / "a-envoyer" / video.nom_fichier()).exists()
    assert e.buffer.pertes()["fichier_absent"] == 1


def test_empreinte_fausse_non_envoyee(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    e = envoyeur(tmp_path, url)
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 0, "360p")
    (tmp_path / seg.fichier).write_bytes(b"corrompu")  # le fichier a changé après publication
    vider(e)
    assert chemin(seg) not in etat.recus
    assert e.buffer.pertes()["empreinte"] == 1


def test_boucle_s_arrete(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    _, url = cloud
    deposer_tout(tmp_path, segments=1, blocs=1)
    arret = threading.Event()
    fil = threading.Thread(target=envoyeur(tmp_path, url, scrutation_s=0.05).executer,
                           args=(arret,))
    fil.start()
    try:
        for _ in range(100):
            if not list((tmp_path / "a-envoyer").iterdir()):
                break
            arret.wait(0.05)
        assert list((tmp_path / "a-envoyer").iterdir()) == []
    finally:
        arret.set()
        fil.join(timeout=5)
    assert not fil.is_alive()


# --- Module d'envoi (S2-2) ------------------------------------------------------------------


def test_backoff_double_jusqu_au_plafond() -> None:
    assert [backoff(n, 1.0, 10.0) for n in range(1, 7)] == [1, 2, 4, 8, 10, 10]
    for _ in range(200):
        assert 0.8 <= backoff(1, 1.0, 10.0, alea=0.2) <= 1.2


def test_ordre_respecte_avec_envois_simultanes(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    """Deux envois en parallèle : chaque requête part au plus un rang plus tôt que dans l'ordre
    d'envoi, la vidéo reste seule en tête, et aucun 404."""
    etat, url = cloud
    etat.panne_tous_les = 0
    etat.latence_s = 0.05
    deposer_tout(tmp_path, segments=3, blocs=3)
    envoyeur(tmp_path, url, envois_simultanes=2).passe()
    attendu = [
        f"/api/v1/videos/{NODE}/{VIDEO}",
        *(f"/api/v1/sous-titres/{NODE}/{VIDEO}/{n}" for n in (2, 1, 0)),
        *(f"/api/v1/segments/{NODE}/{VIDEO}/360p/{n}" for n in range(3)),
        *(f"/api/v1/segments/{NODE}/{VIDEO}/480p/{n}" for n in range(3)),
    ]
    ordre = [p for p, _ in etat.journal]
    assert sorted(ordre) == sorted(attendu) and ordre[0] == attendu[0]
    assert all(abs(ordre.index(p) - attendu.index(p)) <= 1 for p in attendu)
    assert 404 not in [c for _, c in etat.journal]


@pytest.mark.parametrize("simultanes", [1, 2, 3])
def test_envois_simultanes_limites(
    tmp_path: Path, cloud: tuple[FauxCloud, str], simultanes: int
) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    etat.latence_s = 0.1
    deposer_tout(tmp_path, segments=4, blocs=0)
    vider(envoyeur(tmp_path, url, envois_simultanes=simultanes))
    assert etat.max_simultanes == simultanes
    assert len(etat.recus) == 9


def test_connexion_reutilisee(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer_tout(tmp_path, segments=4, blocs=2)
    e = envoyeur(tmp_path, url, envois_simultanes=2)
    e.passe()
    assert len(etat.recus) == 11
    assert e.client.connexions_ouvertes <= 2  # une par fil d'envoi, pas une par requête


def test_nouvelle_connexion_apres_confirmation_perdue(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    """Le Cloud reçoit, la connexion est coupée avant la réponse : nouvelle connexion, rejeu,
    200 « déjà reçu »."""
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    etat.perdre_reponse.add(chemin(video))
    e = envoyeur(tmp_path, url, envois_simultanes=1)
    vider(e)
    assert etat.codes(chemin(video)) == [201, 200]
    assert e.client.connexions_ouvertes == 2
    assert (tmp_path / "envoye" / video.nom_fichier()).exists()


def test_lien_coupe_une_seule_sonde(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Cloud injoignable : un seul envoi tenté, puis plus rien jusqu'à la fin de l'attente du
    lien ; au retour, une sonde à la fois, puis de nouveau tous les fils."""
    etat, url = cloud
    etat.panne_tous_les = 0
    etat.tout_fermer = True
    deposer_tout(tmp_path, segments=4, blocs=2)
    e = envoyeur(tmp_path, url, envois_simultanes=3, lien_base_s=60, lien_plafond_s=120)
    e.passe()
    e.passe()
    assert len(etat.journal) == 1  # une seule tentative, pas 3 en parallèle ni à chaque passe
    assert e.lien_coupe and e.attente_lien_s() > 50
    # Le lien revient (fin d'attente simulée) : une sonde seule, puis le reste.
    etat.tout_fermer = False
    e._lien_rouvert = 0.0
    vider(e)
    assert not e.lien_coupe
    assert len(etat.recus) == 11
    assert e.buffer.ligne(f"{NODE}__{VIDEO}__-__-.json")["essais"] == 2  # sans pénalité


def test_backoff_par_element(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    import time

    _, url = cloud
    video = deposer(tmp_path, "video")
    e = envoyeur(tmp_path, url, delai=10, essai_plafond_s=25)
    e.a_envoyer()
    nom = video.nom_fichier()
    delais = []
    for _ in range(3):
        e.appliquer(nom, Reponse(video, 503, b"", 0, 1.0))
        delais.append(round(e.buffer.ligne(nom)["prochain_essai"] - time.time()))
    assert delais == [10, 20, 25]
    assert not e.lien_coupe  # une erreur HTTP prouve que le lien marche



# --- Partage direct / rattrapage (S2-2, D4) -------------------------------------------------


def test_partage_classe_par_age() -> None:
    p = Partage(seuil_s=12.0)
    maintenant = time.time()
    recent, ancien = utc_now(), "2026-12-14T09:01:48.412Z"
    assert p.flux("video", ancien, maintenant) == HORS_PARTAGE
    assert p.flux("st", ancien, maintenant) == HORS_PARTAGE
    assert p.flux("segment", recent, maintenant) == DIRECT
    assert p.flux("segment", ancien, maintenant) == RATTRAPAGE
    assert p.flux("segment", None, maintenant) == DIRECT  # âge inconnu : traité en direct


def test_partage_une_file_vide_laisse_tout_a_l_autre() -> None:
    p = Partage(part_rattrapage=0.3)
    for _ in range(5):
        p.noter(RATTRAPAGE, 1000, 0.0)
    assert p.choisir(direct=False, rattrapage=True, maintenant=0.0) == RATTRAPAGE
    assert p.choisir(direct=True, rattrapage=False, maintenant=0.0) == DIRECT
    assert p.choisir(direct=False, rattrapage=False, maintenant=0.0) is None


@pytest.mark.parametrize("taille_rattrapage", [100, 400])
def test_partage_donne_30_pour_cent_des_octets_au_rattrapage(taille_rattrapage: int) -> None:
    """Les deux files attendent toujours : 30 % des octets au rattrapage, quelles que soient
    les tailles des éléments (le partage compte en octets, pas en requêtes)."""
    p = Partage(part_rattrapage=0.3, fenetre_s=1e9)
    taille = {DIRECT: 100, RATTRAPAGE: taille_rattrapage}
    for _ in range(1000):
        flux = p.choisir(direct=True, rattrapage=True, maintenant=0.0)
        p.noter(flux, taille[flux], 0.0)
    octets = p.octets(0.0)
    assert 0.29 < octets[RATTRAPAGE] / (octets[DIRECT] + octets[RATTRAPAGE]) < 0.31


def test_partage_fenetre_glissante() -> None:
    p = Partage(fenetre_s=30.0)
    p.noter(RATTRAPAGE, 1000, 0.0)
    p.noter(DIRECT, 500, 20.0)
    assert p.octets(29.0) == {DIRECT: 500, RATTRAPAGE: 1000}
    assert p.octets(31.0) == {DIRECT: 500, RATTRAPAGE: 0}  # le premier envoi est sorti


def test_envoi_partage_direct_et_rattrapage(tmp_path: Path) -> None:
    """Retard accumulé (segments 0 à 4, anciens) et direct (5 à 9, récents) : le direct passe
    d'abord et prend l'essentiel ; dans chaque file, 360p avant 480p, le plus ancien d'abord."""
    deposer(tmp_path, "video")
    for n in range(10):
        produit = "2026-12-14T09:01:48.412Z" if n < 5 else utc_now()
        for variante in ("360p", "480p"):
            deposer(tmp_path, "segment", n, variante, produit=produit)
    with faux_cloud(FauxCloud(panne_tous_les=0)) as (etat, url):
        e = envoyeur(tmp_path, url, envois_simultanes=1)
        vider(e)
        ordre = [c for c, code in etat.journal if code == 201][1:]  # sans la vidéo
        marques = sorted(e.buffer.ligne(f.name)["flux"]
                         for f in (tmp_path / "envoye").glob("*p.json"))  # 360p et 480p
    assert len(ordre) == 20
    flux = ["rattrapage" if int(c.rsplit("/", 1)[1]) < 5 else "direct" for c in ordre]
    assert flux[0] == "direct"
    assert 2 <= flux[:10].count("rattrapage") <= 4  # environ 30 % tant que les deux attendent
    for f in ("direct", "rattrapage"):
        sous_ordre = [c.split("/")[-2:] for c, x in zip(ordre, flux, strict=True) if x == f]
        assert sous_ordre == sorted(sous_ordre, key=lambda v: (v[0], int(v[1])))
    assert marques == ["direct"] * 10 + ["rattrapage"] * 10  # flux noté dans la base


# --- Métriques (S4-1 b, #143) ---------------------------------------------------------------


def valeur(nom: str, **libelles: str) -> float:
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(nom, libelles) or 0.0


def test_metriques_des_envois(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Chaque réponse est comptée par issue ; octets et séjour sur l'Edge des confirmés."""
    etat, url = cloud
    noms = ("confirme", "deja_recu", "erreur_cloud", "reseau")
    avant = {i: valeur("vidp_edge_envois_total", variante="480p", issue=i) for i in noms}
    def octets_480p() -> float:  # direct ou rattrapage selon l'âge du produit des descripteurs
        return sum(valeur("vidp_edge_octets_confirmes_total", variante="480p", flux=f)
                   for f in ("direct", "rattrapage"))

    octets = octets_480p()
    sejours = valeur("vidp_edge_sejour_secondes_count", variante="480p")
    requetes = valeur("vidp_edge_duree_requete_secondes_count")
    tous = deposer_tout(tmp_path)
    vider(envoyeur(tmp_path, url))
    seg480 = [d for d in tous if d.variante == "480p"]
    pannes_480 = sum(c in (404, 503) for d in seg480 for c in etat.codes(chemin(d)))
    assert valeur("vidp_edge_envois_total", variante="480p", issue="confirme") \
        - avant["confirme"] == len(seg480)
    assert valeur("vidp_edge_envois_total", variante="480p", issue="erreur_cloud") \
        - avant["erreur_cloud"] == pannes_480 > 0
    assert octets_480p() - octets == sum(d.octets for d in seg480)
    assert valeur("vidp_edge_sejour_secondes_count", variante="480p") - sejours == len(seg480)
    assert valeur("vidp_edge_duree_requete_secondes_count") - requetes == sum(
        len(etat.codes(chemin(d))) for d in tous)
    # Élément que le Cloud a déjà (réponse perdue avant la confirmation) : « déjà reçu ».
    etat.panne_tous_les = 0
    d = deposer(tmp_path, "segment", 9, "480p")
    etat.imposes[chemin(d)] = 200
    vider(envoyeur(tmp_path, url))
    assert etat.codes(chemin(d)) == [200]
    assert valeur("vidp_edge_envois_total", variante="480p", issue="deja_recu") \
        - avant["deja_recu"] == 1


def test_metriques_lien_coupe_et_jauges(tmp_path: Path) -> None:
    """Cloud injoignable : envoi compté « reseau », lien coupé, backlog et pertes en jauge."""
    reseau = valeur("vidp_edge_envois_total", variante="video", issue="reseau")
    d = deposer(tmp_path, "video")
    e = envoyeur(tmp_path, "http://127.0.0.1:9", lien_base_s=60.0)
    e.passe()
    assert valeur("vidp_edge_envois_total", variante="video", issue="reseau") - reseau == 1
    e.mesurer(forcer=True)
    assert valeur("vidp_edge_lien_coupe") == 1
    assert valeur("vidp_edge_attente_elements") == 1
    assert valeur("vidp_edge_attente_octets") == d.octets
    assert valeur("vidp_edge_palier") == 0
    assert valeur("vidp_edge_pertes", raison="fichier_absent") == 0
    # Une perte (fichier disparu) apparaît dans la jauge, lue dans les compteurs du buffer.
    seg = deposer(tmp_path, "segment", 1, "480p")
    (tmp_path / seg.fichier).unlink()
    e2 = envoyeur(tmp_path, "http://127.0.0.1:9")
    e2.appliquer(seg.nom_fichier(), e2.traiter(seg.nom_fichier()))
    e2.mesurer(forcer=True)
    assert valeur("vidp_edge_pertes", raison="fichier_absent") == 1


# --- mTLS (S5-1, D9) ------------------------------------------------------------------------

PKI = Path(__file__).resolve().parents[1] / "deploy" / "pki" / "pki.sh"


@pytest.fixture
def pki(tmp_path: Path) -> Path:
    if shutil.which("openssl") is None:
        pytest.skip("openssl requis")
    d = tmp_path / "pki"
    for args in (("ca",), ("serveur", "cloud", "IP:127.0.0.1"), ("client", NODE)):
        subprocess.run([str(PKI), args[0], str(d), *args[1:]], check=True,  # noqa: S603
                       capture_output=True)
    return d


def cloud_mtls(d: Path) -> ssl.SSLContext:
    """Faux Cloud qui exige un certificat client signé par la CA, comme l'entrée mTLS de Nginx."""
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=d / "ca.crt")
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(d / "cloud.crt", d / "cloud.key")
    return ctx


def test_mtls_envois_confirmes_avec_le_certificat_de_l_edge(tmp_path: Path, pki: Path) -> None:
    with faux_cloud(tls=cloud_mtls(pki)) as (etat, url):
        etat.panne_tous_les = 0
        assert url.startswith("https://127.0.0.1:")
        tous = deposer_tout(tmp_path / "buffer", segments=2, blocs=1)
        e = envoyeur(tmp_path / "buffer", url, tls_ca=pki / "ca.crt",
                     tls_cert=pki / f"{NODE}.crt", tls_cle=pki / f"{NODE}.key")
        vider(e)
        assert {chemin(d) for d in tous} <= set(etat.recus)
        assert not list((tmp_path / "buffer" / "a-envoyer").glob("*.json"))


@pytest.mark.parametrize("cas", ["sans_certificat", "autre_ca", "cloud_inconnu"])
def test_mtls_refuse_rien_n_est_perdu(tmp_path: Path, pki: Path, cas: str) -> None:
    """Poignée de main refusée : vue comme un lien coupé, tout reste dans le buffer (D4)."""
    autre = tmp_path / "autre"
    for args in (("ca",), ("client", NODE)):
        subprocess.run([str(PKI), args[0], str(autre), *args[1:]], check=True,  # noqa: S603
                       capture_output=True)
    options = {
        "sans_certificat": {"tls_ca": pki / "ca.crt"},
        "autre_ca": {"tls_ca": pki / "ca.crt", "tls_cert": autre / f"{NODE}.crt",
                     "tls_cle": autre / f"{NODE}.key"},
        # L'Edge ne fait confiance qu'à une autre CA : il refuse le certificat du Cloud.
        "cloud_inconnu": {"tls_ca": autre / "ca.crt", "tls_cert": pki / f"{NODE}.crt",
                          "tls_cle": pki / f"{NODE}.key"},
    }[cas]
    with faux_cloud(tls=cloud_mtls(pki)) as (etat, url):
        etat.panne_tous_les = 0
        tous = deposer_tout(tmp_path / "buffer", segments=1, blocs=0)
        e = envoyeur(tmp_path / "buffer", url, **options)
        for _ in range(3):
            e.passe()
        assert not etat.recus
        assert len(list((tmp_path / "buffer" / "a-envoyer").glob("*.json"))) == len(tous)
        assert sum(e.buffer.pertes().values()) == 0


@pytest.mark.parametrize("options", [
    {"cloud_url": "http://cloud:8000", "tls_ca": Path("ca.crt")},
    {"cloud_url": "https://cloud", "tls_cert": Path("edge.crt")},
    {"cloud_url": "https://cloud", "tls_cle": Path("edge.key")},
])
def test_configuration_tls_incoherente_refusee(tmp_path: Path, options: dict) -> None:
    with pytest.raises(ValueError):
        ConfigEnvoyeur(racine=tmp_path, **options)


def test_fin_envoyee_par_la_meme_file(tmp_path: Path) -> None:
    """Descripteur « fin » (#169) : PUT …/fin avec le corps de fin.json, confirmé, puis envoye/."""
    tous = deposer_tout(tmp_path, segments=2, blocs=0)
    fin = deposer(tmp_path, "fin")
    r = requete(fin, tmp_path)
    assert r.chemin == f"/api/v1/videos/{NODE}/{VIDEO}/fin"
    assert r.entetes == {"Content-Type": "application/json"}
    assert json.loads(r.corps) == {"dernier_segment": 3, "fin": fin.produit}
    with faux_cloud() as (etat, url):
        etat.panne_tous_les = 0
        e = Envoyeur(ConfigEnvoyeur(racine=tmp_path, cloud_url=url, lien_base_s=0.0, alea=0.0,
                                    essai_base_s=0.0))
        for _ in range(20):
            e.passe()
            if not e.a_envoyer():
                break
        assert {chemin(d) for d in [*tous, fin]} <= set(etat.recus)
        # Après la vidéo et le 360p (priorité 5, contrat section 5 ; ordre fin : test_buffer). Le
        # partage direct / rattrapage peut faire passer le dernier 480p après la fin.
        ordre = [c for c, _ in etat.journal if c in {chemin(d) for d in [*tous, fin]}]
        assert ordre.index(chemin(fin)) > max(ordre.index(chemin(d)) for d in tous
                                              if d.variante in (None, "360p"))
    assert (tmp_path / "envoye" / fin.nom_fichier()).exists()
