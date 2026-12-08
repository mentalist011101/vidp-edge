### C1

| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | CPU s / min d'audio | WER | WER sans conversion des nombres | Mémoire max | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| base_beam1 | 6 | 0.21 | 0.45 | 0.49 | 15.7 | 45.2% | 48.3% | 513 Mo | non retenu |
| base_beam5 | 6 | 0.29 | 0.46 | 0.47 | 18.8 | 36.5% | 39.6% | 568 Mo | non retenu |
| small_beam1 | 6 | 0.49 | 1.31 | 1.58 | 39.0 | 27.2% | 31.0% | 1276 Mo | non retenu |
| small_beam1_nohot | 6 | 0.48 | 0.49 | 0.50 | 27.3 | 29.0% | 32.9% | 1229 Mo | non retenu |
| small_beam5 | 6 | 0.63 | 0.67 | 0.68 | 36.5 | 27.2% | 31.4% | 1271 Mo | non retenu |
| smallfr_beam1 | 6 | 0.60 | 3.00 | 3.75 | 59.4 | 47.1% | 47.1% | 1126 Mo | non retenu |
| smallfr_beam5 | 6 | 0.85 | 3.95 | 4.22 | 94.6 | 48.1% | 48.1% | 1181 Mo | non retenu |

### C6 (robustesse, hors décision)

| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | CPU s / min d'audio | WER | WER sans conversion des nombres | Mémoire max | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| base_beam1 | 6 | 0.16 | 0.47 | 0.48 | 14.7 | 38.7% | 41.3% | 568 Mo | — |
| base_beam5 | 6 | 0.21 | 0.72 | 0.88 | 18.9 | 38.9% | 41.3% | 512 Mo | — |
| small_beam1 | 6 | 0.48 | 0.64 | 0.68 | 29.9 | 20.6% | 24.4% | 1277 Mo | — |
| small_beam1_nohot | 6 | 0.43 | 1.11 | 1.33 | 36.0 | 24.8% | 28.3% | 1280 Mo | — |
| small_beam5 | 6 | 0.57 | 0.73 | 0.76 | 36.4 | 21.4% | 25.3% | 1328 Mo | — |
| smallfr_beam1 | 6 | 0.39 | 0.50 | 0.51 | 23.6 | 41.3% | 41.3% | 1078 Mo | — |
| smallfr_beam5 | 6 | 0.64 | 1.12 | 1.20 | 44.3 | 24.8% | 24.8% | 1099 Mo | — |

### C9 (robustesse, hors décision)

| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | CPU s / min d'audio | WER | WER sans conversion des nombres | Mémoire max | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| base_beam1 | 6 | 0.23 | 0.93 | 0.99 | 25.2 | 58.6% | 60.6% | 564 Mo | — |
| base_beam5 | 6 | 0.20 | 0.55 | 0.59 | 18.5 | 46.5% | 49.1% | 566 Mo | — |
| small_beam1 | 6 | 0.46 | 1.46 | 1.75 | 42.2 | 31.8% | 34.8% | 1357 Mo | — |
| small_beam1_nohot | 6 | 0.43 | 0.44 | 0.44 | 27.2 | 29.6% | 33.0% | 825 Mo | — |
| small_beam5 | 6 | 0.52 | 0.57 | 0.57 | 33.9 | 30.0% | 33.2% | 887 Mo | — |
| smallfr_beam1 | 6 | 1.57 | 2.73 | 2.83 | 90.4 | 52.9% | 52.9% | 1132 Mo | — |
| smallfr_beam5 | 6 | 0.57 | 2.06 | 2.37 | 57.1 | 37.2% | 37.2% | 1199 Mo | — |

Règle (S0-1, inchangée) : p95 temps/durée ≤ 0.5 et WER ≤ 20%, sur C1. Temps = détection de langue + transcription. Chauffe et blocs de moins de 29 s exclus des temps. CPU = utilisateur + système.

**Verdict** : aucune configuration ne passe la règle sur C1.

## Langue par bloc

### C1

