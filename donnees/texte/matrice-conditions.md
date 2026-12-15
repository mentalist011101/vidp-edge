# MATRICE DES CONDITIONS D'ENREGISTREMENT

Les appareils utilisés ici seront notamment le téléphone (en position verticale et horizontale) et la webcam de l'ordinateur.

|ID|Appareil|Condition|État|
|--|--------|---------|----|
|C1|Webcam|Pièce calme|Enregistrée (`C1-webcam-piece-calme.mp4`)|
|C2|Téléphone|Vertical, Pièce calme|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C3|Téléphone|Horizontal, Voix lointaine|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C4|Téléphone|Horizontal, Pièce calme|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C5|Webcam|Voix lointaine|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C6|Téléphone|Vertical, Pièce bruyante|Enregistrée (`C6-telephone-vertical-piece-bruyante.MOV`)|
|C7|Téléphone|Vertical, Lecture rapide|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C8|Webcam|Pièce bruyante|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C9|Téléphone|Vertical, Voix lointaine|Enregistrée (`C9-telephone-vertical-voix-lointaine.mov`)|
|C10|Téléphone|Horizontal, Lecture rapide|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C11|Téléphone|Horizontal, Pièce bruyante|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|
|C12|Webcam|Lecture rapide|Non enregistrée (pas prévue pour l'instant, décision de Luciano)|

Les fichiers enregistrés sont sur le Drive de l'équipe (hors Git) ; lien et empreintes SHA-256 dans `donnees/videos/` (PR #57).

## Cas fabriqués avec ffmpeg (prévus par S1-7, issue #14)

Aucune nouvelle vidéo n'est enregistrée pour l'instant. En plus de C1, C6 et C9, S1-7 prévoit de fabriquer par script, avec ffmpeg, à partir de ces trois vidéos, les cas de test qui manquent :

- vidéo **sans piste son** ;
- **longs silences insérés** dans l'audio ;
- **bruit ajouté** à l'audio.

Le script sera versionné, et les empreintes SHA-256 des sources et des fichiers produits seront listées.
