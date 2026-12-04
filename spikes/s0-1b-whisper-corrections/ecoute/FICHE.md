# Fiche d'écoute — références de WER (S0-1 et S0-1 bis)

Générée par `ecoute/make_sheet.py`. **But** : vérifier à l'oreille ce qui a vraiment été dit dans les passages où la référence est douteuse. Les références ont été corrigées sans écoute (S0-1) ; une erreur de référence compte comme une erreur du modèle.

**Comment faire**
1. Ouvrir la vidéo (dossier Drive des vidéos de test, voir `donnees/videos/` ; vérifier son SHA-256) et aller à l'horodatage indiqué (± 5 s : il vient d'une transcription automatique).
2. Écouter le passage, deux fois si besoin, **sans regarder d'abord les transcriptions**.
3. Écrire ce qui est entendu, mot pour mot (hésitations et reprises comprises), dans la colonne `entendu` de `ecoute/ecoute.tsv`, pour la même ligne (`id`). Laisser vide si la référence actuelle est exacte. Écrire `?` si c'est inaudible.
4. Lancer `python rescore.py` (et `python rescore.py --results ../s0-1-whisper-cpu/results` pour S0-1) : le WER est recalculé à partir des transcriptions enregistrées, sans relancer Whisper.

Statut : **corrigé** = la référence s'écarte déjà du texte écrit (correction faite sans écoute) ; **laissé** = la référence suit le texte écrit, mais les modèles entendent autre chose.

## C1

| id | Heure (vidéo) | Statut | Référence actuelle | Texte écrit d'origine | medium (fr imposé) | small, faisceau 5 (S0-1 bis) |
|---|---|---|---|---|---|---|
| C1-01 | 1:07 | corrigé | une autre en quatre cent quatre-vingts pixels | quatre cent vingt pixels | en 360 pixels une autre en 480 pixels de hauteur Seul l'essentiel | 360 pixels une autre en 480 pixels de route 1 Seul l'essentiel |
| C1-02 | 2:11 | corrigé | Enfin, pour mesurer tout cela avec précision, on relève | Enfin, il faut mesurer tout cela avec précision. On relève | redémarrer en quelques minutes Enfin pour mesurer tout cela avec précision on relève la latence la mémoire | redémarrer en quelques minutes Enfin pour mesurer tout cela avec précision on relève la latence la mémoire |
| C1-03 | 0:40 | corrigé | serait coûteux quand la connexion | serait coûteux car la connexion | siège c'est-à-dire à Yaoundé serait coûteux quand la connexion Internet est parfois lente | siège c'est-à-dire à Yaoundé serait coûteux quand la connexion internet est parfois lente |
| C1-04 | 0:56 | laissé | écoute la parole dans les vidéos d'enregistrement | (identique) | Comment L'ordinateur de l'agence écoute la parole dans les vidéos dans l'enregistrement transforme cette parole en | Comment L'ordinateur de l'agence écoute la parole dans les biais Transformer cette parole en |
| C1-05 | 2:36 | laissé | une école à Bertoua ou une station | (identique) | Un hôpital à Garoua une école à Bertois une station de radio à | (absent de la transcription small) |
| C1-06 | 1:38 | laissé | Avec un débit de cinq | (identique) | de données en attente Avec un début de 5 Mbps le | de données en attente Avec un début de 6 Mbps le |

## C6

| id | Heure (vidéo) | Statut | Référence actuelle | Texte écrit d'origine | medium (fr imposé) | small, faisceau 5 (S0-1 bis) |
|---|---|---|---|---|---|---|
| C6-01 | 0:23 | corrigé | illustrer ceci avec | illustrer tout ceci avec | condition d'enregistrement Nous allons illustrer ceci avec un petit exemple Imaginons | condition d'enregistrement Nous allons Et maintenant il y serait ceci avec un petit exemple |
| C6-02 | 1:24 | corrigé | comme les lettres | comme des lettres | d'attente sur le disque comme les lettres dans une boîte Dès | (absent de la transcription small) |
| C6-03 | 2:20 | corrigé | Enfin, pour mesurer tout cela avec précision, on relève | Enfin, il faut mesurer tout cela avec précision. On relève | redémarrer en quelques minutes Enfin pour mesurer tout cela avec précision on relève l'adaptance la mémoire | redémarrer en quelques minutes Enfin pour mesurer tout cela avec précision On relève la latence la mémoire |
| C6-04 | 1:46 | laissé | Avec un débit de cinq | (identique) | de données en attente avec un débit de 5 Mbps Le | de données en attente Avec un débit de 5 Mbps le |

## C9

| id | Heure (vidéo) | Statut | Référence actuelle | Texte écrit d'origine | medium (fr imposé) | small, faisceau 5 (S0-1 bis) |
|---|---|---|---|---|---|---|
| C9-01 | 0:05 | corrigé | présenter notre projet scolaire | présenter un projet scolaire | de l'Univers allons vous présenter notre projet scolaire Notre projet se nomme | de l'économie pendant que vous vous présentez notre projet scolaire Notre projet |
| C9-02 | 0:09 | corrigé | système d'analyse des vidéos | système d'analyse vidéo | écrit pour tester notre système d'analyse des vidéos Notre but est de | pour tester notre système d'analyse les vidéos Notre but est de |
| C9-03 | 1:12 | corrigé | une autre en quatre cent quatre-vingts pixels | quatre cent vingt pixels | en 360 pixels une autre en 480 pixels de hauteur L'essentiel est | en 360 pixels une autre en 480 pixels de hauteur L'essentiel est |
| C9-04 | 1:12 | corrigé | L'essentiel est envoyé au siège (Yaoundé). | Seul l'essentiel est envoyé au siège (Yaoundé). | pixels de hauteur L'essentiel est envoyé au siège de Yaoundé Quand le réseau tombe | pixels de hauteur L'essentiel est envoyé au serge yaoundé Quand le réseau tombe |
| C9-05 | 1:29 | corrigé | comme les lettres | comme des lettres | d'attente sur le disque comme les lettres dans une boîte Dès | (absent de la transcription small) |
| C9-06 | 2:21 | corrigé | tout doit être redémarré | tout doit redémarrer | jour de la démonstration tout doit être redémarré en quelques minutes Enfin | jour de la démonstration tout doit être redimarré en quelques minutes Enfin |
| C9-07 | 2:27 | corrigé | On retrouve, on relève la latence | On relève la latence | tout cela avec précision On retrouve on relève la latence la mémoire utilisée le | tout cela Démarche avec précision On retrouve on relève la latence la mémoire utilisée le |
| C9-08 | 1:39 | laissé | représente trente-cinq mégaoctets | (identique) | coupure de 2 minutes représente 3 35 Mbps de données en attente | coupure de 2 minutes représente 3 35 Mbps au tête de données en attente |
| C9-09 | 1:48 | laissé | Avec un débit de cinq | (identique) | de données en attente Avec un début de 5 Mbps le | de données en attente Avec un début de 5 mégabits par seconde |
