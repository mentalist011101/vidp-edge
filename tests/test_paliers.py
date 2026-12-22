"""Paliers de dégradation, rattrapage depuis l'original, conservation des originaux (S2-3, D4).

Critère de fin de S2-3 : lien plus lent que la production → paliers activés, puis rattrapage ;
rien n'est perdu (chaque segment 360p et 480p reçu une seule fois par le Cloud).
Aucune mesure de performance : seulement des constats fonctionnels.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path

import pytest

from common.contrat import Descripteur
from edge.buffer import (
    ETAT_BUFFER,
    ORIGINAL_ABSENT,
    VERSION_SCHEMA,
    Buffer,
    nouvelles_videos_refusees,
)
from edge.decoupeur import ConfigDecoupeur, Decoupeur, VideoRefusee
from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from edge.paliers import ConfigPaliers, Gestion, Paliers, Rate, Refait, refaire
from tests.outils_envoi import FauxCloud, deposer, deposer_original, faux_cloud

KO = b"x" * 1000
FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
avec_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent (apt install ffmpeg)")


def config(**kw: float) -> ConfigPaliers:
    kw.setdefault("maintien_s", 0.0)
    return ConfigPaliers(**kw)


def lire_etat(racine: Path) -> dict:
    return json.loads((racine / ETAT_BUFFER).read_text())


def video_et_segments(racine: Path, segments: int = 4) -> dict[str, Descripteur]:
    """Vidéo + segments 360p et 480p de 1 ko (0–6 s, 6–12 s…) ; renvoie les segments par nom."""
    deposer(racine, "video")
    tous = [deposer(racine, "segment", n, v, contenu=KO)
            for v in ("360p", "480p") for n in range(segments)]
    return {d.nom_fichier(): d for d in tous}


# --- Machine à paliers ----------------------------------------------------------------------


def test_paliers_montent_aussitot_et_redescendent_avec_hysteresis() -> None:
    p = Paliers(ConfigPaliers(maintien_s=10), maintenant=0)
    assert p.evaluer(0.49, 1) == 0
    assert p.evaluer(0.5, 2) == 1  # D4 : palier 1 à ~50 %
    assert p.evaluer(0.85, 3) == 2  # palier 2 à ~80 %
    assert p.evaluer(0.1, 5) == 2  # moins de 10 s dans le palier : on y reste
    assert p.evaluer(0.65, 20) == 2  # au-dessus de la sortie du palier 2 (60 %)
    assert p.evaluer(0.4, 21) == 1  # entre 30 % et 60 % : palier 1
    assert p.evaluer(0.35, 40) == 1  # au-dessus de la sortie du palier 1 (30 %)
    assert p.evaluer(0.2, 41) == 0
    assert not p.apres_la_crise(0.2, 45)  # pas encore maintenu 10 s au palier 0
    assert p.apres_la_crise(0.2, 52)
    assert not p.apres_la_crise(0.35, 52)  # file trop pleine pour rattraper


def test_seuils_incoherents_refuses() -> None:
    with pytest.raises(ValueError):
        ConfigPaliers(entree_palier1=0.5, sortie_palier1=0.6)


# --- Différer -------------------------------------------------------------------------------


def test_palier_1_differe_le_480p_et_supprime_ce_que_l_original_couvre(tmp_path: Path) -> None:
    segments = video_et_segments(tmp_path)
    deposer_original(tmp_path, 0, 0.0)  # couvre les segments 0 (0–6 s)…
    deposer_original(tmp_path, 1, 6.0)  # … et 1 (6–12 s), pas 2 ni 3
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_envoi=13_000))  # ~8,2 ko en attente : 63 % → palier 1
    assert g.tour(set(), forcer=True) == 1
    for nom, d in segments.items():
        etat = b.ligne(nom)["etat"]
        assert etat == ("differe" if d.variante == "480p" else "en_attente"), nom
        couvert = d.variante == "480p" and d.numero < 2
        assert (tmp_path / d.fichier).exists() != couvert, nom  # supprimé si l'original couvre
        assert (tmp_path / "a-envoyer" / nom).exists()  # descripteur gardé : pas de republication
    assert lire_etat(tmp_path)["palier"] == 1
    assert lire_etat(tmp_path)["differes"] == 4
    g.fermer()


def test_l_audio_est_differe_avec_le_480p_et_garde_son_fichier(tmp_path: Path) -> None:
    video_et_segments(tmp_path, segments=1)
    deposer_original(tmp_path, 0, 0.0)  # couvre aussi le temps du bloc : sans effet sur l'audio
    audio = deposer(tmp_path, "audio", 0, "opus", contenu=KO)
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_envoi=5_000, maintien_s=0.2))  # ~3,2 ko : 64 % → palier 1
    assert g.tour(set(), forcer=True) == 1
    assert b.ligne(audio.nom_fichier())["etat"] == "differe"
    assert (tmp_path / audio.fichier).exists()  # rien pour le refaire : fichier gardé
    g.tour(set(), forcer=True)  # un second tour ne le touche pas
    assert (tmp_path / audio.fichier).exists()
    # Après la crise, l'audio repart tel quel.
    for nom in list(b.prochains()):
        b.confirmer(nom)
    time.sleep(0.25)
    g.tour(set(), forcer=True)
    time.sleep(0.25)
    g.tour(set(), forcer=True)
    assert b.ligne(audio.nom_fichier())["etat"] == "en_attente"
    g.fermer()


def test_audio_differe_sans_fichier_compte_perdu(tmp_path: Path) -> None:
    deposer(tmp_path, "video")
    audio = deposer(tmp_path, "audio", 0, "opus", contenu=KO)
    b = Buffer(tmp_path)
    b.inscrire_nouveaux()
    b.differer(audio.nom_fichier(), supprimer_fichier=False)
    (tmp_path / audio.fichier).unlink()
    assert b.verifier()["perdus"] == 1  # au redémarrage, pas d'original pour le refaire
    assert b.pertes()["original_absent"] == 1


def test_palier_2_ne_garde_que_les_metadonnees(tmp_path: Path) -> None:
    video_et_segments(tmp_path)
    deposer(tmp_path, "st", 0, "st")
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_envoi=9_000))  # ~8,5 ko : 94 % → palier 2
    assert g.tour(set(), forcer=True) == 2
    assert b.etats() == {"differe": 8, "en_attente": 2}  # restent la vidéo et les sous-titres
    g.fermer()


def test_envoi_en_cours_jamais_differe(tmp_path: Path) -> None:
    segments = video_et_segments(tmp_path, segments=1)
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_envoi=2_500))
    en_vol = next(n for n, d in segments.items() if d.variante == "480p")
    g.tour({en_vol}, forcer=True)
    assert b.ligne(en_vol)["etat"] == "en_attente"
    g.fermer()


# --- Rattrapage -----------------------------------------------------------------------------


def test_rattrapage_apres_la_crise_remet_les_fichiers_gardes(tmp_path: Path) -> None:
    """Sans original (comme la mire), le fichier est gardé et repart tel quel."""
    video_et_segments(tmp_path)
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_envoi=9_000, maintien_s=0.2))
    assert g.tour(set(), forcer=True) == 2
    assert b.etats()["differe"] == 8
    time.sleep(0.25)
    assert g.tour(set(), forcer=True) == 0  # plus que la vidéo en attente : la crise est passée
    time.sleep(0.25)
    g.tour(set(), forcer=True)
    # Rattrapage en pause dès que la file atteint la sortie du palier 1 (30 % de 9 ko) ;
    # 360p d'abord, le plus ancien d'abord.
    repris = [r for r in b._db.execute("SELECT * FROM elements WHERE type = 'segment'"
                                       " AND etat = 'en_attente' ORDER BY numero")]
    assert [(r["variante"], r["numero"]) for r in repris] == [("360p", 0), ("360p", 1),
                                                              ("360p", 2)]
    assert g.jauge() >= 0.3
    assert [(r["variante"], r["numero"]) for r in b.differes()][:2] == [("360p", 3), ("480p", 0)]
    g.fermer()


def test_rattrapage_impossible_compte_perdu(tmp_path: Path) -> None:
    segments = video_et_segments(tmp_path, segments=1)
    deposer_original(tmp_path, 0, 0.0)
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_envoi=2_000))
    g.tour(set(), forcer=True)
    assert b.etats()["differe"] == 2
    for f in (tmp_path / "videos").rglob("orig_*.ts"):
        f.unlink()  # l'original disparaît (disque abîmé, suppression manuelle)
    b.confirmer(next(iter(b.prochains())))  # la vidéo part : la crise est passée
    g.tour(set(), forcer=True)
    g.tour(set(), forcer=True)
    assert b.etats().get("perdu") == 2 and b.pertes()[ORIGINAL_ABSENT] == 2
    assert all((tmp_path / "a-envoyer" / n).exists() for n in segments)  # rien n'est jeté
    g.fermer()


# --- Originaux ------------------------------------------------------------------------------


def test_originaux_proteges_puis_supprimes_les_plus_anciens_d_abord(tmp_path: Path) -> None:
    segments = video_et_segments(tmp_path, segments=2)
    o0 = deposer_original(tmp_path, 0, 0.0, contenu=KO)
    o1 = deposer_original(tmp_path, 1, 6.0, contenu=KO)
    b = Buffer(tmp_path)
    g = Gestion(b, config(plafond_originaux=1_500))  # 2 ko d'originaux, tous protégés
    g.tour(set(), forcer=True)
    assert g.refus and lire_etat(tmp_path)["refus_nouvelles_videos"]
    assert nouvelles_videos_refusees(tmp_path)
    for nom, d in segments.items():
        if d.numero == 0:
            b.confirmer(nom)  # 360p et 480p du segment 0 confirmés : le morceau 0 est libre
    g.tour(set(), forcer=True)
    assert not (tmp_path / o0.fichier).exists() and (tmp_path / o1.fichier).exists()
    assert (tmp_path / "originaux" / o0.nom_fichier()).exists()  # descripteur gardé
    assert not g.refus and not nouvelles_videos_refusees(tmp_path)
    g.fermer()


def test_original_protege_tant_qu_un_segment_est_differe(tmp_path: Path) -> None:
    segments = video_et_segments(tmp_path, segments=1)
    o0 = deposer_original(tmp_path, 0, 0.0, contenu=KO)
    b = Buffer(tmp_path)
    b.inscrire_nouveaux()
    b.inscrire_originaux()
    s360, s480 = sorted(segments)
    b.confirmer(s360)
    b.differer(s480, supprimer_fichier=True)
    assert b.originaux_supprimables() == []  # le 480p devra être refait depuis l'original
    b.reprendre(s480, 1000, "x")
    b.confirmer(s480)
    assert [r["descripteur"] for r in b.originaux_supprimables()] == [o0.nom_fichier()]


def test_decoupeur_refuse_une_nouvelle_video(tmp_path: Path) -> None:
    (tmp_path / ETAT_BUFFER).write_text(json.dumps({"refus_nouvelles_videos": True}))
    d = Decoupeur(ConfigDecoupeur(node="edge-a", flux="cam1", titre="Caméra 1", source="mire",
                                  racine=tmp_path))
    with pytest.raises(VideoRefusee):
        d.ouvrir_video(audio=False)
    assert not list((tmp_path / "videos").iterdir())


# --- Redémarrage ----------------------------------------------------------------------------


def test_redemarrage_garde_les_differes_recuperables(tmp_path: Path) -> None:
    segments = video_et_segments(tmp_path, segments=2)
    deposer_original(tmp_path, 0, 0.0)  # couvre le segment 0 seulement
    b = Buffer(tmp_path)
    b.inscrire_nouveaux()
    b.inscrire_originaux()
    for nom in segments:
        b.differer(nom, supprimer_fichier=True)  # même le segment 1, que rien ne couvre
    b.fermer()
    b = Buffer(tmp_path)
    b.verifier()
    for nom, d in segments.items():
        assert b.ligne(nom)["etat"] == ("differe" if d.numero == 0 else "perdu"), nom
    assert b.pertes()[ORIGINAL_ABSENT] == 2  # 360p et 480p du segment 1 : comptés, pas cachés


def test_migration_du_schema_1(tmp_path: Path) -> None:
    d = deposer(tmp_path, "segment", 3, "360p")
    base = sqlite3.connect(tmp_path / "buffer.sqlite3")
    base.executescript("""
        CREATE TABLE elements (cle TEXT PRIMARY KEY, descripteur TEXT NOT NULL UNIQUE,
            type TEXT, video TEXT, numero INTEGER, variante TEXT, fichier TEXT, octets INTEGER,
            sha256 TEXT, priorite INTEGER NOT NULL, ordre INTEGER NOT NULL,
            flux TEXT NOT NULL DEFAULT 'direct', etat TEXT NOT NULL, raison TEXT,
            essais INTEGER NOT NULL DEFAULT 0, prochain_essai REAL NOT NULL DEFAULT 0,
            derniere_erreur TEXT, produit TEXT, inscrit TEXT NOT NULL, confirme TEXT);
        CREATE TABLE compteurs (nom TEXT PRIMARY KEY, valeur INTEGER NOT NULL);
        PRAGMA user_version=1;""")
    base.execute("INSERT INTO elements (cle, descripteur, type, video, numero, variante,"
                 " fichier, priorite, ordre, etat, inscrit) VALUES (?, ?, 'segment', ?, 3,"
                 " '360p', ?, 2, 3, 'en_attente', 'x')",
                 (d.cle, d.nom_fichier(), d.video, d.fichier))
    base.commit()
    base.close()
    b = Buffer(tmp_path)
    assert b._db.execute("PRAGMA user_version").fetchone()[0] == VERSION_SCHEMA
    r = b.ligne(d.nom_fichier())
    assert (r["etat"], r["debut_s"], r["duree_s"]) == ("en_attente", 18.0, 6.0)
    b.differer(d.nom_fichier(), supprimer_fichier=False)  # le nouvel état est permis


def test_migration_du_schema_2_place_l_audio_avant_le_480p(tmp_path: Path) -> None:
    d480 = deposer(tmp_path, "segment", 0, "480p")
    b = Buffer(tmp_path)
    b.inscrire_nouveaux()
    b._db.execute("UPDATE elements SET priorite = 3")  # ancienne priorité du 480p
    b._db.execute("PRAGMA user_version=2")
    b.fermer()
    b = Buffer(tmp_path)
    assert b._db.execute("PRAGMA user_version").fetchone()[0] == VERSION_SCHEMA == 3
    assert b.ligne(d480.nom_fichier())["priorite"] == 4


# --- Réencodage depuis l'original (ffmpeg) ----------------------------------------------------


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Vidéo de 24 s comme une caméra : H.264 sans images B, image clé toutes les 2 s, AAC."""
    if not FFMPEG:
        pytest.skip("ffmpeg absent")
    fichier = tmp_path_factory.mktemp("source") / "cam1.mp4"
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",  # noqa: S607
         "testsrc2=size=640x480:rate=25:duration=24", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=24", "-c:v", "libx264", "-preset", "ultrafast",
         "-g", "50", "-keyint_min", "50", "-bf", "0", "-c:a", "aac", str(fichier)],
        check=True)
    return fichier


