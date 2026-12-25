"""Corpus du test de charge (T5, #221) : les sorties d'un vrai Edge en mode EF, enregistrées une
fois, que l'injecteur rejoue en boucle (docs/PROTOCOLE.md, « Test de charge du Cloud à deux
flux », « Contenu »).

Un corpus est un dossier :

    corpus.json        # manifeste : éléments, empreintes, empreinte du corpus
    video.json         # schéma V de la vidéo enregistrée
    360p/seg_000000.ts, 480p/seg_000000.ts, opus/blk_000000.opus, st/blk_000000.json

Il est extrait du buffer d'un Edge qui a tourné en mode EF (`extraire`) : les descripteurs de
`envoye/` et de `a-envoyer/` désignent les fichiers, qui restent dans `videos/<video>/` après
confirmation (D3 : seul le descripteur change de file). On garde les `blocs` premiers blocs
audio complets à partir de `premier_bloc` : pour chacun, ses segments 360p et 480p, son bloc
Opus et son brouillon. Les numéros sont ramenés à 0 et les positions au début du corpus.

Bibliothèque standard seulement : le module tourne aussi sur la VM de l'Edge, où il lit le
volume du buffer (`python3 - … < corpus.py`, voir `experiments/charge/lancer.py`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

SCHEMA = 1
MANIFESTE = "corpus.json"
FILES = ("envoye", "a-envoyer")  # descripteurs des éléments envoyés, puis en attente
VARIANTES = ("360p", "480p")


def sha256(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as f:
        for morceau in iter(lambda: f.read(1 << 20), b""):
            h.update(morceau)
    return h.hexdigest()


def empreinte_corpus(elements: list[dict], video_sha: str) -> str:
    """Empreinte du contenu rejoué : celle de video.json et de chaque élément, dans l'ordre."""
    h = hashlib.sha256(video_sha.encode())
    for e in sorted(elements, key=lambda e: (e["numero"], e["type"], e["variante"])):
        h.update(f"{e['type']}/{e['variante']}/{e['numero']}/{e['sha256']}".encode())
    return h.hexdigest()


def lire_descripteurs(buffer: Path, video: str | None = None) -> tuple[str, list[dict]]:
    """Descripteurs de la vidéo `video` (par défaut : la première, par ordre de nom)."""
    descripteurs = []
    for file in FILES:
        for chemin in sorted((buffer / file).glob("*.json")):
            d = json.loads(chemin.read_text())
            descripteurs.append(d)
    videos = sorted({d["video"] for d in descripteurs if d.get("type") == "video"})
    if video is None:
        if not videos:
            raise ValueError(f"aucune vidéo dans {buffer}")
        video = videos[0]
    elif video not in videos:
        raise ValueError(f"vidéo {video!r} absente de {buffer} (présentes : {videos})")
    return video, [d for d in descripteurs if d["video"] == video]


