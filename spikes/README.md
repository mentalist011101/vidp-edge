# spikes/ — levée des risques (sprint 0)

Un *spike* est un test court et jetable qui répond à une question précise avant de construire. Chaque dossier contient la question, l'hypothèse, la méthode, **la règle de décision écrite avant le test**, puis le résultat.

| Spike | Question | Débat |
|---|---|---|
| [s0-1-whisper-cpu](s0-1-whisper-cpu/README.md) | base ou small tient-il sur un Edge à 2 cœurs, en français ? | D7 |
| [s0-2-tc-ebpf-codespace](s0-2-tc-ebpf-codespace/README.md) | Peut-on développer la partie réseau (`tc`, eBPF) dans un Codespace ? | D2, D8 |
| [s0-3-hls-bascule](s0-3-hls-bascule/README.md) | hls.js lit-il une liste 480p où un segment manquant est remplacé par un 360p ? | D1, D11 |
| [s0-4-debits-ffmpeg](s0-4-debits-ffmpeg/README.md) | Quels débits réels pour le 360p et le 480p ? | D4, D7 |
| [s2-6-banc-k3s](s2-6-banc-k3s/README.md) | k3s (un cluster, agents sur les Edge) survit-il aux coupures, avec un trafic de contrôle et un coût au repos acceptables ? Règle écrite avant la mesure | D6 |
| [s6-4-modeles-vad](s6-4-modeles-vad/README.md) | Un modèle plus léger que small suffit-il au brouillon de l'Edge ? Que change le VAD au CPU, à l'énergie et au WER ? Règle validée le 2026-12-23, avant la mesure | D7, D8 |

Le code d'un spike n'a pas vocation à être réutilisé tel quel : seule la conclusion compte, reportée dans `docs/JOURNAL.md`.
