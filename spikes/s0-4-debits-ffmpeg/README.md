# S0-4 — Débits réels du 360p et du 480p

## Question
Quels débits et tailles de segments obtient-on avec la commande ffmpeg de D7, et l'hypothèse « ≈ 2,3 Mbit/s par Edge » (360p ≈ 0,8 ; 480p ≈ 1,5) tient-elle ?

## Méthode
- Une commande ffmpeg : un décodage, deux sorties (360p et 480p, petit côté), image clé toutes les 2 s imposée en temps, débit plafonné, segments HLS de 6 s.
- Tester 2 ou 3 préréglages (`veryfast`, `faster`, `medium`) : débit moyen, débit maximal par segment, taille des segments, temps CPU par minute de vidéo.
- Sur au moins 2 vidéos de test différentes (une calme, une avec beaucoup de mouvement).

**Précisions écrites avant le test (2026-12-01, validées par Luciano)**
- Vidéos : C1 (webcam, pièce calme, 1280×720) et C6 (téléphone vertical, pièce bruyante, HEVC 1080×1920, tenu à la main).
- Plafonds **vidéo** : 800 kbit/s (360p) et 1 500 kbit/s (480p), les valeurs de l'hypothèse de D4 ; audio AAC 96 kbit/s par sortie, mesuré à part.
- Mode x264 : CRF 23 plafonné (`-crf 23 -maxrate <plafond> -bufsize <2 × plafond>`) : qualité visée, jamais au-dessus du plafond.
- « Le débit réel reste sous le plafond » = le débit **vidéo** de **chaque** segment de 6 s est ≤ plafond, en 360p et en 480p, sur les deux vidéos (le dernier segment, plus court, est exclu du maximum).
- Préréglages `veryfast`, `faster`, `medium` ; 3 répétitions, alternées ; temps CPU = utilisateur + système de la commande ffmpeg entière (les deux sorties), par minute de vidéo.
- Recalcul de D4 avec le débit **total** mesuré (360p + 480p, audio et enveloppe MPEG-TS compris : ce qui traverse le WAN) : volume = débit × 120 s ; rattrapage = volume / (débit du lien − débit produit en direct).

## Comment lancer

```bash
sudo apt-get install -y ffmpeg time
./run_all.sh ~/videos/C1-webcam-piece-calme.mp4 ~/videos/C6-telephone-vertical-piece-bruyante.MOV
```
Résultats bruts (temps CPU, taille de chaque segment, résolutions) dans `results/`, résumé dans `results/summary.md`. Les segments eux-mêmes restent hors Git.

## Règle de décision (écrite avant le test)
- Retenir le préréglage le moins coûteux en CPU dont le débit réel reste sous le plafond fixé.
- Remplacer l'hypothèse de D4 par les chiffres mesurés et recalculer : volume d'une coupure de 2 min, temps de rattrapage à 5 et 10 Mbit/s.

## Résultat

Mesuré le 2026-12-01 dans un Codespace à 2 cœurs (Intel Xeon Platinum 8370C), ffmpeg 6.1.1 (libx264). Données brutes : `results/` (temps CPU de chaque commande, taille et octets vidéo de chaque segment, résolutions), résumé : [`results/summary.md`](results/summary.md).

**Règle appliquée : préréglage retenu = `veryfast`.** C'est le moins coûteux en CPU, et chaque segment reste sous le plafond vidéo, en 360p comme en 480p, sur les deux vidéos. `medium` dépasse le plafond 480p sur C1 (segment le plus lourd : 1 576 kbit/s pour 1 500).

| Vidéo | Préréglage | CPU s / min de vidéo | Temps réel / durée | 360p moyen (max segment), vidéo | 480p moyen (max segment), vidéo | Total WAN 360p + 480p |
|---|---|---|---|---|---|---|
| C1 | **veryfast** | **41,5** | 0,44 | 645 (677) kbit/s | 1 397 (1 434) kbit/s | 2,32 Mbit/s |
| C1 | faster | 55,0 | 0,58 | 662 (694) | 1 440 (1 477) | 2,39 |
| C1 | medium | 91,8 | 0,95 | 742 (783) | 1 506 (**1 576**) | 2,54 |
| C6 | **veryfast** | **117,1** | **1,24** | 354 (432) | 682 (799) | 1,33 |
| C6 | faster | 142,8 | 1,46 | 424 (501) | 798 (914) | 1,52 |
| C6 | medium | 176,2 | 1,77 | 466 (533) | 856 (961) | 1,62 |

Trois répétitions par point ; écart entre répétitions < 1 % pour le CPU, tailles identiques. Le « total WAN » compte audio (2 × 96 kbit/s) et enveloppe MPEG-TS.

**D4 recalculé avec `veryfast`** (volume = débit × 120 s ; rattrapage = volume / (débit du lien − débit produit en direct)) :

| Vidéo | Débit produit | Coupure de 2 min | Rattrapage à 5 Mbit/s | Rattrapage à 10 Mbit/s |
|---|---|---|---|---|
| C1 | 2,32 Mbit/s | 34,9 Mo | 104 s | 36 s |
| C6 | 1,33 Mbit/s | 20,0 Mo | 44 s | 18 s |

L'hypothèse de D4 (≈ 2,3 Mbit/s, 35 Mo, ~100 s et ~36 s) **tient pour C1**, parce que le plafond y est atteint : c'est le pire cas tant que les plafonds sont 800/1 500 kbit/s. Calcul (non mesuré de bout en bout) : avec le débit utile réellement obtenu sous `tc` (94 % de la consigne, mesuré à 5 Mbit/s dans S0-2 ; supposé identique à 10 Mbit/s), le rattrapage de C1 passe à ≈ 116 s à 5 Mbit/s et ≈ 39 s à 10 Mbit/s.

**Constats (hors règle) :**
- **Calme ou agité ne prédit pas le débit.** La vidéo « calme » (webcam, C1) est la plus lourde : le bruit du capteur de la webcam coûte des bits et le plafond est atteint. La vidéo de téléphone (C6) est plus propre et reste bien sous les plafonds.
- **C6 n'est pas transcodé en temps réel sur 2 cœurs**, même en `veryfast` : 279 s pour 224 s de vidéo, soit 117 s de CPU par minute sur les 120 disponibles. Diagnostic mesuré à part (`results/decode_only.txt`) : le seul décodage de la source HEVC 1080×1920 à 30 i/s prend **61 s de CPU par minute**, contre 8 pour C1 (H.264 720p à 15 i/s). Sur un Edge à 2 cœurs, une source de ce type ne laisse aucune place à Whisper. À débattre pour D7 (ingestion) : format imposé aux caméras (H.264 720p), images par seconde plafonnées plus bas, décodage à résolution réduite, ou capacité de l'Edge revue.
- Le segment le plus lourd dépasse la moyenne de 3 à 5 % (C1) et de 17 à 22 % (C6) : la marge du tampon VBV (2 s) est utilisée.

**Limites :**
- Deux vidéos de 3 min 30 ; les sources réelles des Edge (caméras) auront un autre format.
- La qualité d'image n'est pas mesurée : la règle choisit sur le CPU et le débit seulement. À débit égal, `veryfast` donne une image un peu moins bonne que `medium` (non quantifié ici).
- CPU mesuré pour ffmpeg seul, sans Whisper en parallèle.