def extraire(buffer: Path, sortie: Path, blocs: int, video: str | None = None,
             premier_bloc: int = 0) -> dict:
    """Copie `blocs` blocs complets de la vidéo dans `sortie` ; renvoie le manifeste."""
    if blocs < 1:
        raise ValueError("au moins un bloc")
    video, descripteurs = lire_descripteurs(buffer, video)
    meta_d = next(d for d in descripteurs if d["type"] == "video")
    meta = json.loads((buffer / meta_d["fichier"]).read_text())
    if meta.get("traitement", "edge") != "edge" or not meta.get("audio"):
        raise ValueError("il faut une vidéo en traitement « edge » avec audio (mode EF)")
    par_bloc, reste = divmod(meta.get("bloc_audio_s", 30), meta.get("segment_s", 6))
    if reste:
        raise ValueError("la durée d'un bloc n'est pas un multiple de celle d'un segment")
    index = {(d["type"], d.get("variante"), d.get("numero")): d for d in descripteurs}
    choisis = []
    for k in range(premier_bloc, premier_bloc + blocs):
        voulus = [("audio", "opus", k), ("st", "st", k)] + [
            ("segment", v, n) for n in range(k * par_bloc, (k + 1) * par_bloc) for v in VARIANTES]
        manquants = [cle for cle in voulus if cle not in index]
        if manquants:
            raise ValueError(f"bloc {k} incomplet : {manquants[:4]} manquent")
        choisis += [index[cle] for cle in voulus]
    st0 = json.loads((buffer / index[("st", "st", premier_bloc)]["fichier"]).read_text())
    origine = st0["debut_s"]  # position du début du corpus dans la vidéo enregistrée
    if sortie.exists() and any(sortie.iterdir()):
        raise ValueError(f"{sortie} existe et n'est pas vide")
    sortie.mkdir(parents=True, exist_ok=True)
    elements = []
    for d in choisis:
        source = buffer / d["fichier"]
        if d["type"] == "st":
            st = json.loads(source.read_text())
            if st.get("version") != "brouillon":
                raise ValueError(f"{d['cle']} : version {st.get('version')!r}, pas un brouillon")
            debut, duree = st["debut_s"], st["duree_s"]
        else:
            debut, duree = d["debut_s"], d["duree_s"]
        if sha256(source) != d["sha256"]:
            raise ValueError(f"{d['cle']} : empreinte différente de celle du descripteur")
        variante = d["variante"]
        numero = d["numero"] - (premier_bloc * par_bloc if d["type"] == "segment"
                                else premier_bloc)
        prefixe, extension = {"segment": ("seg", ".ts"), "audio": ("blk", ".opus"),
                              "st": ("blk", ".json")}[d["type"]]
        dossier = "opus" if d["type"] == "audio" else variante
        cible = Path(dossier) / f"{prefixe}_{numero:06d}{extension}"
        (sortie / dossier).mkdir(exist_ok=True)
        shutil.copyfile(source, sortie / cible)
        elements.append({"type": d["type"], "variante": variante, "numero": numero,
                         "fichier": str(cible), "octets": source.stat().st_size,
                         "sha256": d["sha256"], "debut_s": round(debut - origine, 3),
                         "duree_s": duree})
    shutil.copyfile(buffer / meta_d["fichier"], sortie / "video.json")
    video_sha = sha256(sortie / "video.json")
    manifeste = {
        "schema": SCHEMA,
        "source": {"node": meta["node"], "video": video, "premier_bloc": premier_bloc},
        "segment_s": meta.get("segment_s", 6), "bloc_audio_s": meta.get("bloc_audio_s", 30),
        "blocs": blocs, "segments": blocs * par_bloc, "duree_s": blocs * meta.get(
            "bloc_audio_s", 30),
        "video": {"fichier": "video.json", "sha256": video_sha},
        "elements": elements,
        "empreinte": empreinte_corpus(elements, video_sha),
    }
    (sortie / MANIFESTE).write_text(json.dumps(manifeste, indent=1, ensure_ascii=False) + "\n")
    return manifeste


def verifier(dossier: Path) -> dict:
    """Relit un corpus et vérifie chaque empreinte ; renvoie le manifeste."""
    manifeste = json.loads((dossier / MANIFESTE).read_text())
    if manifeste.get("schema") != SCHEMA:
        raise ValueError(f"{dossier} : schéma {manifeste.get('schema')!r} inconnu")
    fautifs = [e["fichier"] for e in manifeste["elements"]
               if sha256(dossier / e["fichier"]) != e["sha256"]]
    if sha256(dossier / "video.json") != manifeste["video"]["sha256"]:
        fautifs.append("video.json")
    if fautifs:
        raise ValueError(f"{dossier} : empreinte différente pour {fautifs[:5]}")
    if empreinte_corpus(manifeste["elements"], manifeste["video"]["sha256"]) != manifeste[
            "empreinte"]:
        raise ValueError(f"{dossier} : empreinte du corpus incohérente")
    return manifeste


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extraire un corpus du buffer d'un Edge (T5)")
    parser.add_argument("buffer", type=Path, help="racine du buffer (EDGE_BUFFER_DIR)")
    parser.add_argument("sortie", type=Path)
    parser.add_argument("--blocs", type=int, default=10, help="blocs de 30 s (défaut 10)")
    parser.add_argument("--video", help="identifiant de la vidéo (défaut : la première)")
    parser.add_argument("--premier-bloc", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        m = extraire(args.buffer, args.sortie, args.blocs, args.video, args.premier_bloc)
    except (OSError, ValueError, KeyError) as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 1
    print(json.dumps({"video": m["source"]["video"], "blocs": m["blocs"],
                      "empreinte": m["empreinte"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
