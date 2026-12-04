"""Transcription de diagnostic pour la fiche d'écoute (pas une mesure de la règle).

Usage :
    python ecoute/transcribe_diag.py blocks/C1 ecoute/diag/C1.json

Recolle les blocs de 30 s d'une vidéo, transcrit le tout avec medium, langue française
imposée, faisceau 5, sans VAD, et enregistre les segments horodatés (secondes depuis le
début de la vidéo). C'est le type de transcription qui a servi, avec small, à repérer les
écarts de lecture dans S0-1.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel


def main() -> None:
    blocks, out = Path(sys.argv[1]), Path(sys.argv[2])
    parts = []
    for block in sorted(blocks.glob("block_*.wav")):
        with wave.open(str(block), "rb") as f:
            parts.append(np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16))
    audio = np.concatenate(parts).astype(np.float32) / 32768.0
    model = WhisperModel("medium", device="cpu", compute_type="int8", cpu_threads=2)
    segments, _ = model.transcribe(audio, language="fr", beam_size=5)
    rows = [
        {"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
        for s in segments
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{out} : {len(rows)} segments")


if __name__ == "__main__":
    main()
