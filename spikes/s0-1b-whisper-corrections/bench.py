"""S0-1 bis — Mesure UNE configuration corrigée de faster-whisper sur CPU.

Usage :
    python bench.py --name small_beam1 --model small --beam 1 --hotwords on \
        --blocks blocks/C1 --out results/C1

Réglages communs (README.md) : langue choisie parmi {fr, en} avec detect_language puis
imposée ; vad_filter=True ; condition_on_previous_text=False ; noms propres en hotwords.
Chaque configuration tourne dans son propre processus (mémoire maximale isolée).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import platform
import resource
import time
import wave
from importlib.metadata import version
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

ALLOWED_LANGUAGES = ("fr", "en")
HOTWORDS = "Yaoundé, Douala, Bafoussam, ENSPY, VidP-Edge"


def load_wav(path: Path) -> tuple[np.ndarray, float]:
    """Lit un WAV 16 kHz mono 16 bits et renvoie (échantillons float32, durée en s)."""
    with wave.open(str(path), "rb") as f:
        if f.getframerate() != 16000 or f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise SystemExit(f"{path.name} : attendu 16 kHz, mono, 16 bits")
        frames = f.readframes(f.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, len(audio) / 16000


def cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def cpu_seconds() -> float:
    """Temps CPU (utilisateur + système) consommé par ce processus jusqu'ici."""
    r = resource.getrusage(resource.RUSAGE_SELF)
    return r.ru_utime + r.ru_stime


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True, help="nom de la configuration")
    parser.add_argument("--model", required=True, help="base, small, ou dossier CTranslate2")
    parser.add_argument("--beam", type=int, required=True)
    parser.add_argument("--hotwords", choices=["on", "off"], required=True)
    parser.add_argument("--blocks", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--revision", default=None, help="révision (commit) du dépôt du modèle")
    parser.add_argument(
        "--temperature",
        choices=["default", "0"],
        default="default",
        help="default : 0 puis 0,2… 1,0 en cas d'échec ; 0 : jamais de nouvelle tentative",
    )
    parser.add_argument(
        "--threads", type=int, default=os.cpu_count() or 1, help="fils CPU de Whisper"
    )
    args = parser.parse_args()

    blocks = sorted(args.blocks.glob("block_*.wav"))
    if len(blocks) < 2:
        raise SystemExit("Il faut au moins 2 blocs (le premier sert de chauffe).")
    hotwords = HOTWORDS if args.hotwords == "on" else None

    threads = args.threads
    t0 = time.perf_counter()
    model = WhisperModel(
        args.model,
        device="cpu",
        compute_type="int8",
        cpu_threads=threads,
        revision=args.revision,
    )
    temperature_kw = {} if args.temperature == "default" else {"temperature": 0.0}
    load_s = time.perf_counter() - t0

    rows, texts = [], []
    for i, block in enumerate(blocks):
        audio, duration = load_wav(block)
        start, cpu0 = time.perf_counter(), cpu_seconds()
        # 1. Langue : probabilités de toutes les langues, puis la meilleure entre fr et en.
        free_lang, free_prob, all_probs = model.detect_language(audio, vad_filter=True)
        probs = dict(all_probs)
        language = max(ALLOWED_LANGUAGES, key=lambda lang: probs.get(lang, 0.0))
        # 2. Transcription avec la langue imposée.
        segments, _ = model.transcribe(
            audio,
            language=language,
            beam_size=args.beam,
            vad_filter=True,
            condition_on_previous_text=False,
            hotwords=hotwords,
            **temperature_kw,
        )
        segs = list(segments)  # générateur : la transcription a lieu ici
        elapsed, cpu = time.perf_counter() - start, cpu_seconds() - cpu0
        text = " ".join(s.text.strip() for s in segs)
        avg_logprob = sum(s.avg_logprob for s in segs) / len(segs) if segs else None
        rows.append(
            {
                "block": block.name,
                "warmup": i == 0,  # chauffe, exclue des statistiques
                "duration_s": round(duration, 3),
                "elapsed_s": round(elapsed, 3),
                "cpu_s": round(cpu, 3),
                "ratio": round(elapsed / duration, 3),
                "language": language,
                "p_fr": round(probs.get("fr", 0.0), 3),
                "p_en": round(probs.get("en", 0.0), 3),
                "free_language": free_lang,
                "free_language_prob": round(free_prob, 3),
                "avg_logprob": round(avg_logprob, 3) if avg_logprob is not None else None,
                "text": text,
                # détail par segment : température finalement utilisée (> 0 = nouvelle
                # tentative après un échec), taux de compression, probabilité moyenne
                "segments": [
                    {
                        "start": round(seg.start, 2),
                        "end": round(seg.end, 2),
                        "temperature": seg.temperature,
                        "compression_ratio": round(seg.compression_ratio, 3),
                        "avg_logprob": round(seg.avg_logprob, 3),
                        "no_speech_prob": round(seg.no_speech_prob, 3),
                    }
                    for seg in segs
                ],
            }
        )
        texts.append(text)
        print(
            f"{block.name}: {elapsed:5.1f} s pour {duration:4.1f} s ({language}, libre {free_lang})"
        )

    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    args.out.mkdir(parents=True, exist_ok=True)
    result = {
        "config": args.name,
        "model": args.model,
        "beam": args.beam,
        "hotwords": hotwords,
        "revision": args.revision,
        "temperature": args.temperature,
        "settings": {
            "allowed_languages": list(ALLOWED_LANGUAGES),
            "vad_filter": True,
            "condition_on_previous_text": False,
            "compute_type": "int8",
        },
        "threads": threads,
        "cpu": cpu_model(),
        "git_commit": os.environ.get("GIT_COMMIT", "unknown"),
        "measured_at_utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="milliseconds"),
        "faster_whisper": version("faster-whisper"),
        "ctranslate2": version("ctranslate2"),
        "load_s": round(load_s, 2),
        "peak_mem_mb": round(peak_mb),
        "blocks": rows,
        "transcript": " ".join(texts),
    }
    (args.out / f"{args.name}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n{args.name} : mémoire max {peak_mb:.0f} Mo, chargement {load_s:.1f} s")


if __name__ == "__main__":
    main()
