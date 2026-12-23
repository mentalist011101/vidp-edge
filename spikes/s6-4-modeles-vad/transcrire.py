"""S6-4 — Transcrit les blocs d'UNE vidéo avec UNE configuration (un processus par appel).

    python transcrire.py --config small_vad --blocs blocs/C1 --sortie resultats/p1/C1/small_vad.json

Réglages communs (README, « Configurations ») : int8, langue choisie entre fr et en puis imposée,
`condition_on_previous_text=False`, sans noms propres, repli de température par défaut. Seuls le
modèle, le faisceau et le VAD changent d'une configuration à l'autre.
"""

from __future__ import annotations

import argparse
import datetime
import json
import platform
import resource
import time
import wave
from importlib.metadata import version
from pathlib import Path

import numpy as np

LANGUES = ("fr", "en")
FILS = 2  # comme un Edge à 2 vCPU et le processus de retranscription du Cloud (S3-0)

# nom → (dépôt Hugging Face, révision épinglée, faisceau, VAD)
MODELES = {
    "tiny": ("Systran/faster-whisper-tiny", "d90ca5fe260221311c53c58e660288d3deb8d356"),
    "base": ("Systran/faster-whisper-base", "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"),
    "small": ("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120"),
    "medium": ("Systran/faster-whisper-medium", "08e178d48790749d25932bbc082711ddcfdfbc4f"),
    "turbo": ("dropbox-dash/faster-whisper-large-v3-turbo",
              "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"),
}
CONFIGURATIONS = {
    # Brouillon de l'Edge (D7) : faisceau 1.
    "tiny_vad": ("tiny", 1, True),
    "base_vad": ("base", 1, True),
    "small_vad": ("small", 1, True),
    "small_sans_vad": ("small", 1, False),
    # Version finale du Cloud (D7, S0-1 ter) : faisceau 5.
    "medium_vad": ("medium", 5, True),
    "turbo_vad": ("turbo", 5, True),
    "turbo_sans_vad": ("turbo", 5, False),
}


def lire_wav(chemin: Path) -> tuple[np.ndarray, float]:
    """WAV 16 kHz mono 16 bits → (échantillons float32, durée en s)."""
    with wave.open(str(chemin), "rb") as f:
        if f.getframerate() != 16000 or f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise SystemExit(f"{chemin.name} : attendu 16 kHz, mono, 16 bits")
        donnees = f.readframes(f.getnframes())
    audio = np.frombuffer(donnees, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, len(audio) / 16000


def secondes_cpu() -> float:
    """Temps CPU (utilisateur + système) de ce processus, tous fils compris."""
    r = resource.getrusage(resource.RUSAGE_SELF)
    return r.ru_utime + r.ru_stime


def processeur() -> str:
    try:
        for ligne in Path("/proc/cpuinfo").read_text().splitlines():
            if ligne.startswith("model name"):
                return ligne.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True, choices=sorted(CONFIGURATIONS))
    p.add_argument("--blocs", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    args = p.parse_args()

    from faster_whisper import WhisperModel

    nom_modele, faisceau, vad = CONFIGURATIONS[args.config]
    depot, revision = MODELES[nom_modele]
    blocs = sorted(args.blocs.glob("bloc_*.wav"))
    if len(blocs) < 3:
        raise SystemExit("au moins 3 blocs attendus (chauffe, mesurés, dernier incomplet)")

    t0 = time.perf_counter()
    modele = WhisperModel(depot, revision=revision, device="cpu", compute_type="int8",
                          cpu_threads=FILS)
    chargement_s = time.perf_counter() - t0

    lignes = []
    for i, bloc in enumerate(blocs):
        audio, duree = lire_wav(bloc)
        debut, cpu0 = time.perf_counter(), secondes_cpu()
        _, _, probas = modele.detect_language(audio, vad_filter=vad)
        p_langue = dict(probas)
        langue = max(LANGUES, key=lambda x: p_langue.get(x, 0.0))
        segments, _ = modele.transcribe(audio, language=langue, beam_size=faisceau,
                                        vad_filter=vad, condition_on_previous_text=False)
        segs = list(segments)  # la transcription a lieu ici (générateur)
        lignes.append({
            "bloc": bloc.name, "indice": i, "duree_s": round(duree, 3),
            "temps_s": round(time.perf_counter() - debut, 3),
            "cpu_s": round(secondes_cpu() - cpu0, 3),
            "langue": langue, "texte": " ".join(s.text.strip() for s in segs),
            "temperatures": [s.temperature for s in segs],
        })
        print(f"{args.config} {bloc.name} : {lignes[-1]['temps_s']:.1f} s, "
              f"{lignes[-1]['cpu_s']:.1f} s CPU ({langue})", flush=True)

    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.sortie.with_suffix(".tmp")
    tmp.write_text(json.dumps({
        "config": args.config, "modele": depot, "revision": revision, "faisceau": faisceau,
        "vad": vad, "fils": FILS, "langues": list(LANGUES), "compute_type": "int8",
        "condition_on_previous_text": False, "chargement_s": round(chargement_s, 3),
        "memoire_max_mo": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "processeur": processeur(), "faster_whisper": version("faster-whisper"),
        "ctranslate2": version("ctranslate2"),
        "mesure_utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="milliseconds"),
        "blocs": lignes,
    }, indent=1, ensure_ascii=False) + "\n")
    tmp.rename(args.sortie)


if __name__ == "__main__":
    main()
