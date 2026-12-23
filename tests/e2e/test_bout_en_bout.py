"""Tests de bout en bout de la tranche minimale (issues #93 et #99, contrat section 11).

Caméra simulée → Edge (découpeur, transcripteur, envoyeur) → Cloud (réception, PostgreSQL,
listes HLS, API de lecture F5), lancés par le Compose de développement. Ce ne sont pas des
mesures : rien n'est chronométré.

Deux scénarios :
- **nominal** (#93), avec un Edge puis avec les deux : segments 360p et 480p, liste HLS lisible
  par ffprobe, sous-titres et API de lecture F5 ;
- **coupure** (#99), livrable du sprint 2 « coupure de 2 min sans perte » : `edge-a` est
  débranché du réseau qui le relie au Cloud pendant 2 min (docker network disconnect, sans tc),
  puis rebranché ; à la fin de la vidéo, tout ce que chaque Edge a produit est au Cloud, sans
  trou, et les compteurs de pertes du buffer valent zéro.

Lancement (Docker, docker compose, ffmpeg et ffprobe requis ; espeak-ng conseillé) :

    VIDP_E2E=1 uv run pytest tests/e2e -v

Variables :
- VIDP_E2E=1 : active les tests (sinon ils sont ignorés, comme dans le job « Style et tests »).
- VIDP_E2E_BUILD=0 : ne reconstruit pas les images (déjà construites sous le nom du projet).
- VIDP_E2E_PROJET : nom du projet Compose (défaut vidp-e2e).
- VIDP_E2E_DELAI_S : attente maximale de chaque vérification (défaut 240 s).
- VIDP_E2E_SOUS_TITRES=0 : ne vérifie pas les sous-titres, pour un réseau qui ne joint pas
  Hugging Face (le modèle du transcripteur est téléchargé à la construction de l'image Edge).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
COMPOSE = RACINE / "docker-compose.dev.yml"
# Réseaux du scénario de coupure : le Cloud n'est joignable des Edge que par le réseau « wan ».
COMPOSE_COUPURE = Path(__file__).with_name("docker-compose.coupure.yml")
ACTIF = os.environ.get("VIDP_E2E") == "1"
PROJET = os.environ.get("VIDP_E2E_PROJET", "vidp-e2e")
CONSTRUIRE = os.environ.get("VIDP_E2E_BUILD", "1") != "0"
DELAI_S = float(os.environ.get("VIDP_E2E_DELAI_S", "240"))
SOUS_TITRES = os.environ.get("VIDP_E2E_SOUS_TITRES", "1") != "0"
CLOUD = "http://127.0.0.1:8001"  # port publié du Cloud dans le Compose de dev
VOIX = shutil.which("espeak-ng") is not None

# Scénario nominal : plus long qu'un bloc audio (30 s), pour qu'au moins un bloc soit transcrit.
DUREE_VIDEO_S = 45
# Scénario de coupure : les premiers segments arrivent (~40 s), 2 min de coupure, puis assez de
# vidéo pour que l'Edge rattrape pendant que la caméra diffuse encore.
COUPURE_S = 120
DUREE_VIDEO_COUPURE_S = 210
TEXTE = (
    "Bonjour, ceci est un essai de bout en bout du pipeline vidéo. "
    "La caméra simulée diffuse cette vidéo, l'Edge la découpe et la transcrit, "
    "puis le Cloud reçoit les segments et les sous-titres. "
)

pytestmark = pytest.mark.skipif(
    not ACTIF, reason="test de bout en bout : VIDP_E2E=1 pour le lancer (Docker requis)"
)


def lancer(commande: list[str], verifier: bool = True,
           **kwargs) -> subprocess.CompletedProcess[str]:
    """Commande sans shell, sortie capturée ; échoue avec la sortie d'erreur lisible."""
    resultat = subprocess.run(  # noqa: S603  (commande construite ici, pas d'entrée externe)
        commande, capture_output=True, text=True, check=False, **kwargs
    )
    if verifier and resultat.returncode != 0:
        raise AssertionError(
            f"échec ({resultat.returncode}) : {' '.join(commande)}\n{resultat.stderr[-4000:]}"
        )
    return resultat


