# S6-4 — WER selon la taille du modèle Whisper ; effet du VAD sur le CPU et l'énergie

Issue #37. Décisions liées : D7 (modèles), D8 (énergie). Lieu choisi par Luciano le 2026-12-23 : son Codespace 4 cœurs / 16 Go, avec les vidéos préparées `cam1.mp4` et `cam2.mp4` (option 1).

> **Statut de la règle : proposée, à valider par Luciano avant la mesure.** Elle suit la liste de contrôle de `docs/PROTOCOLE.md`. Une fois validée, elle n'est plus modifiée ; ce qui serait ajouté ensuite est daté et séparé, comme dans S0-1 ter.

## Questions

1. **Taille du modèle de l'Edge.** Le brouillon de l'Edge utilise small (D7, révision du 2026-12-04). Un modèle plus léger (base, tiny) donnerait-il un brouillon presque aussi bon pour moins de CPU, donc moins d'énergie ?
2. **VAD.** Le VAD (Silero, filtre de faster-whisper) saute les passages sans voix. Que change-t-il au CPU, à l'énergie et au WER, sur l'Edge (small) et au Cloud (large-v3-turbo) ?
3. **Cloud.** WER de medium et de large-v3-turbo avec des intervalles, en rapport seulement : turbo a déjà été retenu par la règle de S0-1 ter.

