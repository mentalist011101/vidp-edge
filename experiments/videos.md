# Vidéos des caméras simulées (S6-1)

Protocole, point 1 : `edge-a` diffuse **C1**, `edge-b` diffuse **C6**, en boucle. Les fichiers sont préparés une fois par `camera/preparer_source.sh` (H.264, 720 pixels au plus), puis copiés sur les Edge par Ansible (`camera/videos/cam1.mp4` et `cam2.mp4`, hors Git). Le script d'essai vérifie leur empreinte au début de chaque essai : une empreinte différente rend l'essai invalide (point 9). La durée sert au WER par boucle (point 6).

Pour remplir le tableau, sur le poste qui a les fichiers préparés :

```bash
sha256sum camera/videos/cam1.mp4 camera/videos/cam2.mp4
ffprobe -v error -show_entries format=duration -of csv=p=0 camera/videos/cam1.mp4
```

| Edge | Vidéo | Fichier | SHA-256 | Durée (s) |
|---|---|---|---|---|
| edge-a | C1 | cam1.mp4 | `68cdbf658c82025aa0724c77362f17dfc35d013f222855b65ca6d9f3e39d215c` | 210.333333 |
| edge-b | C6 | cam2.mp4 | `951d177cf880c23655e9bd88fa50b0d46c0ba2ef817097598b74ee6e51efafb5` | 224.510000 |

Préparation du 2026-12-23 par Luciano, avec `ffmpeg version 9.0.2-essentials_build-www.gyan.dev` (Windows, Git Bash) :
- `cam1.mp4` : H.264 1280×720, 15 images/s, depuis `C1-webcam-piece-calme.mp4` (SHA-256 brut `02e7b7344b44039572f6ffdd98650bc18a693ad989195c1e822882b5fdeeb3d2`) ;
- `cam2.mp4` : H.264 720×1280, 30 images/s, depuis `C6-telephone-vertical-piece-bruyante.MOV` (SHA-256 brut `0fd1ea1aaa3528e0dd0f36d17cc5fe07b113e4e97c479743210fb16e7b0cf27d`).

Un autre ffmpeg peut donner un autre fichier : ce sont **ces** fichiers qu'il faut copier sur les VM, pas une nouvelle préparation. Le rôle Ansible `services` les prend dans `camera/videos/` de la machine qui lance `ansible-playbook` (`services_videos_controle`).

Références du WER (S0-1 ter, après l'écoute à l'aveugle) : `spikes/s0-1b-whisper-corrections/references/C1.txt` et `C6.txt`, corrigées par `ecoute/ecoute.tsv`.

| Fichier | SHA-256 |
|---|---|
| `spikes/s0-1b-whisper-corrections/references/C1.txt` | `7142006c8113587056773b6eb69f73e3c67849472198642833fbb6e7d5a26e9b` |
| `spikes/s0-1b-whisper-corrections/references/C6.txt` | `c7e8092dea7f38082d41c9d8cae3c3aa67afa84b6723442f8b75f2b5216aee3c` |
| `spikes/s0-1b-whisper-corrections/ecoute/ecoute.tsv` | `ce04d9efc775638830524aa54add36fae9b9371df5327dfcff11611d34c451a8` |
| `spikes/s0-1b-whisper-corrections/ecoute/passages.tsv` | `d4a7a4ffda654392fc094969b661f39d519fdf784f1c3222f0dd50901d6f84cc` |
