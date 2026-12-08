| Vidéo | Préréglage | CPU s / min de vidéo (moy. [min–max]) | Résolution | Débit moyen total | Débit moyen vidéo | Max segment total | Max segment vidéo | Taille segment médiane / max | Sous le plafond |
|---|---|---|---|---|---|---|---|---|---|
| C1 | faster | 55.0 [54.9–55.0] | 360p | 795 kbit/s | 662 kbit/s | 829 kbit/s | 694 kbit/s | 0.59 / 0.62 Mo | oui (plafond 800) |
| C1 | faster | 55.0 [54.9–55.0] | 480p | 1591 kbit/s | 1440 kbit/s | 1629 kbit/s | 1477 kbit/s | 1.19 / 1.22 Mo | oui (plafond 1500) |
| C1 | medium | 91.8 [91.6–92.0] | 360p | 877 kbit/s | 742 kbit/s | 919 kbit/s | 783 kbit/s | 0.66 / 0.69 Mo | oui (plafond 800) |
| C1 | medium | 91.8 [91.6–92.0] | 480p | 1658 kbit/s | 1506 kbit/s | 1719 kbit/s | 1576 kbit/s | 1.24 / 1.29 Mo | non (plafond 1500) |
| C1 | veryfast | 41.5 [41.4–41.6] | 360p | 778 kbit/s | 645 kbit/s | 812 kbit/s | 677 kbit/s | 0.58 / 0.61 Mo | oui (plafond 800) |
| C1 | veryfast | 41.5 [41.4–41.6] | 480p | 1547 kbit/s | 1397 kbit/s | 1585 kbit/s | 1434 kbit/s | 1.16 / 1.19 Mo | oui (plafond 1500) |
| C6 | faster | 142.8 [142.4–143.1] | 360p | 569 kbit/s | 424 kbit/s | 648 kbit/s | 501 kbit/s | 0.42 / 0.49 Mo | oui (plafond 800) |
| C6 | faster | 142.8 [142.4–143.1] | 480p | 952 kbit/s | 798 kbit/s | 1070 kbit/s | 914 kbit/s | 0.71 / 0.80 Mo | oui (plafond 1500) |
| C6 | medium | 176.2 [175.8–176.9] | 360p | 612 kbit/s | 466 kbit/s | 680 kbit/s | 533 kbit/s | 0.46 / 0.51 Mo | oui (plafond 800) |
| C6 | medium | 176.2 [175.8–176.9] | 480p | 1011 kbit/s | 856 kbit/s | 1118 kbit/s | 961 kbit/s | 0.76 / 0.84 Mo | oui (plafond 1500) |
| C6 | veryfast | 117.1 [116.8–117.3] | 360p | 498 kbit/s | 354 kbit/s | 577 kbit/s | 432 kbit/s | 0.37 / 0.43 Mo | oui (plafond 800) |
| C6 | veryfast | 117.1 [116.8–117.3] | 480p | 833 kbit/s | 682 kbit/s | 950 kbit/s | 799 kbit/s | 0.62 / 0.71 Mo | oui (plafond 1500) |

Critère du plafond : débit vidéo (max par segment) ≤ plafond, pour 360p et 480p.

**Verdict (règle de la fiche)** : préréglage retenu = veryfast.

| Vidéo | Débit total 360p + 480p | Coupure de 2 min | Rattrapage à 5 Mbit/s | Rattrapage à 10 Mbit/s |
|---|---|---|---|---|
| C1 | 2.32 Mbit/s | 34.9 Mo | 104 s | 36 s |
| C6 | 1.33 Mbit/s | 20.0 Mo | 44 s | 18 s |

Rattrapage = volume accumulé / (débit du lien − débit produit en direct), comme dans D4 ; métadonnées négligées.
