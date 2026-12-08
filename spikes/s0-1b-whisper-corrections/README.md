# S0-1 bis — faster-whisper corrigé : langue, VAD, boucles, noms propres

## Question
S0-1 n'a retenu aucun modèle pour l'Edge (D7 rouvert) : langue mal détectée (yoruba) sur les noms propres et le passage anglais, puis boucles ; WER trop élevé même sur les blocs bien détectés. Avec des réglages corrigés, base, small ou un small affiné en français tient-il la règle de S0-1 sur une machine à 2 cœurs ?

## Règle de décision (reprise de S0-1, inchangée)
- Un modèle est **retenu pour l'Edge** si le temps de transcription d'un bloc reste ≤ 50 % de sa durée (≤ 15 s pour 30 s) au p95 **et** si son WER ≤ 20 %.
- Si plusieurs configurations passent : prendre la plus précise.
- Si aucune ne passe : rapporter les chiffres et rouvrir D7.
- La règle s'applique à **C1** (webcam, pièce calme) ; **C6** et **C9** sont rapportés comme mesure de robustesse, hors décision.

Reprises de S0-1, telles que validées par Luciano : 6 blocs mesurés par vidéo (premier bloc = chauffe ; dernier bloc incomplet exclu des temps), écart signalé ; WER calculé après mise en minuscules, retrait de la ponctuation et écriture des nombres en lettres ; mêmes références par vidéo (`references/`, copiées sans changement de la branche `spike/1-whisper-cpu`, commit 95e5189).

## Configurations testées (écrites avant la mesure)

Réglages communs à toutes les configurations :
- **Langue choisie parmi {fr, en} uniquement** : `detect_language` sur le bloc donne la probabilité de chaque langue ; on prend la plus probable entre `fr` et `en`, puis on l'impose à `transcribe(language=…)`. Le temps de détection est compté dans le temps du bloc. On note aussi la langue que la détection libre aurait choisie, pour comparer avec S0-1.
- **`vad_filter=True`** (Silero, réglages par défaut de faster-whisper), pour la détection de langue comme pour la transcription.
- **`condition_on_previous_text=False`** : le texte déjà produit n'est pas réinjecté, ce qui limite les boucles.
- **Noms propres connus d'un vrai déploiement, et seulement eux** : `hotwords="Yaoundé, Douala, Bafoussam, ENSPY, VidP-Edge"`. On utilise `hotwords` plutôt que `initial_prompt` parce que faster-whisper réinjecte les `hotwords` à chaque fenêtre de 30 s, alors que `initial_prompt` est abandonné après la première fenêtre quand `condition_on_previous_text=False`. Les autres noms du texte (Garoua, Bertoua, Buea, Docker, Ansible, Prometheus, Grafana, Whisper) ne sont **pas** donnés.
- int8, 2 fils, un processus par configuration (mémoire maximale isolée).

