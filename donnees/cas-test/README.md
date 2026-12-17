# Cas limites du son (B7, S1-7)

Le script `fabriquer_cas_test.sh` fabrique avec ffmpeg, à partir de nos vidéos C1, C6 et C9, les cas de D1 bis qui manquent : **sans piste son**, **longs silences**, **bruit ajouté**. Les fichiers produits restent **hors Git** ; seules leurs empreintes SHA-256 sont versionnées, dans [`../videos/empreinte-sha-256.md`](../videos/empreinte-sha-256.md).

## Lancer

Depuis la racine du dépôt, avec les vidéos téléchargées (lien dans [`../videos/videos-test.md`](../videos/videos-test.md)) :

```bash
donnees/cas-test/fabriquer_cas_test.sh ~/cas-test ~/videos/C1-webcam-piece-calme.mp4 ~/videos/C6-telephone-vertical-piece-bruyante.MOV ~/videos/C9-telephone-vertical-voix-lointaine.mov
```

Le script affiche à la fin un tableau Markdown (sources et fichiers produits, avec leur SHA-256), à coller dans `donnees/videos/empreinte-sha-256.md`. Vérifier d'abord que les empreintes des sources sont celles déjà listées dans ce fichier.

## Les trois cas, pour chaque source

| Fichier | Contenu | Ce qu'on vérifie avec (D1 bis, contrat F3) |
|---|---|---|
| `<nom>-sans-son.mp4` | Vidéo seule, recopiée sans réencodage | Pas de piste son : `audio` = `false`, aucun bloc, branche son non lancée |
| `<nom>-silences.mp4` | 60 s de silence insérées à 30 s et à 120 s du fichier source, image figée pendant le silence | Blocs sans voix : `voix` = `false`, Whisper sauté, bloc quand même envoyé |
| `<nom>-bruit.mp4` | Bruit rose ajouté, 10 dB sous le niveau moyen de la piste ; vidéo recopiée | Son peu audible : `logprob` plus bas, pour fixer plus tard le seuil « incertain » |

Choix faits, à discuter si besoin :

- **Silences insérés, rien de retiré** : tout ce qui est dit dans la source reste dans le fichier, donc la référence du WER reste la même.
- **60 s** : la découpe en blocs de 30 s de l'Edge dépend du moment où il commence à lire la caméra ; 60 s de silence contiennent toujours au moins un bloc entier, où que tombe la découpe.
- **Bruit rose** : plus proche d'un bruit de pièce que le bruit blanc (plus d'énergie dans les graves). **10 dB** sous le niveau moyen : un niveau intermédiaire, ni négligeable ni couvrant. Le niveau moyen est celui de toute la piste, pauses comprises, donc le rapport parole / bruit réel pendant la parole est un peu meilleur que 10 dB. C9 est déjà enregistrée dans une pièce bruyante : son cas bruit cumule les deux.

Réglages, par variables d'environnement :

| Variable | Défaut | Effet |
|---|---|---|
| `SILENCES` | `30 120` | Positions des silences, en secondes du fichier source, croissantes |
| `SILENCE_S` | `60` | Durée de chaque silence |
| `BRUIT_SNR_DB` | `10` | Écart entre le niveau moyen de la piste et celui du bruit, en dB |

## Reproductible

Le bruit est tiré avec une graine fixe et x264 travaille avec un nombre de fils fixe (le nombre de fils change le fichier produit). Avec la même version de ffmpeg (affichée par le script) et les mêmes sources, on obtient les mêmes fichiers sur toute machine. Une autre version de ffmpeg peut donner d'autres octets, donc d'autres empreintes : refaire le tableau dans ce cas.

## Tests

`tests/test_cas_test.py` lance le script sur une mire de 40 s tournée comme une vidéo de téléphone : silences aux bons endroits et son aligné sur l'image, rotation appliquée, niveau du bruit, vidéo sans son identique à celle de la source, tableau des empreintes juste, même résultat sur un seul cœur, réglages invalides refusés.