| Configuration | Langue imposée par bloc (p_fr / p_en) ; [détection libre] |
|---|---|
| base_beam1 | fr (0.88/0.03) fr (0.99/0.00) fr (0.99/0.00) fr (0.98/0.01) fr (0.98/0.01) fr (0.42/0.17) en (0.06/0.34) [yo] en (0.01/0.63) |
| base_beam5 | fr (0.88/0.03) fr (0.99/0.00) fr (0.99/0.00) fr (0.98/0.01) fr (0.98/0.01) fr (0.42/0.17) en (0.06/0.34) [yo] en (0.01/0.63) |
| small_beam1 | fr (0.74/0.01) fr (0.73/0.00) fr (0.93/0.02) fr (0.89/0.01) fr (0.93/0.01) fr (0.20/0.01) [yo] en (0.01/0.02) [yo] en (0.02/0.35) |
| small_beam1_nohot | fr (0.74/0.01) fr (0.73/0.00) fr (0.93/0.02) fr (0.89/0.01) fr (0.93/0.01) fr (0.20/0.01) [yo] en (0.01/0.02) [yo] en (0.02/0.35) |
| small_beam5 | fr (0.74/0.01) fr (0.73/0.00) fr (0.93/0.02) fr (0.89/0.01) fr (0.93/0.01) fr (0.20/0.01) [yo] en (0.01/0.02) [yo] en (0.02/0.35) |
| smallfr_beam1 | fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (0.96/0.01) |
| smallfr_beam5 | fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (0.96/0.01) |

### C6

| Configuration | Langue imposée par bloc (p_fr / p_en) ; [détection libre] |
|---|---|
| base_beam1 | fr (0.75/0.03) fr (0.92/0.02) fr (0.96/0.01) fr (0.95/0.02) fr (0.82/0.10) fr (0.91/0.06) en (0.01/0.06) [yo] en (0.09/0.21) [yo] |
| base_beam5 | fr (0.75/0.03) fr (0.92/0.02) fr (0.96/0.01) fr (0.95/0.02) fr (0.82/0.10) fr (0.91/0.06) en (0.01/0.06) [yo] en (0.09/0.21) [yo] |
| small_beam1 | fr (0.67/0.09) fr (0.53/0.03) fr (0.86/0.04) fr (0.96/0.01) fr (0.76/0.01) fr (0.66/0.08) en (0.00/0.04) [yo] en (0.07/0.10) [yo] |
| small_beam1_nohot | fr (0.67/0.09) fr (0.53/0.03) fr (0.86/0.04) fr (0.96/0.01) fr (0.76/0.01) fr (0.66/0.08) en (0.00/0.04) [yo] en (0.07/0.10) [yo] |
| small_beam5 | fr (0.67/0.09) fr (0.53/0.03) fr (0.86/0.04) fr (0.96/0.01) fr (0.76/0.01) fr (0.66/0.08) en (0.00/0.04) [yo] en (0.07/0.10) [yo] |
| smallfr_beam1 | fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) |
| smallfr_beam5 | fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) |

### C9

| Configuration | Langue imposée par bloc (p_fr / p_en) ; [détection libre] |
|---|---|
| base_beam1 | fr (0.41/0.01) fr (0.96/0.02) fr (0.86/0.04) fr (0.90/0.02) fr (0.96/0.01) fr (0.93/0.03) en (0.02/0.13) [yo] en (0.18/0.21) |
| base_beam5 | fr (0.41/0.01) fr (0.96/0.02) fr (0.86/0.04) fr (0.90/0.02) fr (0.96/0.01) fr (0.93/0.03) en (0.02/0.13) [yo] en (0.18/0.21) |
| small_beam1 | fr (0.58/0.03) fr (0.66/0.05) fr (0.82/0.03) fr (0.76/0.02) fr (0.61/0.01) fr (0.89/0.02) en (0.01/0.10) [yo] en (0.02/0.04) [ht] |
| small_beam1_nohot | fr (0.58/0.03) fr (0.66/0.05) fr (0.82/0.03) fr (0.76/0.02) fr (0.61/0.01) fr (0.89/0.02) en (0.01/0.10) [yo] en (0.02/0.04) [ht] |
| small_beam5 | fr (0.58/0.03) fr (0.66/0.05) fr (0.82/0.03) fr (0.76/0.02) fr (0.61/0.01) fr (0.89/0.02) en (0.01/0.10) [yo] en (0.02/0.04) [ht] |
| smallfr_beam1 | fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) |
| smallfr_beam5 | fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) fr (1.00/0.00) |