def sonder(fichier: Path) -> dict:
    sortie = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,height:format=duration",  # noqa: S607
         "-of", "json", str(fichier)], capture_output=True, text=True, check=True).stdout
    return json.loads(sortie)


@avec_ffmpeg
def test_refaire_un_segment_depuis_deux_morceaux(tmp_path: Path, source: Path) -> None:
    dossier = tmp_path / "videos" / "v" / "original"
    dossier.mkdir(parents=True)
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-t", "12", "-c", "copy",  # noqa: S607
         "-f", "segment", "-segment_time", "6", "-segment_format", "mpegts",
         str(dossier / "orig_%06d.ts")], check=True)
    morceaux = [(dossier / "orig_000000.ts", 0.0), (dossier / "orig_000001.ts", 6.0)]
    d = Descripteur(type="segment", cle="edge-a/v/0/360p", node="edge-a", video="v", numero=0,
                    variante="360p", reprise=0, fichier="videos/v/360p/seg_000000.ts",
                    octets=1, sha256="0" * 64, debut_s=3.0, duree_s=6.0,
                    produit="2026-12-14T09:01:48.412Z")
    (tmp_path / "videos" / "v" / "360p").mkdir()
    (tmp_path / "a-envoyer").mkdir()
    resultat = refaire(tmp_path, "ffmpeg", d, morceaux)  # 3–9 s : à cheval sur les deux
    assert isinstance(resultat, Refait), resultat
    sonde = sonder(tmp_path / d.fichier)
    assert {s["codec_type"] for s in sonde["streams"]} == {"video", "audio"}
    assert [s["height"] for s in sonde["streams"] if s["codec_type"] == "video"] == [360]
    assert float(sonde["format"]["duration"]) == pytest.approx(6.0, abs=0.2)
    publie = Descripteur.model_validate_json((tmp_path / "a-envoyer" / d.nom_fichier())
                                             .read_bytes())
    assert (publie.octets, publie.sha256) == (resultat.octets, resultat.sha256)
    echec = refaire(tmp_path, "ffmpeg", d, [(tmp_path / "absent.ts", 0.0)])
    assert isinstance(echec, Rate)


