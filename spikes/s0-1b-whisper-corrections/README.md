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

## Résultat
_À compléter._
