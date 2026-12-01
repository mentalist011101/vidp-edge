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
_À compléter._
