# S0-1 — faster-whisper sur 2 cœurs, en français

## Question
Le modèle **base** ou **small** de faster-whisper (int8) suit-il un flux en direct sur une machine à 2 cœurs, avec une qualité acceptable en français ?

## Hypothèses (D7)
- small : ~12,5 % de WER en audio long (Common Voice 17), base : ~19 %.
- Sur 2 cœurs, small risque de ne pas laisser de marge à ffmpeg.

## Méthode
- Machine : GitHub Codespace à 2 cœurs (noter le modèle de CPU avec `lscpu`).
- Audio : une vidéo de test en français (S0-7), découpée en blocs de 30 s, 16 kHz mono.
- Pour chaque modèle (base, small, et si possible un small affiné en français) : temps de transcription par bloc, mémoire maximale, WER contre le texte lu.
- Au moins 20 blocs par modèle ; rapporter médiane et maximum.

## Règle de décision (écrite avant le test)
- Un modèle est **retenu pour l'Edge** si le temps de transcription d'un bloc reste ≤ 50 % de sa durée (≤ 15 s pour 30 s) au p95 **et** si son WER ≤ 20 %.
- Si les deux passent : prendre le plus précis (small).
- Si aucun ne passe : rapporter les chiffres et rouvrir D7 (blocs plus courts, whisper.cpp, ou déport plus fréquent).
- La règle s'applique à **C1** (webcam, pièce calme) ; **C6** et **C9** sont rapportés comme mesure de robustesse, hors décision.

## Comment lancer

Dans un Codespace à 2 cœurs, depuis ce dossier (vidéos hors Git, dans `~/videos`, voir `donnees/videos/` sur la branche S0-6) :

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
pip install -r requirements.txt
python make_references.py texte-lecture.md references/   # texte de lecture de S0-6
./run_all.sh ~/videos/C1-webcam-piece-calme.mp4 \
             ~/videos/C6-telephone-vertical-piece-bruyante.MOV \
             ~/videos/C9-telephone-vertical-voix-lointaine.mov
