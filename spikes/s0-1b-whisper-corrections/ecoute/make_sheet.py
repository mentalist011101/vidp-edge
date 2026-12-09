"""Génère les fiches d'écoute à partir de ecoute/passages.tsv.

Usage :
    python ecoute/make_sheet.py              # FICHE.md : fiche complète (pas pour le binôme)
    python ecoute/make_sheet.py --blind      # FICHE-aveugle.md : la seule fiche du binôme
    python ecoute/make_sheet.py --write-tsv  # crée ecoute.tsv (refuse d'écraser des réponses)

`passages.tsv` (interne) : id, vidéo, statut, extrait de la référence actuelle, même portion
dans le texte écrit d'origine. L'heure de chaque passage dans la vidéo vient de la
transcription medium, langue française imposée (ecoute/diag/<vidéo>.json). Le rapprochement
est approximatif (fenêtre de mots la plus ressemblante) : l'heure sert à retrouver le
passage (± 5 s), pas à le mesurer.

La fiche à l'aveugle ne montre que l'heure et le texte écrit d'origine : ni la référence
actuelle, ni le statut, ni les transcriptions des modèles.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parent
SMALL_CONFIG = "small_beam5"
MIN_SCORE = 0.5  # en dessous : passage absent de la transcription
BLOCK_S = 30.0
CONTEXT_WORDS = 4  # mots de la référence ajoutés autour d'un extrait pour le retrouver
VIDEOS = ("C1", "C6", "C9")
TSV_FIELDS = ["id", "video", "heure", "texte_ecrit", "entendu"]


def words(text: str) -> list[str]:
    return re.findall(r"[\w'’-]+", text)


def key(word: str) -> str:
    return re.sub(r"[^\w]", "", word.lower())


def best_window(target: list[str], hyp: list[str]) -> tuple[int, int, float]:
    """Indices [début, fin) de la fenêtre de `hyp` la plus proche de `target`."""
    tk = [key(w) for w in target]
    hk = [key(w) for w in hyp]
    best = (0, 0, 0.0)
    n = len(tk)
    for size in range(max(1, n - 3), n + 4):
        for i in range(0, max(1, len(hk) - size + 1)):
            score = difflib.SequenceMatcher(None, tk, hk[i : i + size]).ratio()
            if score > best[2]:
                best = (i, i + size, score)
    return best


def search_target(reference: str, passage: str) -> list[str]:
    """L'extrait et quelques mots de la référence autour : un extrait court seul est ambigu."""
    i = reference.index(passage)
    before = words(reference[:i])[-CONTEXT_WORDS:]
    after = words(reference[i + len(passage) :])[:CONTEXT_WORDS]
    return before + words(passage) + after


def mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def locate(rows: list[dict]) -> dict[str, dict[str, str]]:
    """Pour chaque passage : heure, extrait medium, extrait small."""
    found: dict[str, dict[str, str]] = {}
    for video in VIDEOS:
        segs = json.loads((HERE / "diag" / f"{video}.json").read_text(encoding="utf-8"))
        med_words: list[str] = []
        med_time: list[float] = []
        for seg in segs:
            for w in words(seg["text"]):
                med_words.append(w)
                med_time.append(seg["start"])
        reference = (SPIKE / "references" / f"{video}.txt").read_text(encoding="utf-8")
        small = json.loads(
            (SPIKE / "results" / video / f"{SMALL_CONFIG}.json").read_text(encoding="utf-8")
        )
        for r in (r for r in rows if r["video"] == video):
            target = search_target(reference, r["reference"])
            a, b, _ = best_window(target, med_words)
            # small : on ne cherche que dans les blocs autour de l'heure trouvée dans medium
            b0 = int(med_time[a] // BLOCK_S)
            near = small["blocks"][max(0, b0 - 1) : b0 + 2]
            small_words = words(" ".join(blk["text"] for blk in near))
            sa, sb, score = best_window(target, small_words)
            found[r["id"]] = {
                "heure": mmss(med_time[a]),
                "medium": " ".join(med_words[a:b]),
                "small": " ".join(small_words[sa:sb])
                if score >= MIN_SCORE
                else "(absent de la transcription small)",
            }
    return found


def full_sheet(rows: list[dict], found: dict) -> list[str]:
    out = [
        "# Fiche d'écoute complète — NE PAS OUVRIR AVANT D'AVOIR FINI L'ÉCOUTE",
        "",
        "Cette fiche montre les références actuelles et ce que les modèles ont transcrit. "
        "Elle sert à l'analyse, après l'écoute. Le binôme utilise seulement "
        "[`FICHE-aveugle.md`](FICHE-aveugle.md) et `ecoute.tsv`.",
        "",
        "Statut : **corrigé** = la référence s'écarte déjà du texte écrit (correction faite "
        "sans écoute) ; **laissé** = la référence suit le texte écrit, mais les modèles "
        "entendent autre chose.",
        "",
    ]
    for video in VIDEOS:
        out += [
            f"## {video}",
            "",
            "| id | Heure | Statut | Référence actuelle | Texte écrit d'origine "
            "| medium (fr imposé) | small, faisceau 5 (S0-1 bis) |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in (r for r in rows if r["video"] == video):
            f = found[r["id"]]
            out.append(
                f"| {r['id']} | {f['heure']} | {r['statut']} | {r['reference']} "
                f"| {r['texte_ecrit']} | {f['medium']} | {f['small']} |"
            )
        out.append("")
    return out


def blind_sheet(rows: list[dict], found: dict) -> list[str]:
    out = [
        "# Fiche d'écoute à l'aveugle — références de WER",
        "",
        "**But** : noter ce qui a vraiment été dit dans quelques passages des vidéos de test. "
        "Ces notes deviennent la référence du WER (taux d'erreur sur les mots).",
        "",
        "**N'ouvre pas** `FICHE.md`, `passages.tsv`, `references/` ni `results/` avant d'avoir "
        "fini : ils montrent ce que nous avons supposé et ce que les modèles ont entendu, et "
        "cela influencerait ton écoute.",
        "",
        "**Marche à suivre**",
        "1. Ouvre la vidéo dans le dossier Drive des vidéos de test (lien dans "
        "`donnees/videos/`). Vérifie son SHA-256 si tu l'as téléchargée.",
        "2. Va à l'heure indiquée. Elle est approximative (± 5 s) : écoute un peu avant.",
        "3. Écoute la phrase, deux fois si besoin. Le texte écrit d'origine sert seulement à "
        "repérer **de quel mot à quel mot** noter : ce qui a été dit peut être différent.",
        "4. Dans `ecoute.tsv`, colonne `entendu`, ligne du même `id` : écris ce que tu "
        "entends **pour cette portion seulement**, mot pour mot, hésitations et reprises "
        "comprises (par exemple « on retrouve, on relève »), nombres en lettres. "
        "**Remplis toutes les lignes**, même si tu entends exactement le texte écrit "
        "(recopie-le alors). Écris `?` si c'est inaudible.",
        "5. Ne modifie aucune autre colonne. Pousse `ecoute.tsv` sur la branche, ou envoie-le "
        "à Luciano.",
        "",
    ]
    for video in VIDEOS:
        out += [
            f"## {video}",
            "",
            "| id | Heure dans la vidéo | Texte écrit d'origine (portion à noter) |",
            "|---|---|---|",
        ]
        for r in (r for r in rows if r["video"] == video):
            out.append(f"| {r['id']} | {found[r['id']]['heure']} | {r['texte_ecrit']} |")
        out.append("")
    return out


def write_tsv(rows: list[dict], found: dict) -> None:
    path = HERE / "ecoute.tsv"
    if path.exists():
        with path.open(encoding="utf-8") as f:
            if any((r.get("entendu") or "").strip() for r in csv.DictReader(f, delimiter="\t")):
                raise SystemExit("ecoute.tsv contient déjà des réponses : refus de l'écraser.")
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TSV_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(
                {
                    "id": r["id"],
                    "video": r["video"],
                    "heure": found[r["id"]]["heure"],
                    "texte_ecrit": r["texte_ecrit"],
                    "entendu": "",
                }
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--blind", action="store_true", help="écrire FICHE-aveugle.md")
    parser.add_argument("--write-tsv", action="store_true", help="créer ecoute.tsv")
    args = parser.parse_args()

    with (HERE / "passages.tsv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    found = locate(rows)
    if args.write_tsv:
        write_tsv(rows, found)
        print(f"{HERE / 'ecoute.tsv'} : {len(rows)} lignes")
    name, lines = (
        ("FICHE-aveugle.md", blind_sheet(rows, found))
        if args.blind
        else ("FICHE.md", full_sheet(rows, found))
    )
    (HERE / name).write_text("\n".join(lines), encoding="utf-8")
    print(f"{HERE / name} : {len(rows)} passages")


if __name__ == "__main__":
    main()
