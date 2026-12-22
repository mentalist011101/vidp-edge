"""Processus de retranscription de la mesure S3-0 (README.md) : réglages de S0-1 ter.

Charge large-v3-turbo (int8, 2 fils), puis retranscrit TOURS fois les blocs de /blocs : langue
choisie entre fr et en avec detect_language, faisceau 5, VAD, condition_on_previous_text=False.
Une ligne JSON par bloc sur la sortie standard ; « fin » quand tous les blocs sont faits.
"""

from __future__ import annotations

import json
import os
import resource
import time
import wave
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

MODELE = os.environ.get("RETRANSCRIPTION_MODELE", "/opt/whisper/large-v3-turbo")
BLOCS = Path(os.environ.get("RETRANSCRIPTION_BLOCS", "/blocs"))
TOURS = int(os.environ.get("RETRANSCRIPTION_TOURS", "2"))
FILS = int(os.environ.get("RETRANSCRIPTION_FILS", "2"))
LANGUES = ("fr", "en")


def lire_wav(chemin: Path) -> np.ndarray:
    with wave.open(str(chemin)) as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            raise SystemExit(f"{chemin} : WAV 16 kHz mono 16 bits attendu")
        brut = f.readframes(f.getnframes())
    return np.frombuffer(brut, dtype=np.int16).astype(np.float32) / 32768.0


def rss_max_mo() -> int:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)


def journal(**champs: object) -> None:
    maintenant = time.time()
    horodatage = (time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(maintenant))
                  + f".{int(maintenant * 1000) % 1000:03d}Z")
    print(json.dumps({"ts": horodatage, **champs}), flush=True)


def main() -> None:
    debut = time.perf_counter()
    modele = WhisperModel(MODELE, device="cpu", compute_type="int8", cpu_threads=FILS)
    journal(etape="modele_charge", charge_s=round(time.perf_counter() - debut, 1),
            rss_max_mo=rss_max_mo())
    blocs = sorted(BLOCS.glob("blk_*.wav"))
    faits = 0
    for tour in range(TOURS):
        for bloc in blocs:
            audio = lire_wav(bloc)
            t0 = time.perf_counter()
            _, _, probas = modele.detect_language(audio, vad_filter=True)
            par_langue = dict(probas)
            langue = max(LANGUES, key=lambda code: par_langue.get(code, 0.0))
            segments, _ = modele.transcribe(audio, language=langue, beam_size=5, vad_filter=True,
                                            condition_on_previous_text=False)
            textes = [s.text.strip() for s in segments]  # générateur : le calcul a lieu ici
            faits += 1
            journal(etape="bloc", tour=tour, bloc=bloc.name,
                    calcul_s=round(time.perf_counter() - t0, 2),
                    langue=langue, segments=len(textes), caracteres=sum(map(len, textes)),
                    rss_max_mo=rss_max_mo())
    journal(etape="fin", blocs=faits, attendus=TOURS * len(blocs), rss_max_mo=rss_max_mo())


if __name__ == "__main__":
    main()