```

- `run_all.sh` découpe l'audio de chaque vidéo en blocs de 30 s (16 kHz mono), puis mesure 4 configurations : base et small, avec un faisceau de décodage de 1 (glouton, plus rapide) et de 5 (valeur par défaut). Il note la machine, la version du code et l'empreinte de chaque vidéo.
- `bench.py` mesure une configuration dans son propre processus (pour isoler la mémoire maximale) et écrit `results/<vidéo>/<configuration>.json` : temps, langue, probabilité et texte par bloc. Langue laissée à la détection automatique, comme dans le pipeline.
- `summarize.py` calcule médiane, p95 et maximum du rapport temps de transcription / durée du bloc (premier bloc = chauffe, et dernier bloc incomplet exclus), le WER contre `references/<vidéo>.txt` (minuscules, ponctuation retirée, nombres écrits en lettres), et applique la règle sur C1.

Les fichiers `results/` sont les données brutes : ils sont versionnés. Les vidéos et les blocs audio ne le sont pas.

### Références de WER

`references/reference.txt` contient les mots à prononcer du texte de lecture (titre, « Fin du script », balises HTML et marques Markdown retirés ; « attention/Thank you » lu comme deux phrases). Une référence par vidéo corrige les écarts entre le texte écrit et ce qui a vraiment été lu.

Ces écarts ont été repérés avant la mesure en comparant deux transcriptions indépendantes : small (beam 5, langue détectée) et medium (langue imposée, français puis anglais). **Un écart n'est corrigé que si les deux transcriptions s'accordent dessus et qu'il ne s'explique pas par une confusion de sons.** Ces corrections n'ont pas été vérifiées à l'écoute.

| Vidéo | Texte écrit | Ce qui a été lu |
|---|---|---|
| toutes | deux version splus légères (coquille) | deux versions plus légères |
| C1, C9 | quatre cent vingt pixels | quatre cent quatre-vingts pixels |
| C1, C6 | Enfin, il faut mesurer tout cela avec précision. On relève | Enfin, pour mesurer tout cela avec précision, on relève |
| C1 | serait coûteux car la connexion | serait coûteux quand la connexion |
| C6 | illustrer tout ceci | illustrer ceci |
| C6, C9 | comme des lettres | comme les lettres |
| C9 | présenter un projet scolaire | présenter notre projet scolaire |
| C9 | système d'analyse vidéo | système d'analyse des vidéos |
| C9 | Seul l'essentiel | L'essentiel |
| C9 | tout doit redémarrer | tout doit être redémarré |
| C9 | On relève la latence | On retrouve, on relève la latence (reprise du lecteur) |

Laissés tels qu'écrits, car une seule transcription les montre ou ils sont ambigus (à vérifier à l'écoute) : C1 « dans les vidéos dans l'enregistrement », C1 « une école à Bertoua, une station » (sans « ou »), C9 « trois, trente-cinq mégaoctets » (les deux modèles écrivent « 3,35 »), C9 « au siège de Yaoundé ». « Avec un début de cinq » (au lieu de « débit ») est entendu ainsi par les deux modèles dans les trois vidéos, mais c'est une confusion de sons plausible : non corrigé.

## Résultat

Mesuré le 2026-12-01 dans un Codespace à 2 cœurs (Intel Xeon Platinum 8370C, 8 Go), faster-whisper 1.2.1 / CTranslate2 4.9.1, int8, 2 fils. Données brutes : `results/`, résumé complet (avec C6, C9 et la langue par bloc) : [`results/summary.md`](results/summary.md).

**Règle appliquée à C1 : aucun modèle n'est retenu.** Selon la règle, D7 est rouvert.

| C1 (210 s) | Médiane temps/durée | p95 | WER | Mémoire max | Verdict |
|---|---|---|---|---|---|
| base, beam 1 | 0,17 | 0,89 | 40,2 % | 617 Mo | non retenu (vitesse, WER) |
| base, beam 5 | 0,20 | **0,22** | 39,6 % | 473 Mo | non retenu (WER) |
| small, beam 1 | 0,46 | 4,85 | 40,8 % | 1 342 Mo | non retenu (vitesse, WER) |
| small, beam 5 | 0,56 | 5,64 | **38,5 %** | 1 353 Mo | non retenu (vitesse, WER) |

Robustesse (hors décision), WER : C6 (pièce bruyante) 31 à 42 %, C9 (voix lointaine) 35 à 62 % ; base s'effondre sur C9 (54 à 62 %), small beaucoup moins (35 %).

**Ce qui explique ces chiffres (constats, pas des décisions) :**

1. **La détection de langue échoue sur les deux derniers blocs complets, dans les trois vidéos et pour les deux modèles.** Le paragraphe « Afrique » (Garoua, Bertoua, Buea) et le passage en anglais sont détectés **yoruba** (`yo`), parfois avec une probabilité élevée (0,91 pour small sur C1). Whisper produit alors un texte sans rapport et boucle : small passe 2,7 à 6,3 fois la durée du bloc sur ces blocs, ce qui fait le p95. Le choix du faisceau ne change pas la langue détectée (même langue en beam 1 et 5).
2. **Même sur les blocs bien détectés, aucun modèle n'atteint 20 %.** Diagnostic hors règle, blocs 0 à 4 de C1 (français, 390 des 510 mots de la référence) : base 36 à 40 %, small 21 à 23 %. Base se trompe surtout sur les noms propres et l'accent (« Yaoundé » → « yandee », « Polytechnique » → « pour le technique »).
3. **Vitesse hors blocs en boucle** (blocs 1 à 4 de C1) : base ≤ 0,23 de la durée, small beam 1 ≤ 0,46, small beam 5 ≤ 0,56. Small beam 5 dépasserait donc 50 % même sans le problème de langue ; small beam 1 est à la limite.
4. **Mémoire** : base ≈ 0,5 à 0,6 Go, small ≈ 1,2 à 1,35 Go.

**Limites de la mesure :**
- 6 blocs mesurés par vidéo au lieu des 20 prévus (vidéos de 3 min 30) : le p95 est presque le maximum. Choix validé par Luciano : mesurer tel quel et le signaler ; une mesure à ≥ 20 blocs reste à faire avec une vidéo plus longue (S6-4).
- Le filtre VAD (Silero, D7) n'était pas activé dans ce banc ; le small affiné en français prévu par la méthode n'a pas été testé.
- Références corrigées sans écoute (voir ci-dessus) ; une même lecture par condition.
- Un seul passage par configuration ; le premier bloc de chaque processus sert de chauffe.

**Pistes pour la réouverture de D7** (à débattre, non tranchées ici) : choisir la langue parmi celles attendues (fr, en) plutôt que parmi les 99 langues de Whisper ; limiter les boucles (`condition_on_previous_text=False`, seuils de compression déjà présents dans faster-whisper) ; activer le VAD ; tester le small affiné en français ; envoyer au Cloud les blocs à langue douteuse (levier 2 de D5) ; refaire la mesure sur une vidéo plus longue.