| Configuration | Modèle | Faisceau | Noms propres |
|---|---|---|---|
| `base_beam1` | base | 1 | oui |
| `base_beam5` | base | 5 | oui |
| `small_beam1` | small | 1 | oui |
| `small_beam5` | small | 5 | oui |
| `smallfr_beam1` | small affiné en français | 1 | oui |
| `smallfr_beam5` | small affiné en français | 5 | oui |
| `small_beam1_nohot` | small | 1 | **non** (mesure l'effet des noms propres seuls, par comparaison avec `small_beam1`) |

**Small affiné en français** : [`bofenghuang/whisper-small-cv11-french`](https://huggingface.co/bofenghuang/whisper-small-cv11-french), licence Apache-2.0, commit `83d7df2928fb2218721c543dcc0be29ef8db2f96` (le modèle cité en D7, ≈ 11,8 % de WER sur Common Voice 11). Converti par nous en CTranslate2 int8 avec `ct2-transformers-converter --quantization int8` (`convert_smallfr.sh`). Comme il a été affiné sur du français, sa détection de langue et sa transcription de l'anglais peuvent être dégradées : on le note par bloc.

## Méthode
- Mêmes vidéos que S0-1 (C1, C6, C9, hors Git, SHA-256 vérifiées), découpées en blocs de 30 s, 16 kHz mono.
- Pour chaque vidéo et chaque configuration : temps par bloc (détection + transcription), mémoire maximale, langue choisie et probabilités fr/en par bloc, WER contre `references/<vidéo>.txt`.
- Comparaison avec S0-1 sur les mêmes vidéos et références.

## Budget CPU d'un Edge à 2 cœurs (estimation demandée)
Pour un flux comme C1 : CPU du Whisper retenu (s de CPU par minute d'audio, mesuré ici) + ffmpeg `veryfast` (41,5 s de CPU par minute de vidéo pour C1, mesuré dans S0-4), comparés aux 120 s de CPU disponibles par minute sur 2 cœurs. **C'est une addition de mesures séparées, pas une mesure en parallèle.**

## Comment lancer

Dans un Codespace à 2 cœurs, depuis ce dossier (vidéos hors Git dans `~/videos`) :

```bash
sudo apt-get install -y ffmpeg
pip install -r requirements.txt
# une fois, dans un environnement séparé (torch, transformers) :
pip install -r requirements-convert.txt && ./convert_smallfr.sh
./run_all.sh ~/videos/C1-webcam-piece-calme.mp4 \
             ~/videos/C6-telephone-vertical-piece-bruyante.MOV \
             ~/videos/C9-telephone-vertical-voix-lointaine.mov   # ~1 h
./run_threads.sh                                                 # 1 puis 2 fils, ~5 min
python summarize.py --results results --references references    # recalcule le résumé
```

## Fiche d'écoute à l'aveugle (références à vérifier)

Les références ont été corrigées sans écoute dans S0-1. Le binôme les vérifie à l'oreille, **à l'aveugle** : il ne voit ni la référence actuelle, ni nos corrections, ni ce que les modèles ont transcrit. Aucune nouvelle vidéo n'est enregistrée.

**Pour le binôme : seulement [`ecoute/FICHE-aveugle.md`](ecoute/FICHE-aveugle.md) (marche à suivre et heures) et `ecoute/ecoute.tsv` (colonne `entendu` à remplir, toutes les lignes).** Ne pas ouvrir les autres fichiers avant d'avoir fini.

Pour l'analyse, après l'écoute :
- `python rescore.py` recalcule le WER à partir des transcriptions enregistrées, **sans relancer Whisper**. Il applique la règle Edge (S0-1, S0-1 bis) ; avec `--results ../s0-1-whisper-cpu/results`, il traite S0-1 ; avec `--rule cloud`, il applique la règle Cloud de S0-1 ter (5 passages de C1 dans `results/cloud_reps/`, C6 et C9 dans `results/cloud/`). Tant qu'une ligne de `ecoute.tsv` est vide, il affiche « écoute incomplète : ne pas conclure ».
- `ecoute/passages.tsv` (interne) : pour chaque passage, l'extrait de la référence actuelle, le statut (corrigé ou laissé) et la même portion dans le texte écrit d'origine.
- `ecoute/FICHE.md` : fiche complète, avec références et transcriptions medium et small, pour l'analyse.
- `ecoute/diag/*.json` : transcriptions horodatées (medium, français imposé, `ecoute/transcribe_diag.py`), qui servent seulement à trouver l'heure des passages. `python ecoute/make_sheet.py [--blind] [--write-tsv]` régénère les fiches et `ecoute.tsv` (sans jamais écraser des réponses).

### Écoute faite : nettoyage du fichier brut (2026-12-08)

Le binôme a rempli les 19 lignes. Fichier brut, tel que reçu (donnée brute, D10) : `ecoute/ecoute-brut.tsv` ; fichier nettoyé : `ecoute/ecoute.tsv`.

**Qui a décidé le nettoyage, et quand** : le nettoyage a été décidé par Luciano et Claude (chat) **après avoir vu les WER du Cloud du 4 décembre** (calculés sur les références d'avant l'écoute : large-v3-turbo 19,1 %, medium 21,1 %), mais avant le premier recalcul avec les réponses d'écoute. Ce n'est donc pas une décision prise à l'aveugle des résultats : son effet sur le verdict est rapporté dans l'analyse de sensibilité (Limites de S0-1 ter).

- **Accents** : dans la colonne `entendu` du fichier brut, 23 lettres accentuées sont écrites en **Windows-1252** (un octet par lettre), alors que le reste du fichier est en UTF-8. Un lecteur UTF-8 les affiche comme « � » (U+FFFD, le caractère qu'il met quand il ne sait pas lire un octet), d'où l'impression qu'elles étaient perdues. Elles ne l'étaient pas : décoder ces octets en Windows-1252 redonne exactement les lettres restaurées (vérifié). (Un **encodage** est la façon d'écrire les lettres en octets ; UTF-8 et Windows-1252 n'écrivent pas « é » de la même manière.)
- **Fautes de frappe** : « quatre vint » → « quatre-vingts » (C1-01, C9-03) ; « commes » → « comme » (C9-05) ; « être redémarrer » → « être redémarré » (C9-06 ; les deux se prononcent de la même façon, seule l'orthographe change).
- **Mots hors du passage ramenés au texte écrit d'origine.** `rescore.py` remplace **exactement** l'extrait de la référence par la réponse : un mot ajouté au-delà de l'extrait serait compté deux fois, un mot de l'extrait oublié serait compté comme une erreur du modèle. Corrigé : C1-06 (« mégabits » retiré, il suit déjà l'extrait), C1-03 (« est lente » retiré), C6-04 (« secondes » retiré), C1-02 et C6-03 (« on relève », dernier mot de l'extrait, rétabli). Règle appliquée : en dehors de ce qui a été clairement entendu dans le passage, on garde le texte écrit d'origine, comme pour une réponse « ? ».
- **Gardés tels quels** : hésitations et mots coupés (« Avec un dé, un débit », « on retrou.. On relève », « représente trois.. Trente-cinq »), conformément à la consigne « mot pour mot ».
- Contrôle automatique : `tests/spikes/test_rescore.py` vérifie qu'aucune réponse de `ecoute.tsv` n'ajoute un mot déjà présent juste avant ou juste après son extrait (4 mots de chaque côté), et que ce contrôle détecte bien les réponses brutes de C1-03, C1-06 et C6-04 (lues dans `ecoute-brut.tsv`). Il ne détecte pas un mot oublié (« on relève » dans C1-02 et C6-03).

Bilan des réponses (sortie de `rescore.py`) :

| Vidéo | Passages | Réponses entendues | « ? » | Non remplies |
|---|---|---|---|---|
| C1 | 6 | 6 | 0 | 0 |
| C6 | 4 | 4 | 0 | 0 |
| C9 | 9 | 9 | 0 | 0 |

Recalculs (sorties brutes de `rescore.py`, commitées) : S0-1 bis, règle Edge → [`results/rescore-apres-ecoute.md`](results/rescore-apres-ecoute.md) ; S0-1, règle Edge → [`results/rescore-apres-ecoute-s0-1.md`](results/rescore-apres-ecoute-s0-1.md) ; S0-1 ter, règle Cloud → [`results/cloud_reps/rescore-apres-ecoute.md`](results/cloud_reps/rescore-apres-ecoute.md). Aucune règle n'a été modifiée.

**Règle Edge (S0-1 et S0-1 bis) après écoute : conclusions inchangées, aucune configuration retenue.** Les WER de C1 bougent de 0,2 point au plus (par exemple small beam 1 sans noms propres : 29,0 % → 29,2 % ; small beam 5 : 27,2 % → 27,4 % ; S0-1 base beam 5 : 39,6 % → 39,8 %).

## S0-1 ter — modèle Cloud et `temperature=0` (règles écrites avant la mesure, 2026-12-04)

Suite de la révision de D7 adoptée le 2026-12-04 (voir `docs/JOURNAL.md`) : l'Edge produit un brouillon, le Cloud retranscrit tous les blocs. S0-1 ter choisit le modèle du Cloud et teste un réglage du brouillon de l'Edge. Mêmes vidéos (C1, C6, C9) et mêmes références que S0-1 bis.

Notions :
- **large-v3-turbo** : version allégée de Whisper large-v3, avec 4 couches de décodeur au lieu de 32. La partie qui écoute (encodeur) est la même ; la partie qui écrit (décodeur) est plus petite, donc plus rapide, pour une précision proche.
- **`temperature`** : part de hasard dans le choix des mots. À 0, Whisper prend toujours le mot le plus probable. Par défaut, faster-whisper commence à 0 et, si le résultat d'un passage paraît mauvais (texte trop répétitif ou trop peu probable), recommence avec 0,2, puis 0,4, etc. Ces nouvelles tentatives sont une cause possible des blocs lents de S0-1 bis.
- **Écoute à l'aveugle** : le binôme écoute les passages sans voir ni la référence actuelle ni ce que les modèles ont transcrit, pour ne pas être influencé.
- **vCPU** : cœur virtuel d'une VM ; « 2 × s CPU par min / 60 » donne le nombre de vCPU occupés en continu par 2 flux.

### Règle Cloud

- Candidats : medium et large-v3-turbo, int8, faisceau 5, langue choisie entre fr et en, VAD, condition_on_previous_text=False, sans noms propres.
- Retenu : le plus léger (moins de secondes de CPU par minute d'audio) parmi ceux qui ont un WER ≤ 20 % sur C1. C6 et C9 sont rapportés, hors décision.
- Le WER de décision est calculé sur les références corrigées après l'écoute à l'aveugle (rescore.py). On peut mesurer avant l'écoute, mais on ne conclut qu'après.
- La vitesse est rapportée, pas décisive : secondes de CPU par minute d'audio, temps par bloc, mémoire maximale, modèle du processeur, et nombre de vCPU nécessaires pour 2 flux (2 × s CPU par min / 60). Pas de seuil tant que la taille de la VM Cloud n'est pas connue.
- Si aucun candidat ne passe : rapporter les chiffres et s'arrêter.

### Règle complétée le 2026-12-04 après une première mesure, avant l'écoute

Pourquoi : la première mesure a montré que le WER d'un passage est **en partie aléatoire**. Quand un essai de décodage est jugé mauvais, faster-whisper recommence avec une part de hasard (repli de température) ; deux passages identiques peuvent donc donner des textes différents. Or les deux candidats sont proches du seuil sur C1, et D10 prévoit au moins 5 répétitions. Complément décidé par Luciano, écrit avant l'écoute et avant toute nouvelle mesure ; la règle ci-dessus n'est pas modifiée.

- 5 passages sur C1 pour medium et pour large-v3-turbo, alternés (medium, turbo, medium…), même machine, même commit ; le passage déjà fait compte comme le premier s'il a été fait dans les mêmes conditions, sinon refaire les 5.
- WER de décision = médiane des 5 passages, sur les références après écoute. Rapporter le min et le max ; si l'intervalle min–max contient 20 %, l'écrire dans le résultat.
- C6 et C9 : un passage, rapportés hors décision.
- Passage marqué « ? » dans la colonne entendu : la référence de ce passage devient le texte écrit d'origine. Rapporter le nombre de « ? » par vidéo.

(La **médiane** de 5 valeurs est celle du milieu une fois rangées : un passage exceptionnellement bon ou mauvais ne la déplace pas.)

### Règle du test temperature=0 (Edge, small faisceau 1 sans noms propres)

- Comparer temperature=0 et le réglage par défaut, en 2 passages alternés sur la même machine, sur C1, C6 et C9.
- Adopté si le bloc le plus lent devient plus rapide sur au moins 2 vidéos sur 3 ET si le WER de C1 ne monte pas de plus de 2 points.
- Non concluant si, avec le réglage par défaut, aucun segment n'a une température > 0 (le champ temperature de chaque segment est enregistré) : on garde alors le réglage par défaut.

### Résultat du test temperature=0 (2026-12-04)

**Non adopté selon la règle** : le bloc le plus lent devient plus rapide sur **1 vidéo sur 3** seulement (C6). On garde le réglage par défaut (température 0, puis 0,2… 1,0 en cas d'échec). Mesuré sur le Xeon 8573C, 2 passages alternés, données brutes dans `results/temperature/`, résumé dans [`results/temperature/summary.md`](results/temperature/summary.md).

| Vidéo | Bloc le plus lent, `temperature=0` (passages 1 ; 2) | Bloc le plus lent, défaut (passages 1 ; 2) | Plus rapide avec 0 ? | Segments repris à température > 0 (défaut) |
|---|---|---|---|---|
| C1 | 12,0 ; 12,2 s | 11,9 ; 12,1 s | non | 1 sur 45 (bloc 6, 0,2) |
| C6 | 14,0 ; 14,3 s | 25,8 ; 23,4 s | oui | 1 sur 45 (bloc 6, 0,6 puis 0,4) |
| C9 | 11,8 ; 11,8 s | 11,7 ; 11,5 s | non | 0 sur 41 |

La clause « non concluant » ne s'applique pas : avec le réglage par défaut, des segments sont repris à une température > 0 sur C1 et C6. WER de C1 : 28,4 % avec `temperature=0` contre 29,0 % et 29,2 % par défaut (pas de hausse) ; le critère de vitesse suffit à écarter le réglage.

**Observation** : sur C6, sans repli de température, small **boucle** sur le bloc 6 (« I'll die. I'll die. … », 32 segments, taux de compression 7,7) et le WER de C6 passe de **24,0 % à 40,5 %**. Le repli détecte la boucle et recommence le passage avec plus de hasard : il **protège contre les boucles**. Les blocs lents qu'il provoque (jusqu'à 26 s) sont absorbés par le budget de 15 s par bloc de la révision de D7 (au-delà, le brouillon est abandonné quand le WAN est disponible).

### Conditions de mesure de S0-1 ter (2026-12-04)

Mesures faites par script le 2026-12-04, sur la même machine (Xeon Platinum 8573C, 2 vCPU = 1 cœur, 2 fils matériels), au commit `5ee4509` : `run_temperature.sh` puis `run_cloud.sh`. Modèles épinglés : small `Systran/faster-whisper-small@536b066`, medium `Systran/faster-whisper-medium@08e178d`, large-v3-turbo `dropbox-dash/faster-whisper-large-v3-turbo@0a363e9` (nom actuel du dépôt `mobiuslabsgmbh/faster-whisper-large-v3-turbo` utilisé par faster-whisper ; licence MIT). Données brutes : `results/cloud/` et `results/temperature/`.

Règle complétée (5 passages sur C1) : le Codespace a redémarré à 12:20 UTC sur un autre processeur (Xeon Platinum **8370C**, 2 vCPU = 1 cœur, 2 fils matériels). Le passage de `run_cloud.sh` sur C1 (8573C) ne remplit donc pas la condition « même machine » : les 5 passages sont refaits sur le 8370C par `run_cloud_reps.sh` (`results/cloud_reps/`). C6 et C9 gardent leur passage unique du 8573C, hors décision ; leurs vitesses ne se comparent pas à celles de C1.

Les résumés de `results/cloud/summary.md` et `results/cloud_reps/rescore-avant-ecoute.md` sont calculés sur les références d'avant l'écoute ; seul le résultat ci-dessous compte pour la décision.

### Résultat de S0-1 ter (2026-12-08, après l'écoute)

**Modèle Cloud retenu selon la règle : large-v3-turbo** (int8, faisceau 5, langue choisie entre fr et en, VAD, `condition_on_previous_text=False`, sans noms propres). C'est le seul candidat dont le WER médian sur C1 est ≤ 20 % ; la règle « le plus léger parmi ceux qui passent » n'a donc pas à départager. Calcul : `python rescore.py --rule cloud`, sortie brute dans [`results/cloud_reps/rescore-apres-ecoute.md`](results/cloud_reps/rescore-apres-ecoute.md) ; écoute : 19 réponses entendues, 0 « ? » (détail par vidéo plus haut).

| C1, 5 passages (Xeon 8370C) | WER après écoute : médiane [min–max] | Intervalle contient 20 % ? | Verdict | CPU s / min d'audio (médiane) | vCPU pour 2 flux | Temps par bloc : médiane / max | Mémoire max |
|---|---|---|---|---|---|---|---|
| large-v3-turbo | **19,3 %** [19,3 %–19,3 %] | non | **passe** | 109,9 | 3,7 | 51,9 / 69,4 s | 2 164–2 169 Mo |
| medium | 20,9 % [20,9 %–22,5 %] | non | ne passe pas | 95,5 | 3,2 | 44,9 / 58,8 s | 3 185–3 284 Mo |

Hors décision (un passage, Xeon 8573C) : C6 large-v3-turbo 15,2 %, medium 14,0 % ; C9 large-v3-turbo 18,9 %, medium 24,3 %.

À lire avec ces chiffres :
- **Marge faible** : 19,3 % correspond à 95 erreurs sur 493 mots de référence ; le seuil de 20 % en autorise 98. La marge est de **3 mots**. Le verdict dépend du nettoyage de la fiche : voir l'analyse de sensibilité dans les limites.
- **large-v3-turbo a donné 5 transcriptions identiques** sur C1 (min = max) : sur ces blocs, le repli de température n'a pas introduit de hasard. medium a donné 3 transcriptions différentes (deux à 20,9 %, une à 22,5 %).
- **Effet de l'écoute** : +0,2 point pour large-v3-turbo (19,1 % → 19,3 %), −0,2 point pour medium (21,1 % → 20,9 %). L'écoute ne change pas le classement.
- **Vitesse, rapportée et non décisive** (règle) : sur ce Codespace (2 vCPU = 1 cœur), un bloc de 30 s prend ≈ 52 s avec large-v3-turbo. Le Cloud **ne suit pas le temps réel** d'un seul flux sur cette machine ; il en faudrait une plus grosse (≈ 3,7 vCPU occupés en continu pour 2 flux, calcul à partir de la mesure).

### Limites de S0-1 ter

- **Bloc 5 de C1, à deux langues** : il contient la fin du passage français puis le début du passage anglais. La langue est choisie une fois par bloc entre fr et en : les deux modèles Cloud choisissent l'anglais (medium : p_fr 0,03 contre p_en 0,07 ; large-v3-turbo : 0,46 contre 0,51) et transcrivent la partie française en anglais, ce qui pèse sur le WER de C1. La règle est appliquée sans changement ; c'est la limite « langue dominante » de D1 bis. Expérience séparée : issue #48 (détection au fil du bloc avec `multilingual=True` contre langue imposée), règle écrite avant de mesurer.
- **« vCPU pour 2 flux »** : mesuré sur 2 vCPU qui partagent un seul cœur physique (2 fils matériels). Ce chiffre ne se transpose pas tel quel à une VM Cloud dont les vCPU seraient de vrais cœurs, ni d'un processeur à l'autre.
- **Écoute pas totalement à l'aveugle** : les corrections supposées des références restent visibles dans les PR #42 et #47, dans la partie S0-1 bis de ce README et dans l'historique git. La seule protection est la consigne donnée au binôme (n'ouvrir que `ecoute/FICHE-aveugle.md` et `ecoute/ecoute.tsv`).
- Un seul passage pour C6 et C9, sur une autre machine que les 5 passages de C1.
- **Mémoire au Cloud en pire cas, non mesurée** : la mémoire maximale mesurée est celle d'**un** processus qui transcrit **un** flux (large-v3-turbo : 2 164–2 169 Mo sur le 8370C, jusqu'à 2 674 Mo sur le 8573C). Si les 2 flux sont retranscrits en parallèle par deux processus, ce serait ≈ 2 × 2,7 ≈ 5,3 Go (calcul, pas mesure), sans compter PostgreSQL, Nginx et l'API. À mesurer sur la VM Cloud, avec les 2 flux en même temps.
- Une seule vidéo de décision (C1, 493 mots) : avec 3 mots de marge, une autre lecture ou une autre vidéo peut faire passer large-v3-turbo au-dessus de 20 %.
- **Sensibilité au nettoyage de la fiche d'écoute** (rapport seulement, la règle n'est pas modifiée). Le nettoyage a été décidé par Luciano et Claude (chat) après avoir vu les WER du Cloud du 4 décembre. WER médian des 5 passages de C1, en remettant certaines réponses telles que le binôme les a écrites (`python sensitivity.py`, sortie brute : [`results/cloud_reps/sensibilite-ecoute.md`](results/cloud_reps/sensibilite-ecoute.md)) :

  | Cas | large-v3-turbo : erreurs / mots, WER | Verdict | medium : erreurs / mots, WER | Verdict |
  |---|---|---|---|---|
  | a) fiche nettoyée (résultat retenu) | 95 / 493, 19,3 % | passe | 103 / 493, 20,9 % | ne passe pas |
  | b) C1-02 sans « on relève » rétabli (seule correction qui relève du jugement) | 97 / 491, 19,8 % | passe | 105 / 491, 21,4 % | ne passe pas |
  | c) C1-03 et C1-06 avec les mots hors passage du binôme (« est lente », « mégabits ») | 98 / 496, 19,8 % | passe | 106 / 496, 21,4 % | ne passe pas |
  | d) b et c ensemble | 100 / 494, **20,2 %** | **ne passe pas** | 108 / 494, 21,9 % | ne passe pas |

  Les cas **c et d comptent deux fois des mots déjà présents dans la référence** (« est … lente » et « mégabits » suivent déjà l'extrait) : ils mesurent la fragilité du résultat, pas une lecture plus juste de l'audio. Aucun des cas a, b, c ne change le verdict ; le cas d le change (aucun modèle ne passerait). large-v3-turbo a 1 à 3 mots de marge selon le cas ; medium ne passe dans aucun.

## Résultat

Campagne principale mesurée le 2026-12-01 dans un Codespace à 2 vCPU (Intel Xeon Platinum 8370C, 8 Go), faster-whisper 1.2.1 / CTranslate2 4.9.1, int8, 2 fils. Données brutes : `results/<vidéo>/<configuration>.json` (temps réel, temps CPU, langue, probabilités fr/en et texte par bloc), résumé complet : [`results/summary.md`](results/summary.md).

Code de mesure : les fichiers bruts citent le commit `172e2b9`. La branche a ensuite été rebasée sur `main` (fusion de S0-2 à S0-4) : ce commit est devenu `f421db6`, avec un dossier du spike identique (`git diff 172e2b9 f421db6 -- spikes/s0-1b-whisper-corrections` est vide ; seul `.gitignore` a changé).

**Règle appliquée (inchangée) : aucune configuration ne passe la règle sur C1.** Toutes échouent sur le WER (≥ 27,2 %) ; certaines échouent aussi sur la vitesse.

### C1 — décision

| Configuration | Médiane temps/durée | p95 | Bloc le plus lent | WER | Mémoire max | S0-1 (même modèle, même faisceau) : p95 / WER |
|---|---|---|---|---|---|---|
| base, beam 1 | 0,21 | 0,45 | 14,8 s | 45,2 % | 513 Mo | 0,89 / 40,2 % |
| base, beam 5 | 0,29 | 0,46 | 14,2 s | 36,5 % | 568 Mo | 0,22 / 39,6 % |
| small, beam 1 | 0,49 | 1,31 | **47,4 s** (bloc 1) | 27,2 % | 1 276 Mo | 4,85 / 40,8 % |
| small, beam 5 | 0,63 | 0,67 | 20,5 s | **27,2 %** | 1 271 Mo | 5,64 / 38,5 % |
| small, beam 1, sans noms propres | 0,48 | **0,49** | 14,9 s | 29,0 % | 1 229 Mo | — |
| small français, beam 1 | 0,60 | 3,00 | 112,4 s (bloc 1) | 47,1 % | 1 126 Mo | — |
| small français, beam 5 | 0,85 | 3,95 | 126,7 s (bloc 1) | 48,1 % | 1 181 Mo | — |

### C6 et C9 — robustesse, hors décision

| Configuration | C6 : p95 / bloc le plus lent / WER | C9 : p95 / bloc le plus lent / WER |
|---|---|---|
| base, beam 1 | 0,47 / 14,5 s / 38,7 % | 0,93 / 29,6 s / 58,6 % |
| base, beam 5 | 0,72 / 26,3 s / 38,9 % | 0,55 / 17,9 s / 46,5 % |
| small, beam 1 | 0,64 / 20,5 s / **20,6 %** | 1,46 / 52,5 s / 31,8 % |
| small, beam 5 | 0,73 / 22,9 s / 21,4 % | 0,57 / 17,3 s / 30,0 % |
| small, beam 1, sans noms propres | 1,11 / 39,9 s / 24,8 % | **0,44** / 13,1 s / 29,6 % |
| small français, beam 1 | 0,50 / 15,3 s / 41,3 % | 2,73 / 84,8 s / 52,9 % |
| small français, beam 5 | 1,12 / 35,8 s / 24,8 % | 2,06 / 71,0 s / 37,2 % |

S0-1 sur les mêmes vidéos (WER) : C6 31,0 à 42,0 %, C9 35,2 à 62,2 %.

### Ce qui a changé par rapport à S0-1

1. **Langue** : le choix entre fr et en seulement supprime les erreurs de S0-1. Dans les trois vidéos, base et small transcrivent le paragraphe « Afrique » en français et le passage anglais en anglais, alors que la détection libre, notée à côté, choisit encore le yoruba (`yo`) ou le créole haïtien (`ht`) sur ces blocs (tableaux par bloc dans `results/summary.md`).
2. **Boucles** : avec base et small, la plupart des blocs ne bouclent plus. Le WER de small sur C1 passe de 38,5 % à 27,2 % (beam 5) et de 40,8 % à 27,2 % (beam 1).
3. **Mais le français reste trop mal transcrit** : sur les blocs 0 à 4 de C1 (français seul, 390 des 510 mots), small fait 21,5 à 23,9 % de WER, comme dans S0-1 (21 à 23 %). Base reste vers 38-41 %.
4. **Noms propres (`hotwords`)** : effet seul sur C1 (small, beam 1, avec et sans) : WER 27,2 % contre 29,0 %, soit moins de 2 points gagnés. Ils semblent aussi coûter en vitesse, mais pas de façon constante : sur C1 et C9, le bloc 1 prend 47,4 et 52,5 s avec noms propres, contre 14,5 et 13,1 s sans ; sur C6, c'est l'inverse (bloc 6 : 39,9 s sans noms propres). Avec le small français, ils provoquent une vraie boucle (« Bafoussam, Edouala » répété 24 fois dans le bloc 1 de C1).
5. **Small affiné en français** : sur toutes les vidéos et tous les blocs, il donne au français une probabilité de 1,00, y compris pour le passage anglais. La règle fr/en ne peut donc pas l'aider, et il boucle souvent. C'est la configuration la plus lente et la moins précise sur C1.

### Échecs de vitesse

Avec 6 blocs par vidéo, le p95 est interpolé entre les deux blocs les plus lents : il vaut presque le **maximum**. Un seul bloc lent suffit à faire échouer une configuration.
- **Faisceau 1** : les échecs viennent de **blocs isolés**. Small beam 1 sur C1 : un seul bloc au-dessus de 0,5 (bloc 1, 47,4 s ; le 2e pire est à 0,50). De même sur C9 (52,5 s, bloc 1) et, sans noms propres, sur C6 (39,9 s, bloc 6). Le texte final de ces blocs lents ne contient pas de répétition. Cause probable, **non vérifiée** : faster-whisper refait le décodage (à température plus élevée) quand un essai est jugé mauvais, ce qui multiplie le temps sans changer le texte final.
- **Faisceau 5 et small français** : ce n'est **pas** un bloc isolé. Small beam 5 dépasse 0,5 sur ses 6 blocs de C1 (médiane 0,63) : il est trop lent partout sur cette machine. Le small français dépasse sur 3 à 5 blocs sur 6.

### Fils de calcul et machine (mesuré le 2026-12-04)

Small, beam 1, sans noms propres, sur C1, avec 1 fil puis 2 fils, en deux passages alternés (`run_threads.sh`, `results/threads/`).

| Fils | Temps/durée par bloc : médiane, p95 (2 passages) | CPU s par minute d'audio | Temps CPU / temps réel |
|---|---|---|---|
| 1 | 0,35–0,36 ; 0,36–0,38 | 20,5–20,6 | 0,99–1,00 |
| 2 | 0,35 ; 0,36–0,37 | 22,7–22,8 | 1,10 |

- **Un 2e fil n'accélère pas Whisper** : même temps réel par bloc (≈ 10,5 s), et 10 % de CPU en plus.
- Explication probable : le Codespace du 4 décembre a tourné sur un autre processeur (Xeon Platinum **8573C**) dont les 2 vCPU sont **1 cœur physique avec 2 fils matériels** (hyperthreading : les deux fils se partagent les mêmes unités de calcul ; `results/threads/machine.txt`). La topologie de la machine du 1er décembre (8370C) n'a pas été notée ; une autre instance 8370C, le 4 décembre après-midi, a elle aussi 2 fils matériels par cœur (`results/cloud_reps/machine.txt`), ce qui rend probable la même situation le 1er décembre, sans le prouver.
- **Le temps dépend de la machine** : la transcription est identique au mot près à celle de la campagne, mais les blocs prennent ≈ 10,5 s sur le 8573C contre ≈ 14,3 s sur le 8370C (médiane 0,35 contre 0,48). Les mesures de vitesse ne se comparent que sur la même machine ; les VM de démo devront être mesurées elles-mêmes.

### Budget CPU d'un Edge à 2 vCPU pour un flux C1 (estimation, pas une mesure en parallèle)

Aucun modèle n'est retenu. On prend small, beam 1, sans noms propres, langue fr/en, VAD : la configuration la plus rapide parmi les small. Pour ne pas mélanger deux processeurs, l'addition se fait sur la machine du 1er décembre (8370C), où ont été faits S0-4 et la campagne principale :

| Poste | s de CPU par minute de flux | Source |
|---|---|---|
| Whisper small, beam 1, sans noms propres, 2 fils | 27,3 | cette campagne, C1 |
| ffmpeg `veryfast`, 360p + 480p | 41,5 | S0-4, C1 |
| **Total** | **68,8 sur 120 disponibles (≈ 57 %)** | addition |

**Ce n'est pas une mesure en parallèle.** Les deux mesures ont été faites l'une sans l'autre, et l'addition est optimiste :
- si les 2 vCPU sont deux fils d'un même cœur (comme sur le 8573C), deux tâches simultanées vont chacune moins vite que seules ;
- Whisper seul prend déjà ≈ 14,3 s par bloc de 30 s sur cette machine (médiane ; 14,9 s au pire), soit au ras d'un budget de 15 s par bloc. Avec ffmpeg en même temps, ce budget serait probablement dépassé ;
- le reste du nœud (envoi, buffer, agents de mesure) n'est pas compté.

Pour indication, sur le 8573C, Whisper seul (1 fil) prend 20,6 s de CPU par minute et ≈ 10,5 s par bloc ; ffmpeg n'y a pas été mesuré. Seule une mesure en parallèle, sur les VM de démo, dira si un Edge à 2 vCPU tient un flux C1.

### Limites
- 6 blocs par vidéo (vidéos de 3 min 30) : p95 ≈ maximum. Choix validé par Luciano dans S0-1 et repris ici.
- Références corrigées **sans écoute** : une erreur de référence compte comme une erreur du modèle. Fiche d'écoute et recalcul sans Whisper : `ecoute/` (voir ci-dessous).
- Un seul passage par configuration dans la campagne principale ; deux processeurs différents selon le jour.
- Les noms propres donnés sont seulement ceux d'un vrai déploiement (consigne) ; Garoua, Bertoua et Buea, qui gênaient S0-1, n'y sont pas.