def fabriquer_videos(dossier: Path, duree_s: int) -> Path:
    """cam1.mp4 et cam2.mp4 : mire et voix synthétique, préparées comme une vraie source."""
    brute = dossier / "brute.mp4"
    image = ["-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={duree_s}"]
    if VOIX:
        voix = dossier / "voix.wav"
        lancer(["espeak-ng", "-v", "fr", "-s", "140", "-w", str(voix), TEXTE * 3])
        # Voix répétée jusqu'à la durée de la vidéo : chaque bloc de 30 s contient de la parole.
        son = ["-stream_loop", "-1", "-i", str(voix)]
    else:  # sans synthèse vocale : un son pur, le bloc est quand même transcrit (voix = false)
        son = ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duree_s}"]
    lancer(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *image, *son,
            "-t", str(duree_s), "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(brute)])
    # Même chemin que nos vraies vidéos : conversion en flux de caméra (S1-a).
    lancer([str(RACINE / "camera" / "preparer_source.sh"), str(brute), str(dossier / "cam1.mp4")])
    shutil.copyfile(dossier / "cam1.mp4", dossier / "cam2.mp4")
    brute.unlink()
    return dossier


def dossier_videos(duree_s: int) -> Iterator[Path]:
    """Vidéos dans un dossier lisible par la caméra, qui tourne en utilisateur non-root (D9).

    Pas dans tmp_path : pytest crée ses dossiers en mode 700, la caméra n'y verrait pas les
    vidéos et diffuserait sa mire de repli sans erreur.
    """
    dossier = Path(tempfile.mkdtemp(prefix="vidp-e2e-videos-"))
    try:
        dossier.chmod(0o755)
        fabriquer_videos(dossier, duree_s)
        for fichier in dossier.iterdir():
            fichier.chmod(0o644)
        yield dossier
    finally:
        shutil.rmtree(dossier, ignore_errors=True)


@pytest.fixture(scope="module")
def videos() -> Iterator[Path]:
    yield from dossier_videos(DUREE_VIDEO_S)


@pytest.fixture(scope="module")
def videos_coupure() -> Iterator[Path]:
    yield from dossier_videos(DUREE_VIDEO_COUPURE_S)


def noeud(node: str) -> str:
    """Nom d'Edge du Compose de dev, seul texte inséré dans les requêtes SQL du test."""
    assert node in ("edge-a", "edge-b"), node
    return node


def lire_json(chemin: str) -> object:
    """GET sur le Cloud (port publié), réponse JSON."""
    with urllib.request.urlopen(CLOUD + chemin, timeout=10) as reponse:  # noqa: S310  (http local)
        return json.load(reponse)


# Exécuté dans un conteneur Edge : éléments publiés (un descripteur par élément terminé, nommé
# d'après sa clé node__video__numéro__variante, dans l'une des files du volume) et compteurs de
# pertes du buffer (docs/PROTOCOLE.md : pertes = produits − reçus, comptées par raison, S2-1).
# Les descripteurs plutôt que les fichiers : un segment en cours d'écriture n'est pas produit.
SCRIPT_EDGE = """
import json, pathlib, sqlite3
racine = pathlib.Path("/data/buffer")
sortie = {"videos": {}, "pertes": {}}
for file in ("a-envoyer", "envoye", "a-transcrire", "transcrit"):
    for d in (racine / file).glob("*.json"):
        node, video, numero, variante = d.name[:-5].split("__")
        if numero == "-":
            continue
        faits = sortie["videos"].setdefault(
            video, {"360p": [], "480p": [], "audio": [], "opus": [], "st": []})
        if int(numero) not in faits[variante]:
            faits[variante].append(int(numero))
for faits in sortie["videos"].values():
    for numeros in faits.values():
        numeros.sort()
base = racine / "buffer.sqlite3"
if base.exists():
    c = sqlite3.connect(str(base), timeout=10)
    sortie["pertes"] = dict(c.execute(
        "SELECT nom, valeur FROM compteurs WHERE nom LIKE 'pertes.%'"))
print(json.dumps(sortie))
"""


@dataclass
class Tranche:
    """Un Compose de dev lancé pour un essai, et de quoi interroger le Cloud et les Edge."""

    edges: tuple[str, ...]
    env: dict[str, str] = field(repr=False)
    fichiers: tuple[Path, ...] = (COMPOSE,)
    demarre: float = field(default=0.0)  # instant (monotone) où `up` a rendu la main

    def commande(self, *args: str) -> list[str]:
        fichiers = [x for f in self.fichiers for x in ("-f", str(f))]
        return ["docker", "compose", "-p", PROJET, *fichiers, *args]

    def compose(self, *args: str, verifier: bool = True) -> subprocess.CompletedProcess[str]:
        return lancer(self.commande(*args), verifier=verifier, env=self.env, cwd=RACINE,
                      timeout=1800)

    def sql(self, requete: str) -> list[list[str]]:
        sortie = self.compose("exec", "-T", "postgres", "psql", "-U", "vidp", "-d", "vidp",
                              "-At", "-F", "|", "-c", requete).stdout
        return [ligne.split("|") for ligne in sortie.splitlines() if ligne]

    # Seul texte inséré dans les requêtes : un nom d'Edge vérifié par noeud().
    def video(self, node: str) -> str | None:
        n = noeud(node)
        lignes = self.sql(f"SELECT video FROM videos WHERE node = '{n}' ORDER BY id")  # noqa: S608
        return lignes[0][0] if lignes else None

    def segments(self, node: str) -> dict[str, int]:
        jointure = "segments s JOIN videos v ON v.id = s.video_id"
        n = noeud(node)
        requete = f"SELECT s.variante, count(*) FROM {jointure} WHERE v.node = '{n}'"  # noqa: S608
        return {variante: int(c) for variante, c in self.sql(requete + " GROUP BY s.variante")}

    def sous_titres(self, node: str) -> int:
        jointure = "sous_titres t JOIN videos v ON v.id = t.video_id"
        n = noeud(node)
        lignes = self.sql(f"SELECT count(*) FROM {jointure} WHERE v.node = '{n}'")  # noqa: S608
        return int(lignes[0][0])

    def repliques(self, node: str) -> int:
        """Répliques stockées pour l'Edge, une version par bloc (finale d'abord, comme F5)."""
        n = noeud(node)
        par_bloc = (
            "SELECT DISTINCT ON (t.video_id, t.bloc) jsonb_array_length(t.repliques) AS n "  # noqa: S608
            f"FROM sous_titres t JOIN videos v ON v.id = t.video_id WHERE v.node = '{n}' "
            "ORDER BY t.video_id, t.bloc, (t.version = 'finale') DESC")
        return int(self.sql(f"SELECT coalesce(sum(n), 0) FROM ({par_bloc}) b")[0][0])  # noqa: S608

    def recus(self, node: str) -> dict[str, dict[str, list[int]]]:
        """Ce que le Cloud a reçu de l'Edge : numéros par vidéo et par variante (st et opus
        compris)."""
        n = noeud(node)
        segments = self.sql(
            "SELECT v.video, s.variante, s.numero FROM segments s "  # noqa: S608
            f"JOIN videos v ON v.id = s.video_id WHERE v.node = '{n}'")
        blocs = self.sql(
            "SELECT v.video, 'st', t.bloc FROM sous_titres t "  # noqa: S608
            f"JOIN videos v ON v.id = t.video_id WHERE v.node = '{n}'"
            " AND t.version = 'brouillon'")  # version envoyée par l'Edge
        # Blocs audio Opus (#116, #136) : table `recus` du Cloud (#124), hors listes HLS.
        audio = self.sql(
            "SELECT v.video, r.variante, r.numero FROM recus r "  # noqa: S608
            f"JOIN videos v ON v.id = r.video_id WHERE v.node = '{n}' AND r.variante = 'opus'")
        recus: dict[str, dict[str, list[int]]] = {}
        for video, variante, numero in segments + blocs + audio:
            recus.setdefault(video, {}).setdefault(variante, []).append(int(numero))
        return {v: {k: sorted(n) for k, n in d.items()} for v, d in recus.items()}

    def produits(self, node: str) -> dict:
        """Éléments publiés par l'Edge (descripteurs), et ses compteurs de pertes."""
        sortie = self.compose("exec", "-T", noeud(node), "python", "-c", SCRIPT_EDGE).stdout
        return json.loads(sortie)

    def conteneur(self, service: str) -> str:
        return self.compose("ps", "-q", service).stdout.strip()


def attendre(condition: Callable[[], bool], quoi: str, delai_s: float = DELAI_S) -> None:
    """Interroge jusqu'à ce que la condition soit vraie, ou échoue après delai_s."""
    limite = time.monotonic() + delai_s
    while time.monotonic() < limite:
        if condition():
            return
        time.sleep(3)
    raise AssertionError(f"au bout de {delai_s:.0f} s : {quoi}")


def demarrer(edges: tuple[str, ...], videos: Path,
             fichiers: tuple[Path, ...] = (COMPOSE,)) -> Iterator[Tranche]:
    """Compose neuf (caméra en lecture unique), arrêté et vidé à la fin."""
    # Caméra sans boucle, déclarée comme telle aux Edge : la vidéo se termine (PUT …/fin, #169).
    env = {**os.environ, "CAMERA_VIDEOS_DIR": str(videos), "CAMERA_BOUCLE": "0",
           "EDGE_SOURCE_FINIE": "true"}
    t = Tranche(edges=edges, env=env, fichiers=fichiers)
    t.compose("down", "-v", "--remove-orphans")
    construction = ["--build"] if CONSTRUIRE else ["--no-build"]
    try:
        t.compose("up", "-d", *construction, "--wait", "--wait-timeout", "300",
                  "postgres", "cloud", "camera", *t.edges)
        t.demarre = time.monotonic()
        # La caméra lit nos vidéos (sinon elle diffuse sa mire de repli sans échouer).
        lancer(["docker", "exec", t.conteneur("camera"), "test", "-r", "/videos/cam1.mp4"])
        yield t
    finally:
        journaux = t.compose("logs", "--no-color", verifier=False).stdout.splitlines()
        transcripteur = [ligne for ligne in journaux if "edge.transcripteur" in ligne]
        # Affiché par pytest si un test de l'essai échoue.
        print("\n".join(transcripteur[-200:]), "\n".join(journaux[-80:]), sep="\n")
        t.compose("down", "-v", "--remove-orphans")


@pytest.fixture(scope="module", params=[("edge-a",), ("edge-a", "edge-b")],
                ids=["un-edge", "deux-edge"])
def tranche(request: pytest.FixtureRequest, videos: Path) -> Iterator[Tranche]:
    yield from demarrer(request.param, videos)


# --- Scénario nominal (#93) -------------------------------------------------------------


def test_segments_360p_et_480p_arrivent(tranche: Tranche) -> None:
    for node in tranche.edges:
        attendre(lambda node=node: all(tranche.segments(node).get(v, 0) >= 1
                                       for v in ("360p", "480p")),
                 f"segments 360p et 480p de {node} au Cloud : {tranche.segments(node)}")


def test_liste_hls_lisible(tranche: Tranche) -> None:
    for node in tranche.edges:
        attendre(lambda node=node: tranche.video(node) is not None, f"vidéo de {node} connue")
        attendre(lambda node=node: tranche.segments(node).get("480p", 0) >= 1,
                 f"premier segment 480p de {node}")
        url = f"{CLOUD}/media/{node}/{tranche.video(node)}/maitre.m3u8"
        # ffprobe ouvre la liste maîtresse, puis chaque variante et son premier segment.
        sortie = lancer(["ffprobe", "-v", "error", "-select_streams", "v",
                         "-show_entries", "stream=height", "-of", "csv=p=0", url],
                        timeout=60).stdout
        hauteurs = {int(h) for h in sortie.split() if h.strip().isdigit()}
        assert {360, 480} <= hauteurs, f"{url} : hauteurs lues {sorted(hauteurs)}"


def test_sous_titre_arrive(tranche: Tranche) -> None:
    if not SOUS_TITRES:
        pytest.skip("VIDP_E2E_SOUS_TITRES=0 : sous-titres non vérifiés")
    for node in tranche.edges:
        attendre(lambda node=node: tranche.sous_titres(node) >= 1,
                 f"au moins un sous-titre de {node} au Cloud")


def test_api_de_lecture(tranche: Tranche) -> None:
    """F5 (docs/INTERFACES.md, section 8) : liste, détail, liste HLS et transcription."""
    for node in tranche.edges:
        attendre(lambda node=node: tranche.segments(node).get("480p", 0) >= 1,
                 f"premier segment 480p de {node}")
        video = tranche.video(node)
        ident = f"{node}/{video}"
        liste = lire_json("/api/v1/videos")
        resume = next((v for v in liste if v["id"] == ident), None)
        assert resume is not None, f"{ident} absente de GET /api/v1/videos : {liste}"
        assert resume["site"] == node and resume["titre"], resume
        assert resume["etat"] in ("en_cours", "traitee"), resume

        detail = lire_json(f"/api/v1/videos/{ident}")
        assert detail["hls"] == f"/media/{ident}/maitre.m3u8", detail["hls"]
        with urllib.request.urlopen(CLOUD + detail["hls"], timeout=10) as reponse:  # noqa: S310
            assert reponse.read().startswith(b"#EXTM3U")

        if SOUS_TITRES:  # la transcription rend toutes les répliques reçues, ni plus ni moins
            attendre(lambda node=node: tranche.sous_titres(node) >= 1,
                     f"au moins un sous-titre de {node} au Cloud")

            def transcription(ident: str = ident) -> list[dict]:
                return lire_json(f"/api/v1/videos/{ident}")["transcription"]

            attendre(lambda node=node: len(transcription()) == tranche.repliques(node),
                     f"transcription de {ident} : {len(transcription())} répliques dans F5, "
                     f"{tranche.repliques(node)} dans la base")
            for replique in transcription():
                assert {"t", "fin", "texte", "langue", "version"} <= set(replique), replique


def test_video_traitee_et_listes_hls_fermees(tranche: Tranche) -> None:
    """#169 : la caméra s'arrête, l'Edge envoie la fin ; la vidéo passe à « traitee » et chaque
    liste HLS reçoit sa marque de fin (#EXT-X-ENDLIST)."""
    for node in tranche.edges:
        attendre(lambda node=node: tranche.video(node) is not None, f"vidéo de {node} connue")
        ident = f"{node}/{tranche.video(node)}"

        def etat(ident: str = ident) -> str:
            return lire_json(f"/api/v1/videos/{ident}")["etat"]

        attendre(lambda etat=etat: etat() == "traitee", f"{ident} « traitee » (état : {etat()})",
                 delai_s=DELAI_S + DUREE_VIDEO_S)
        requete = f"SELECT fin_dernier_segment FROM videos WHERE node = '{noeud(node)}'"  # noqa: S608
        dernier = tranche.sql(requete)[0][0]
        assert int(dernier) + 1 == tranche.segments(node)["480p"]
        for variante in ("360p", "480p"):
            url = f"{CLOUD}/media/{ident}/{variante}/index.m3u8"
            with urllib.request.urlopen(url, timeout=10) as reponse:  # noqa: S310
                assert b"#EXT-X-ENDLIST" in reponse.read(), url


# --- Scénario de coupure (#99, livrable du sprint 2) --------------------------------------


@pytest.fixture(scope="module")
def coupure(videos_coupure: Path) -> Iterator[Tranche]:
    yield from demarrer(("edge-a", "edge-b"), videos_coupure, (COMPOSE, COMPOSE_COUPURE))


def total(recus: dict[str, dict[str, list[int]]], variante: str) -> int:
    return sum(len(d.get(variante, [])) for d in recus.values())


def produits_totaux(produits: dict, variante: str) -> int:
    return sum(len(d[variante]) for d in produits["videos"].values())


def ecarts(t: Tranche, node: str) -> list[str]:
    """Différences entre ce que l'Edge a publié et ce que le Cloud a reçu (vide = rien perdu).

    Un bloc audio pas encore transcrit n'est pas un sous-titre produit : la transcription peut
    prendre du retard (D7, file d'attente) sans que ce soit une perte du lien.
    L'audio Opus (actif par défaut, #136) suit la même règle que les segments ; de plus, chaque
    bloc audio découpé doit avoir été encodé en Opus.
    """
    produits, recus = t.produits(node), t.recus(node)
    variantes = ("360p", "480p", "opus", "st") if SOUS_TITRES else ("360p", "480p", "opus")
    differences = []
    for video, faits in produits["videos"].items():
        if non_encodes := sorted(set(faits["audio"]) - set(faits["opus"])):
            differences.append(f"{node}/{video}/audio : {non_encodes} pas encodés en Opus")
        for variante in variantes:
            manquants = sorted(set(faits[variante]) - set(recus.get(video, {}).get(variante, [])))
            if manquants:
                differences.append(f"{node}/{video}/{variante} : {manquants} pas au Cloud")
    return differences


def test_coupure_de_2_min_sans_perte(coupure: Tranche) -> None:
    t = coupure
    wan = f"{PROJET}_wan"
    attendre(lambda: t.segments("edge-a").get("480p", 0) >= 2,
             "premiers segments 480p de edge-a au Cloud avant la coupure")

    # Coupure : edge-a débranché du réseau qui le relie au Cloud ; il garde la caméra.
    edge_a = t.conteneur("edge-a")
    lancer(["docker", "network", "disconnect", wan, edge_a])
    debut = time.monotonic()
    try:
        # Coupure vérifiée (comme le ping du banc k3s) : le Cloud est injoignable depuis edge-a.
        essai = t.compose("exec", "-T", "edge-a", "python", "-c",
                          "import socket; socket.create_connection(('cloud', 8000), 3)",
                          verifier=False)
        assert essai.returncode != 0, "coupure non effective : edge-a joint encore le Cloud"

        # Les envois en cours au moment de la coupure ont le temps d'échouer (délai de 10 s).
        time.sleep(15)
        recus_a = total(t.recus("edge-a"), "480p")
        produits_a = produits_totaux(t.produits("edge-a"), "480p")
        recus_b = total(t.recus("edge-b"), "480p")
        time.sleep(max(0.0, COUPURE_S - (time.monotonic() - debut)))

        assert total(t.recus("edge-a"), "480p") == recus_a, "des segments d'edge-a sont " \
            "arrivés au Cloud pendant la coupure"
        assert produits_totaux(t.produits("edge-a"), "480p") >= produits_a + 10, \
            "edge-a a cessé de produire pendant la coupure"
        assert total(t.recus("edge-b"), "480p") >= recus_b + 10, \
            "edge-b, non coupé, a cessé d'envoyer pendant la coupure d'edge-a"
    finally:
        lancer(["docker", "network", "connect", wan, edge_a])

    # Fin de la vidéo (caméra en lecture unique), puis l'Edge rattrape tout ce qui reste.
    fin_video = t.demarre + DUREE_VIDEO_COUPURE_S + 20  # + délai de silence de la source (10 s)
    time.sleep(max(0.0, fin_video - time.monotonic()))
    for node in t.edges:
        attendre(lambda node=node: not ecarts(t, node),
                 f"{node} : tout ce qui est produit arrive au Cloud ; écarts : "
                 f"{ecarts(t, node)}")

    for node in t.edges:
        produits = t.produits(node)
        # Production sans trou sur l'Edge : numéros continus depuis 0 (contrat, section 3).
        for video, faits in produits["videos"].items():
            for variante in ("360p", "480p"):
                assert faits[variante] == list(range(len(faits[variante]))), \
                    f"{node}/{video}/{variante} : numéros non continus {faits[variante]}"
            assert faits["360p"] == faits["480p"], f"{node}/{video} : 360p et 480p diffèrent"
        assert produits_totaux(produits, "480p") >= DUREE_VIDEO_COUPURE_S // 6 // 2, \
            f"{node} : trop peu de segments produits pour une vidéo de {DUREE_VIDEO_COUPURE_S} s"
        # Pertes comptées par le buffer de l'Edge (fichier absent, empreinte, refus…) : zéro.
        assert not any(produits["pertes"].values()), f"{node} : pertes {produits['pertes']}"
