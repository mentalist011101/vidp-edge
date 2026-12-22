# Empreinte SHA-256 des vidéos

|ID|Fichier|SHA-256|
|--|------|-------|
|C1|C1-webcam-piece-calme.mp4|02e7b7344b44039572f6ffdd98650bc18a693ad989195c1e822882b5fdeeb3d2|
|C6|C6-telephone-vertical-piece-bruyante.MOV|0fd1ea1aaa3528e0dd0f36d17cc5fe07b113e4e97c479743210fb16e7b0cf27d|
|C9|C9-telephone-vertical-voix-lointaine.mov|e1bb828aa699fcb5158717e53be10d40dfcc43be641be4be311d8201dd106af1|

Les empreintes sont identiques à celles enregistrées par S0-1 (`spikes/s0-1-whisper-cpu/results/videos.txt`).

Pour vérifier une empreinte, depuis le dossier qui contient la vidéo téléchargée : sous Linux, `sha256sum C1-webcam-piece-calme.mp4` ; sous Windows (PowerShell), `Get-FileHash .\C1-webcam-piece-calme.mp4 -Algorithm SHA256` (Windows affiche l'empreinte en majuscules : la casse ne compte pas). Les 64 caractères doivent être identiques à ceux du tableau.

## Cas de test (S1-7)

Cas de test fabriqués le 2026-12-22 avec ffmpeg version 9.1-full_build-www.gyan.dev ;
SILENCES="30 120" SILENCE_S=60 BRUIT_SNR_DB=10.

|Cas|Fichier|SHA-256|
|---|-------|-------|
|source|C1-webcam-piece-calme.mp4|02e7b7344b44039572f6ffdd98650bc18a693ad989195c1e822882b5fdeeb3d2|
|sans-son|C1-webcam-piece-calme-sans-son.mp4|cb2bb85cd77524daa025ea13d794cd5f6a3e595a53b3c3ded151b72eb314cf93|
|silences|C1-webcam-piece-calme-silences.mp4|b7fc10cac9f7449acf7504214dc718fe4284fc434aa10e7444a5a2e6d97ec95f|
|bruit|C1-webcam-piece-calme-bruit.mp4|8caa44d4c539d09d743a0930630b82ccdd21461454e4f183d0a390952bdd2300|
|source|C6-telephone-vertical-piece-bruyante.MOV|0fd1ea1aaa3528e0dd0f36d17cc5fe07b113e4e97c479743210fb16e7b0cf27d|
|sans-son|C6-telephone-vertical-piece-bruyante-sans-son.mp4|5d59832a8c1979af517250ebed698cc620f9d4237ee223818685da8be17d1852|
|silences|C6-telephone-vertical-piece-bruyante-silences.mp4|8d78ffed5ff63e86a1651981f45729f2e0554b21c09af35b09b8810233318a6c|
|bruit|C6-telephone-vertical-piece-bruyante-bruit.mp4|88ee096da6b33790fa61ee2bd0714f98b4593aa0d487cdf24e587bf405836aed|
|source|C9-telephone-vertical-voix-lointaine.mov|e1bb828aa699fcb5158717e53be10d40dfcc43be641be4be311d8201dd106af1|
|sans-son|C9-telephone-vertical-voix-lointaine-sans-son.mp4|258e2d8a7a3f453f3f5f528d5e99b02b81c2b503a22b8e0726373ae4258c3fff|
|silences|C9-telephone-vertical-voix-lointaine-silences.mp4|050cfa13c5bc2cd5f73d801ee660761affb81e6d22d8273e3e6cbab675b0b598|
|bruit|C9-telephone-vertical-voix-lointaine-bruit.mp4|1f8d97471c14ffd8264bd65ca69c2418762be43a30027884a180689e5fffdfb9|
