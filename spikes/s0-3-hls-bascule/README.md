# S0-3 — Bascule 360p/480p avec hls.js

## Question
Si un segment 480p manque, la lecture peut-elle continuer en remplaçant ce segment par le segment 360p correspondant, dans la liste 480p, avec une marque de discontinuité (`#EXT-X-DISCONTINUITY`) ?

## Contexte (D1 corrigé en D11)
Un lecteur HLS change de qualité selon le débit, pas selon la présence des segments. La bascule automatique n'est donc pas garantie.

## Méthode
1. Produire avec ffmpeg 10 segments de 6 s en 360p et en 480p d'une même vidéo.
2. Écrire une liste 480p où les segments 4 et 5 sont remplacés par les 360p, encadrés de marques de discontinuité.
3. Lire avec hls.js dans Chrome et Firefox (page HTML minimale servie localement) ; tester aussi Safari si possible.
4. Variante : liste qui grandit (type `EVENT`) pour simuler la lecture pendant le traitement.

**Précisions écrites avant le test (2026-12-01)**
- Source : les 60 premières secondes de la vidéo C1 ; une seule commande ffmpeg, deux sorties (360p, 480p), image clé toutes les 2 s, segments MPEG-TS de 6 s (`make_segments.sh`).
- Navigateurs sans écran pilotés par Playwright : Chrome (canal `chrome`, car le Chromium de Playwright ne lit pas le H.264), Firefox ; WebKit de Playwright à titre indicatif (ce n'est pas Safari ; hors décision). hls.js 1.6.19, `startPosition: 0` (lecture depuis le début, D1).
- 4 scénarios : liste 480p témoin et liste substituée, chacune en VOD et en `EVENT` (un segment publié toutes les 6 s, 3 déjà publiés à l'arrivée du spectateur). 3 répétitions, scénarios alternés.
- Un **arrêt** = période où la position de lecture n'avance pas alors que la vidéo n'est ni en pause ni finie, après le premier démarrage (échantillon toutes les 100 ms ; le temps de démarrage est rapporté à part).
- « Lecture continue » = lecture jusqu'à la fin, sans erreur fatale de hls.js, sans arrêt > 1 s, pour les deux listes substituées (VOD et `EVENT`), dans toutes les répétitions. On vérifie aussi que l'image affichée entre 18 et 30 s fait bien 360 px de haut.

## Comment lancer

```bash
pip install -r requirements.txt && playwright install firefox webkit && playwright install chrome
./make_segments.sh ~/videos/C1-webcam-piece-calme.mp4   # segments hors Git (media/)
python make_playlists.py media/
python test_playback.py --reps 3 --out results/
python summarize.py results/
```

## Règle de décision (écrite avant le test)
- **Option A retenue** si la lecture est continue (pas d'arrêt de plus de 1 s) dans Chrome et Firefox avec hls.js.
- Sinon **option C** : le 480p n'est proposé que jusqu'au dernier segment 480p continu ; D1 et D11 sont mis à jour.

## Résultat

Mesuré le 2026-12-01 dans un Codespace à 2 cœurs : hls.js 1.6.19, Playwright 1.65.2, Chrome 158.0.8127.88, Firefox 159.0, WebKit 27.2 (Playwright), navigateurs sans écran. Données brutes : `results/<navigateur>/<scénario>_r<n>.json` (événements du lecteur, erreurs hls.js, position et hauteur d'image toutes les 100 ms), résumé : [`results/summary.md`](results/summary.md).

**Règle appliquée : option A retenue.** Dans Chrome et Firefox, la liste 480p dont les 4e et 5e segments sont remplacés par les 360p (avec `#EXT-X-DISCONTINUITY`) se lit d'un bout à l'autre sans arrêt, en VOD comme en liste `EVENT` qui grandit : 12 essais continus sur 12, aucun arrêt mesurable (≥ 0,3 s).

| Navigateur | Liste substituée VOD | Liste substituée EVENT | Hauteur d'image entre 18 et 30 s | Temps réel − durée lue (max) |
|---|---|---|---|---|
| Chrome 158 | 3/3 continus, 0 arrêt | 3/3 continus, 0 arrêt | 360 px | 0,06 s |
| Firefox 159 | 3/3 continus, 0 arrêt | 3/3 continus, 0 arrêt | 360 px | 0,11 s |
| WebKit 27.2 (hors décision) | 3/3 continus | 3/3 continus | 360 px | −0,17 s (saut) |

Les listes témoins (480p seul) donnent les mêmes résultats dans Chrome et Firefox.

**Constats :**
- La bascule est bien visible : l'image fait 360 px de haut entre 18 et 30 s, puis repasse à 480 px.
- Le temps réel entre le démarrage et la fin ne dépasse la durée lue que de 0,11 s au plus : aucune pause n'a échappé à l'échantillonnage.
- Erreurs non fatales de hls.js (`bufferStalledError`, `bufferSeekOverHole`) : au démarrage seulement dans Firefox (l'audio commence 0,1 s avant la vidéo dans les segments, hls.js saute ce trou) ; aucune dans Chrome.
- **WebKit** : au retour du 360p vers le 480p (vers 30 s), hls.js détecte un blocage et **saute ~0,17 s** de vidéo, sans arrêt. Et dans 2 essais sur 12 (listes témoins, premier passage), la lecture n'a jamais démarré (bloquée à 0,18 s) : problème de démarrage, sans lien avec la substitution. Ce WebKit n'est pas Safari ; Safari reste à tester sur un Mac (lecture HLS native, sans hls.js).

**Limites :**
- Navigateurs sans écran sur un Codespace, lien local sans perte : on teste la logique du lecteur, pas le réseau. Le débit bridé sera testé avec la vraie chaîne.
- Une seule vidéo (C1, 60 s), une seule position de substitution (deux segments consécutifs), segments MPEG-TS. Avec des segments fMP4, chaque changement de résolution demanderait aussi un `#EXT-X-MAP` : non testé.
- 3 répétitions par scénario.