Notion : le **VAD** (*voice activity detection*, détection d'activité vocale) repère les moments où quelqu'un parle. Whisper ne traite alors que ces moments, ce qui économise du calcul sur les silences, et évite des phrases inventées sur du bruit.

## Configurations (écrites avant la mesure)

Réglages communs à toutes : faster-whisper en int8, **2 fils** (un Edge a 2 vCPU ; le processus de retranscription du Cloud aussi, comme dans S3-0), langue choisie entre fr et en puis imposée, `condition_on_previous_text=False`, sans noms propres, repli de température par défaut. Ce sont les réglages de D7.

| Configuration | Modèle (révision épinglée) | Faisceau | VAD | Rôle |
|---|---|---|---|---|
| `tiny_vad` | `Systran/faster-whisper-tiny@d90ca5f` | 1 | oui | Edge, candidat |
| `base_vad` | `Systran/faster-whisper-base@ebe41f7` | 1 | oui | Edge, candidat |
| `small_vad` | `Systran/faster-whisper-small@536b066` | 1 | oui | **Edge, réglage actuel** |
| `small_sans_vad` | idem | 1 | non | Edge, effet du VAD |
| `medium_vad` | `Systran/faster-whisper-medium@08e178d` | 5 | oui | Cloud, rapport |
| `turbo_vad` | `dropbox-dash/faster-whisper-large-v3-turbo@0a363e9` | 5 | oui | **Cloud, réglage actuel** |
| `turbo_sans_vad` | idem | 5 | non | Cloud, effet du VAD |

Révisions complètes dans `transcrire.py`. Licences : MIT pour les cinq modèles.

## Méthode

- **Vidéos** : `cam1.mp4` (C1) et `cam2.mp4` (C6), les fichiers des essais de S6. Leur empreinte est contrôlée contre `experiments/videos.md` avant toute mesure ; une empreinte différente arrête la campagne.
- **Blocs** : audio en 16 kHz mono, découpé en blocs de 30 s, comme la sortie audio de l'Edge (S1-a). C1 donne 8 blocs (210 s), C6 8 blocs (224 s).
- **Passages** : **5 passages**. Dans chaque passage, les 7 configurations passent dans un **ordre tiré** (graine 20261223 + numéro du passage), différent d'un passage à l'autre : c'est l'alternance de D10. Une configuration traite les deux vidéos de suite, dans un processus neuf (mémoire maximale isolée).
- **Même machine, même commit** pour toute la campagne. Processeur, cœurs, mémoire et commit sont relevés dans `plan.json`.
- **Rien ne tourne à côté** pendant la campagne (pas d'autre essai dans le Codespace).

## Définitions (écrites avant la mesure)

- **WER d'un passage** : sur la vidéo entière (texte de tous les blocs mis bout à bout), contre la référence **corrigée après l'écoute à l'aveugle** (`references/C1.txt` et `C6.txt` de S0-1 bis, corrigées par `ecoute/ecoute.tsv`, via `experiments/analyseur/utile.py`), avec la même normalisation que S0-1 (minuscules, ponctuation retirée, nombres en lettres). En %.
- **Blocs mesurés** (temps, CPU, énergie) : tous sauf le premier (chauffe : chargement des poids en mémoire) et sauf un dernier bloc de moins de 29,5 s (incomplet). Le WER, lui, utilise tous les blocs.
- **CPU** : secondes de CPU (utilisateur + système, tous les fils) par minute d'audio, sur les blocs mesurés.
- **Énergie** : joules **au-dessus du repos** par minute d'audio, selon les deux modèles de `energie.py` (Cloud Carbon Footprint et Boavizta), pour la machine de la mesure. Pour chaque bloc : utilisation u = CPU du bloc / (durée du bloc × vCPU de la machine), puis (P(u) − P(0)) × durée du bloc. C'est une **estimation par modèle**, pas une mesure de courant (pas de RAPL dans une VM, D8). Elle est rapportée, pas décisive : les deux modèles croissent avec u, donc ils classent les configurations comme le CPU.
- **Temps d'un bloc** : p95 du temps réel des blocs mesurés. Rapporté (budget de 15 s du brouillon, D7), pas décisif ici : la machine de mesure n'est pas un Edge à 2 vCPU.
- **Résumé** sur les 5 passages : moyenne, médiane, minimum, maximum, et **intervalle à 95 % de la moyenne par bootstrap sur les passages entiers** (10 000 tirages, graine 20261223), comme le prévoit D10.
- **Différence entre deux configurations** : calculée passage par passage (les deux configurations du même passage), puis résumée de la même façon. Elle est en **points de WER** (WER de A − WER de B).

## Règle de décision (proposée, à valider avant la mesure)

Tolérance commune : **2 points de WER**, la même que la règle `temperature=0` de S0-1 ter. Vidéo de décision : **C1**, comme dans S0-1. **C6 est toujours regardée** : une dégradation nette sur C6 empêche un changement.

**1. VAD, décidé séparément pour l'Edge (small) et pour le Cloud (turbo).** d = WER avec VAD − WER sans VAD, sur C1.
- Borne basse de l'intervalle de d **> 2 points** : le VAD dégrade nettement le WER, il est **retiré** pour ce rôle.
- Borne haute **≤ 2 points** : **VAD gardé**. La différence de CPU et d'énergie est rapportée avec son intervalle. Si C6 se dégrade de plus de 2 points (borne basse), c'est écrit dans le résultat.
- Sinon (l'intervalle contient 2 points) : **non concluant**, VAD gardé (réglage actuel).

**2. Taille du modèle de l'Edge.** Pour chaque candidat plus léger (tiny, base), d = WER du candidat − WER de small. Un candidat **passe** si, à la fois :
- borne haute de d sur C1 **≤ 2 points** ;
- borne basse de d sur C6 **≤ 2 points** (pas de dégradation nette sur C6) ;
- borne haute de la différence de CPU sur C1 **< 0** (il coûte vraiment moins).

Si un candidat ou plus passe, **le plus léger** remplace small pour le brouillon de l'Edge. Sinon, **small est gardé**. Si aucun ne passe mais qu'un intervalle de C1 contient 2 points, le résultat est déclaré **non concluant** et small est gardé.

**3. Cloud : rapport seulement.** turbo − medium sur C1 et C6, avec intervalles. Pas de nouvelle décision : turbo a été retenu par la règle de S0-1 ter, et la revoir après avoir vu de nouveaux chiffres serait décider après coup.

Liste de contrôle du protocole :
- [x] tolérance chiffrée : 2 points de WER ; CPU « moins cher » = intervalle de la différence entièrement sous 0 ;
- [x] passages et résumé : 5 passages alternés, moyenne et intervalle par bootstrap sur les passages ;
- [x] références : après l'écoute à l'aveugle (`ecoute.tsv` nettoyé du 2026-12-08) ;
- [x] toutes les vidéos regardées : C6 bloque un changement si elle se dégrade nettement ;
- [x] cas non concluant : réglage actuel gardé (VAD, small).

## Limites déclarées avant la mesure

1. **Une seule vidéo de décision**, et des passages presque déterministes : l'intervalle sur 5 passages traduit la part de hasard du décodage (repli de température), pas l'incertitude liée au choix des mots d'une vidéo. Il peut être très étroit, voire réduit à un point.
2. **La machine n'est pas un Edge** : le Codespace a 4 vCPU (les configurations n'en utilisent que 2) et un autre processeur que les VM de la campagne, peut-être. Les rapports entre configurations sont la grandeur utile ; les valeurs absolues ne valent que pour cette machine.
3. **Énergie estimée par modèle**, sur l'utilisation du CPU, pas mesurée.
4. **C9 n'est pas mesurée** : elle n'est pas dans les essais de S6.

## Comment lancer (Codespace de Luciano, 4 cœurs / 16 Go)

Prérequis :
1. Être sur `main` à jour, après la fusion de cette PR : `git checkout main && git pull`.
2. Copier les vidéos préparées le 2026-12-23 dans `camera/videos/` du Codespace (glisser-déposer dans l'explorateur de VS Code, ou `scp`). **Ne pas les préparer de nouveau** : l'empreinte changerait. Contrôle : `sha256sum camera/videos/cam1.mp4 camera/videos/cam2.mp4` doit donner les deux empreintes de `experiments/videos.md`.
3. `sudo apt-get update && sudo apt-get install -y ffmpeg` si `ffmpeg -version` échoue.
4. `uv sync --extra edge --extra experiences`.

Lancement, en une commande (rien d'autre ne doit tourner pendant la mesure) :

```bash
uv run python spikes/s6-4-modeles-vad/campagne.py camera/videos/cam1.mp4 camera/videos/cam2.mp4 2>&1 | tee s6-4.log
```

- Les cinq modèles sont téléchargés au premier passage (≈ 3 Go). Si le téléchargement échoue sur `cas-server.xethub.hf.co`, relancer avec `HF_HUB_DISABLE_XET=1` devant la commande.
- **Durée estimée, non mesurée** : environ 3 h, d'après la vitesse de turbo dans S0-1 ter (≈ 52 s par bloc sur un cœur). Les configurations avec turbo et medium prennent l'essentiel du temps. Garder le Codespace actif (son délai d'inactivité par défaut est de 30 min : le porter à 4 h dans les paramètres de GitHub, Codespaces, « Default idle timeout »).
- En cas d'arrêt, relancer la commande : une nouvelle campagne repart de zéro dans un nouveau dossier. Une campagne interrompue n'est pas analysée.

Sortie : `spikes/s6-4-modeles-vad/results/<horodatage>/`, avec :
- `plan.json` : machine, commit, ordre des passages ;
- `p1/` … `p5/` : un JSON par vidéo et par configuration (temps, CPU et texte de chaque bloc) ;
- `analyse/resultats.md` : résultats et décisions, sans l'énergie.

Les blocs audio sont supprimés à la fin ; aucune vidéo ni aucun son n'est versionné.

Pour renvoyer les résultats (ils sont petits, quelques centaines de Ko) :

```bash
git checkout -b exp/37-s6-4-resultats
git add spikes/s6-4-modeles-vad/results s6-4.log
git commit -m "exp: résultats bruts de S6-4"
git push -u origin exp/37-s6-4-resultats
```

Puis prévenir l'agent B. Il ajoute l'énergie (description de la machine à partir de `plan.json`, avec `profil_boavizta.py`), rédige le résultat et ouvre la PR.

## Analyse seule (sans relancer Whisper)

```bash
uv run python spikes/s6-4-modeles-vad/analyser.py spikes/s6-4-modeles-vad/results/<horodatage> \
    --machines machines.toml --noeud codespace
```

`machines.toml` suit le format de `observability/energie/machines.exemple.toml`.
