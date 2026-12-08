# Empreinte SHA-256 des vidéos

|ID|Fichier|SHA-256|
|--|------|-------|
|C1|C1-webcam-piece-calme.mp4|02e7b7344b44039572f6ffdd98650bc18a693ad989195c1e822882b5fdeeb3d2|
|C6|C6-telephone-vertical-piece-bruyante.MOV|0fd1ea1aaa3528e0dd0f36d17cc5fe07b113e4e97c479743210fb16e7b0cf27d|
|C9|C9-telephone-vertical-voix-lointaine.mov|e1bb828aa699fcb5158717e53be10d40dfcc43be641be4be311d8201dd106af1|

Les empreintes sont identiques à celles enregistrées par S0-1 (`spikes/s0-1-whisper-cpu/results/videos.txt`).

Pour vérifier une empreinte, depuis le dossier qui contient la vidéo téléchargée : sous Linux, `sha256sum C1-webcam-piece-calme.mp4` ; sous Windows (PowerShell), `Get-FileHash .\C1-webcam-piece-calme.mp4 -Algorithm SHA256` (Windows affiche l'empreinte en majuscules : la casse ne compte pas). Les 64 caractères doivent être identiques à ceux du tableau.
