### C1

| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | WER | WER sans conversion des nombres | Mémoire max | Verdict |
|---|---|---|---|---|---|---|---|---|
| base_beam1 | 6 | 0.17 | 0.89 | 1.11 | 40.2% | 42.8% | 617 Mo | non retenu |
| base_beam5 | 6 | 0.20 | 0.22 | 0.23 | 39.6% | 42.8% | 473 Mo | non retenu |
| small_beam1 | 6 | 0.46 | 4.85 | 5.51 | 40.8% | 44.6% | 1342 Mo | non retenu |
| small_beam5 | 6 | 0.56 | 5.64 | 5.64 | 38.5% | 42.4% | 1353 Mo | non retenu |

### C6 (robustesse, hors décision)

| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | WER | WER sans conversion des nombres | Mémoire max | Verdict |
|---|---|---|---|---|---|---|---|---|
| base_beam1 | 6 | 0.15 | 0.46 | 0.53 | 42.0% | 43.8% | 480 Mo | — |
| base_beam5 | 6 | 0.18 | 0.40 | 0.47 | 34.0% | 36.9% | 483 Mo | — |
| small_beam1 | 6 | 0.44 | 4.84 | 6.29 | 37.1% | 40.5% | 1250 Mo | — |
| small_beam5 | 6 | 0.60 | 2.78 | 3.50 | 31.0% | 34.4% | 1209 Mo | — |

### C9 (robustesse, hors décision)

| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | WER | WER sans conversion des nombres | Mémoire max | Verdict |
|---|---|---|---|---|---|---|---|---|
| base_beam1 | 6 | 0.22 | 0.46 | 0.49 | 62.2% | 65.0% | 538 Mo | — |
| base_beam5 | 6 | 0.20 | 0.36 | 0.39 | 53.5% | 55.7% | 480 Mo | — |
| small_beam1 | 6 | 0.46 | 4.59 | 5.95 | 35.4% | 38.8% | 1236 Mo | — |
| small_beam5 | 6 | 0.57 | 2.19 | 2.72 | 35.2% | 37.8% | 1289 Mo | — |

Règle : p95 temps/durée ≤ 0.5 et WER ≤ 20%, sur C1. Chauffe (premier bloc) et blocs de moins de 29 s exclus des temps. WER : minuscules, ponctuation retirée, nombres écrits en lettres.

## Langue détectée par bloc

### C1

| Configuration | Langue détectée par bloc (probabilité) |
|---|---|
| base_beam1 | fr (0.92) fr (0.99) fr (0.99) fr (0.98) fr (0.99) fr (0.42) yo (0.36) en (0.69) |
| base_beam5 | fr (0.92) fr (0.99) fr (0.99) fr (0.98) fr (0.99) fr (0.42) yo (0.36) en (0.69) |
| small_beam1 | fr (0.67) fr (0.73) fr (0.93) fr (0.89) fr (0.94) yo (0.47) yo (0.91) en (0.72) |
| small_beam5 | fr (0.67) fr (0.73) fr (0.93) fr (0.89) fr (0.94) yo (0.47) yo (0.91) en (0.72) |

### C6

| Configuration | Langue détectée par bloc (probabilité) |
|---|---|
| base_beam1 | fr (0.80) fr (0.91) fr (0.96) fr (0.95) fr (0.81) fr (0.90) yo (0.63) yo (0.28) |
| base_beam5 | fr (0.80) fr (0.91) fr (0.96) fr (0.95) fr (0.81) fr (0.90) yo (0.63) yo (0.28) |
| small_beam1 | fr (0.59) fr (0.59) fr (0.86) fr (0.95) fr (0.72) fr (0.66) yo (0.81) yo (0.35) |
| small_beam5 | fr (0.59) fr (0.59) fr (0.86) fr (0.95) fr (0.72) fr (0.66) yo (0.81) yo (0.35) |

### C9

| Configuration | Langue détectée par bloc (probabilité) |
|---|---|
| base_beam1 | fr (0.47) fr (0.95) fr (0.91) fr (0.93) fr (0.96) fr (0.94) yo (0.58) en (0.21) |
| base_beam5 | fr (0.47) fr (0.95) fr (0.91) fr (0.93) fr (0.96) fr (0.94) yo (0.58) en (0.21) |
| small_beam1 | fr (0.47) fr (0.65) fr (0.73) fr (0.78) fr (0.55) fr (0.85) yo (0.78) ht (0.49) |
| small_beam5 | fr (0.47) fr (0.65) fr (0.73) fr (0.78) fr (0.55) fr (0.85) yo (0.78) ht (0.49) |