# --- Critère de fin : lien plus lent que la production ---------------------------------------


@avec_ffmpeg
def test_lien_plus_lent_que_la_production_paliers_puis_rattrapage(
        tmp_path: Path, source: Path) -> None:
    """Le découpeur produit 24 s de vidéo bien plus vite que le lien ne les envoie (fichier lu
    sans attendre le temps réel, Cloud qui met 0,3 s par requête) : les paliers montent, les
    segments sont différés et leurs fichiers supprimés ; une fois la file vidée, ils sont
    réencodés depuis l'original et envoyés. Aucune perte, aucun segment reçu deux fois."""
    decoupeur = Decoupeur(ConfigDecoupeur(node="edge-a", flux="cam1", titre="Caméra 1",
                                          source=str(source), racine=tmp_path,
                                          temps_reel=False))
    assert decoupeur.executer_reprise() == 0
    produits = {f.name: Descripteur.model_validate_json(f.read_bytes())
                for f in (tmp_path / "a-envoyer").glob("*.json")}
    segments = {n: d for n, d in produits.items() if d.type == "segment"}
    assert len(segments) == 8 and list((tmp_path / "originaux").glob("*.json"))
    plafond = sum(d.octets for d in segments.values()) // 2  # la production dépasse le lien

    paliers_vus: set[int] = set()
    with faux_cloud(FauxCloud(panne_tous_les=0, latence_s=0.3)) as (etat, url):
        e = Envoyeur(ConfigEnvoyeur(
            racine=tmp_path, cloud_url=url, envois_simultanes=1, scrutation_s=0.05, alea=0,
            paliers=ConfigPaliers(plafond_envoi=plafond, maintien_s=1.0, periode_s=0.05)))
        arret = threading.Event()
        fil = threading.Thread(target=e.executer, args=(arret,))
        fil.start()
        try:
            limite = time.monotonic() + 120
            while len(list((tmp_path / "envoye").glob("*.json"))) < len(produits):
                assert time.monotonic() < limite, "pas tout envoyé à temps"
                if (tmp_path / ETAT_BUFFER).exists():
                    paliers_vus.add(lire_etat(tmp_path)["palier"])
                time.sleep(0.05)
        finally:
            arret.set()
            fil.join(timeout=30)
        crees = Counter(p for p, code in etat.journal if code == 201)
    assert {1, 2} & paliers_vus, "paliers jamais activés"
    assert 0 in paliers_vus
    assert len(crees) == len(produits) and max(crees.values()) == 1
    b = Buffer(tmp_path)
    assert b.etats() == {"confirme": len(produits)}
    assert all(n == 0 for n in b.pertes().values())
    refaits = [n for n, d in segments.items() if b.ligne(n)["sha256"] != d.sha256]
    assert refaits, "aucun segment réencodé depuis l'original"
    for n in refaits:  # le fichier envoyé est bien celui refait, décrit par son descripteur
        assert Descripteur.model_validate_json((tmp_path / "envoye" / n).read_bytes()
                                               ).sha256 == b.ligne(n)["sha256"]
    b.fermer()
