# S2-6 — Banc d'essai k3s (KubeEdge en repli)

Tâche déplacée de S6-2 au sprint 2 le 2026-12-08 (possible grâce à la charge témoin, amendement B).

## Question
k3s, en un seul cluster (serveur au Cloud, agents sur les Edge), garde-t-il les conteneurs de l'Edge en vie pendant et après une coupure du WAN, avec un trafic de contrôle et un coût au repos acceptables ? Révision de D6 adoptée le 2026-12-04 (voir `docs/JOURNAL.md`).

## Notions
- **Pod** : la plus petite unité que Kubernetes lance : un ou plusieurs conteneurs qui vivent ensemble sur un même nœud. Chaque pod a un identifiant unique (UID) : s'il change, le pod a été supprimé puis recréé.
- **Nœud** : une machine du cluster. Le serveur k3s (au Cloud) décide ; l'agent k3s (sur chaque Edge) lance les pods de sa machine.
- **DaemonSet** : façon de déployer « un pod par nœud choisi ». Contrairement à un déploiement ordinaire, ses pods ne sont pas déplacés ailleurs quand leur nœud devient injoignable.
- **Teinte et tolérance** (*taint / toleration*) : quand un nœud est injoignable, Kubernetes lui pose une teinte `unreachable` ; les pods qui ne la « tolèrent » pas sont évincés (supprimés) au bout d'un délai, ~5 min par défaut. Une tolérance sans délai dit « reste, quoi qu'il arrive ».
- **Nœud désigné** (*nodeSelector*) : étiquette qui oblige un pod à tourner sur un nœud précis (le traitement d'un Edge reste sur cet Edge).
- **k3d** : outil qui lance un cluster k3s dont chaque nœud est un conteneur Docker. Il permet de simuler plusieurs machines dans le Codespace.
- **cgroup** : groupe de processus dont le noyau Linux compte le CPU et la mémoire ; il sert à mesurer le coût de l'agent seul.
- **Réseau des pods (flannel)** : réseau virtuel que k3s crée entre les pods de tous les nœuds, en emballant leurs paquets dans des paquets UDP (VXLAN). Le trafic qui y passe porte l'adresse du nœud, pas celle du service visé.
- **Charge témoin** : petit programme factice qui imite seulement le rythme de production du vrai pipeline (un segment toutes les 6 s), sans vidéo ni Whisper.

## Règle de décision (validée par Luciano le 2026-12-04, écrite avant toute mesure)

- Coupures WAN de 2 min et de 15 min : aucun conteneur de l'Edge redémarré ni supprimé, pendant la coupure ni après (nombre de redémarrages et identifiant des pods inchangés), traitement continu, zéro perte.
- Trafic de contrôle Kubernetes sur le WAN ≤ 1 % du volume vidéo nominal (≈ 23 kbit/s pour 2,32 Mbit/s), mesuré hors trafic applicatif.
- Coût au repos de l'agent k3s sur l'Edge ≤ 10 % d'un vCPU et ≤ 500 Mo de mémoire.
  - **Attention (2026-12-15)** : dans la session de mesure, ce critère est mesuré en **cgroup v1** (voir « Adaptations »), alors qu'Ubuntu 24.04 est en **cgroup v2**. C'est **le critère que la confirmation sur VM doit vérifier en priorité**.
- Si un critère échoue : KubeEdge est mesuré avec les mêmes critères.

## Amendements (validés par Luciano le 2026-12-08, écrits avant toute mesure)

**A — Lieu de la décision.** La décision se prend sur **k3d dans le Codespace** (1 serveur, 2 agents). Elle sera **confirmée sur VM** dès qu'on en aura ; si la confirmation échoue, **D6 est rouvert**. Le coût au repos se mesure donc aussi dans k3d : le cas « non concluant faute de VM » est supprimé.

**B — Charge témoin au lieu du pipeline complet.** Sur chaque Edge, un **producteur factice écrit un segment toutes les 6 s**. « **Traitement continu** » = aucune interruption de plus de **12 s** dans cette production. Raison : le Codespace à 2 vCPU ne peut pas faire tourner 3 nœuds et deux pipelines, et le banc teste l'orchestrateur, pas Whisper.

**C — Chemin du trafic applicatif.** Le trafic applicatif Edge → Cloud passe par **l'adresse du nœud Cloud et Nginx** (D3, D11), **pas par le réseau des pods** (flannel). Cela garde le comptage des octets par destination (D8) et le mTLS (D9). Inscrit aussi dans la révision de D6 du journal.

## Compléments de la règle (P1 à P7 validés par Luciano le 2026-12-08, avec les amendements A à C)

Rédigés selon la liste de contrôle d'une règle de décision (`docs/PROTOCOLE.md`, ajoutée par la PR #47). Les deux « **précisions** » ont été ajoutées le 2026-12-08 pour appliquer les amendements ; elles ont été **validées par Luciano le 2026-12-08**, avant toute mesure, ainsi que P7.

**P1 — Configuration mesurée.** Écrite et versionnée avant la mesure :
- les pods de l'Edge (ici, le producteur factice de l'amendement B) sont déployés en **DaemonSet**, sur un **nœud désigné** (étiquette `vidp/role=edge` et nom du nœud) ;
- avec des **tolérances `unreachable` et `not-ready` sans délai**, écrites explicitement même si le DaemonSet les ajoute d'office ;
- les autres réglages de k3s restent par défaut, et les versions de k3d et de k3s sont épinglées et notées.

Témoin hors décision : un déploiement ordinaire sans tolérance, pour montrer le risque (éviction attendue après ~5 min de coupure).

**P2 — Nombre de passages et façon de les combiner.**

| Critère | Passages | Ce qui décide |
|---|---|---|
| Coupures | 5 passages de 2 min et 5 de 15 min (D10), alternés | Le critère doit tenir **à chaque passage et sur les deux Edge** : un seul échec suffit à échouer |
| Trafic de contrôle | 3 passages | Le **maximum** des 3 débits moyens |
| Coût au repos | 3 passages | Le **maximum** des 3 |

**P3 — Tolérances chiffrées.**
- Coupures : comptes exacts, sans tolérance (0 redémarrage, UID inchangé, pertes = 0). « **Traitement continu** » = aucune interruption de plus de **12 s** (deux segments de 6 s) dans la production du producteur factice (amendement B), pendant la coupure et après, d'après ses horodatages UTC à la milliseconde.
- **Précision (validée par Luciano le 2026-12-08) — « zéro perte » avec la charge témoin** : le producteur numérote ses segments ; à la fin de la fenêtre « après », la suite des numéros écrits sur le volume de l'Edge ne doit avoir **aucun trou**, et chaque fichier doit avoir la taille attendue. C'est la définition des pertes de `docs/PROTOCOLE.md` (produits − reçus), appliquée au volume local, puisque la charge témoin n'envoie rien au Cloud.
- Fenêtre « après » : **10 min** après le rétablissement. Elle couvre le délai d'éviction par défaut (~5 min) et la resynchronisation du nœud.
- Trafic de contrôle et coût au repos : seuils stricts (≤ 23 kbit/s ; ≤ 10 % d'un vCPU et ≤ 500 Mo), sans marge.

**P4 — Mesure du trafic de contrôle.**
- **Ce qu'on compte** : les octets IP (en-têtes compris), dans les deux sens, sur la carte réseau de l'Edge, pour les ports du plan de contrôle de k3s : 6443/TCP (API), 10250/TCP (kubelet), 8472/UDP (réseau des pods, flannel VXLAN), 51820-51821/UDP si flannel utilise WireGuard. Comptage par compteurs nftables, ou par eBPF au niveau IP (S0-2 a montré que la sonde `tcp_sendmsg` ne compte que les données utiles).
- **« Hors trafic applicatif »** : le trafic applicatif ne passe pas par le réseau des pods (amendement C), donc il ne se mêle pas au trafic VXLAN compté ici. La charge témoin écrit en local et n'envoie rien sur le WAN : elle tourne pendant la mesure.
- **Durée** : 10 min de chauffe exclue, puis **60 min** de mesure. Débit = octets × 8 / durée.
- Rapportés hors décision : le pic par minute, et le pic de resynchronisation après une coupure de 15 min.

**P5 — Mesure du coût au repos.**
- « Au repos » = pods de l'Edge déployés, charge témoin en marche (elle ne fait qu'écrire un petit fichier toutes les 6 s).
- 10 min de chauffe, puis 30 min de mesure.
- CPU : utilisation moyenne du cgroup de l'agent k3s (kubelet, containerd, flannel et kube-proxy), **hors conteneurs applicatifs**, en part d'un vCPU.
- Mémoire : maximum de `memory.current` du même cgroup.
- **Précision (validée par Luciano le 2026-12-08) — application dans k3d (amendement A)** : un nœud k3d est un conteneur Docker ; l'agent k3s y tourne avec ses pods dans des cgroups imbriqués. Le coût de l'agent = cgroup du conteneur du nœud **moins** son sous-groupe `kubepods` (les pods). Sur VM, le cgroup est `k3s-agent.service`, comme prévu.

**P6 — Cas non concluants et cas particuliers.**
- **Incident d'outillage** (coupure `tc` non vérifiée par `ping`, compteur absent, horloge décalée) : passage invalide, noté dans le cahier d'essais et refait.
- **Redémarrage dû à un défaut de notre code**, reproductible sans coupure : le passage compte comme un échec. On corrige, puis on refait **tous** les passages.
- **Confirmation sur VM** (amendement A) : mêmes critères et mêmes passages. Si elle échoue, D6 est rouvert.
- **Si KubeEdge échoue aussi** : rapporter les chiffres et rouvrir D6, sans retour automatique à Compose.

**P7 — Tout regarder, même ce qui ne décide pas (validé par Luciano le 2026-12-08).** Les deux Edge sont observés, et les redémarrages des pods du Cloud sont rapportés, hors décision. Le redéploiement depuis une machine vierge, critère de la règle d'origine de D6, n'est plus dans la règle : il est chronométré par S5-5 et rapporté.

## Méthode dans le Codespace (lieu de la décision, amendement A)

1. **k3d** : un cluster de 1 serveur (le « Cloud ») et 2 agents (les deux « Edge »), versions de k3d et de k3s épinglées ; agents étiquetés `vidp/role=edge`.
2. **Charge témoin** (amendement B) : le producteur factice, en DaemonSet sur les deux agents, écrit un segment numéroté toutes les 6 s sur un volume du nœud et horodate chaque écriture.
3. **Coupure** : `tc netem loss 100%` appliqué à la carte réseau d'un agent, depuis le Codespace, dans l'espace de noms réseau du conteneur (`nsenter -t <pid> -n tc …`). Toute la carte de l'Edge est coupée, comme dans le pire cas D12. S0-2 a montré que `tc` fonctionne dans le Codespace.
4. **Comptage** : compteurs nftables par port dans le même espace de noms réseau ; un `ping` vers le serveur vérifie que la coupure est effective.
5. **Relevés** : `kubectl get pods -o json` toutes les 10 s (UID, `restartCount`, nœud, état), état des nœuds et événements d'éviction, horodatés en UTC à la milliseconde.
6. **Un script par essai** (D10) : chauffe, régime nominal, coupure, rétablissement, 10 min d'observation, export des données brutes dans `results/`.

**Limites de k3d, déclarées** : les nœuds partagent le noyau et les 2 vCPU du Codespace, le réseau Docker n'est pas un WAN, et le coût de l'agent n'y est pas celui d'une VM. C'est pourquoi la décision prise dans k3d est **confirmée sur VM** dès qu'on en a ; si la confirmation échoue, D6 est rouvert (amendement A).

## Adaptations à la session de mesure (validées par Luciano le 2026-12-15, écrites avant toute mesure)

La décision se prend dans la session cloud de l'agent D, une VM isolée (≈ 4 vCPU, 16 Go, noyau 6.18 pour Firecracker), qu'aucun autre agent ne partage. **Ce n'est pas la machine du pire cas (D12 : 2 vCPU, 4 Go)**, ni une VM Ubuntu 24.04. Trois écarts à la méthode ci-dessus sont imposés par cette VM ; la règle de décision, elle, ne change pas.

| # | Écart | Constat | Adaptation | Effet attendu sur la règle |
|---|---|---|---|---|
| 1 | **Pas de `netem`** | Le noyau est compilé sans `sch_netem` ni l'action `gact` | Coupure par `tc` avec un petit programme **eBPF** ([`coupure.c`](coupure.c)) attaché à la carte `eth0` du nœud, dans son espace de noms réseau (`nsenter -t <pid> -n tc …`) : en sortie, chaque paquet est consommé **sans erreur pour l'émetteur** (`TC_ACT_STOLEN`, comme `netem loss 100%`) ; en entrée, il est jeté (`TC_ACT_SHOT`). Testé le 2026-12-15 : 100 % de pertes au `ping`, nœud « NotReady » au bout d'environ 40 s, retour à la normale au retrait | Aucun : toute la carte de l'Edge est coupée, comme avec `netem loss 100%` (D12). La coupure reste vérifiée par `ping` (P6) |
| 2 | **cgroup v1** | Les cgroups de la VM sont en v1 ; k3s 1.35 refuse par défaut de démarrer le kubelet en v1 | Option du kubelet `fail-cgroupv1=false` sur tous les nœuds. Le coût au repos (P5) se lit dans les fichiers v1 : CPU par `cpuacct.usage`, mémoire par `memory.usage_in_bytes` (équivalent de `memory.current` en v2 : cache de fichiers compris), du cgroup du conteneur du nœud **moins** son sous-groupe `kubepods` | Le **coût au repos** peut différer en v2 : à vérifier **en priorité** lors de la confirmation sur VM |
| 3 | **Pas de droit `CAP_SYS_RESOURCE`** | Même root ne peut pas baisser `oom_score_adj` ; runc échoue à créer les pods (le conteneur « pause » demande −998) | Réglage containerd `restrict_oom_score_adj = true` ([`containerd-oom.toml`](containerd-oom.toml)) : les priorités face au manque de mémoire sont ramenées à celle de containerd | Aucun tant que la mémoire ne manque pas (16 Go ici) ; priorités face au manque de mémoire différentes d'une VM |

Ces deux réglages (2 et 3) s'écartent des « réglages par défaut » de P1 ; ce sont les seuls.

**Outillage** (sans effet sur la règle) :
- **k3d v5.9.0 compilé** depuis le proxy des modules Go (`go install github.com/k3d-io/k3d/v5@v5.9.0`), car GitHub (téléchargements) et `ghcr.io` sont bloqués par le réseau de la session ; image d'outils de k3d prise sur Docker Hub (`rancher/k3d-tools:5.3`) ; pas de répartiteur de charge k3d (`--no-lb`), qui ne sert qu'à joindre l'API depuis l'hôte.
- **k3s v1.35.11-k3s1** épinglé (`rancher/k3s:v1.35.11-k3s1`) ; `kubectl` v1.35.0.
- **Images chargées avant la chauffe** : les nœuds téléchargent les images (en faisant confiance au certificat du proxy de la session) pendant la création du cluster ; la chauffe ne commence que lorsque tous les pods sont prêts. Aucune image n'est téléchargée pendant une mesure, et ces téléchargements ne passent pas par les ports comptés.

**Précisions de méthode de l'agent D** (écrites avant la mesure ; non tranchées par la règle ; **validées par Luciano le 2026-12-17, après la campagne**) :
- **Un seul Edge coupé par passage**, en alternant `agent-0` et `agent-1` (chaque durée de coupure touche les deux Edge). Raison : avec deux nœuds sur trois injoignables (66 % > 55 %), Kubernetes considère la zone en « panne partielle » et, dans un petit cluster, **arrête les évictions** ; couper les deux Edge à la fois rendrait le test plus indulgent que la réalité. L'Edge non coupé est observé comme témoin.
- **Un cluster neuf par passage** (pas d'état hérité d'un passage précédent), avec 5 min de chauffe, puis 2 min de régime nominal avant la coupure, puis la fenêtre « après » de 10 min (P3).
- **Trafic de contrôle et coût au repos dans la même fenêtre** : 10 min de chauffe, puis 60 min de comptage (P4), dont les 30 premières minutes servent aussi au coût au repos (P5) ; 3 passages.
- **Comptage** : compteurs `nftables` dans l'espace de noms réseau de chaque Edge (crochets `input` et `output`), par port (6443/TCP, 10250/TCP, 8472/UDP, 51820-51821/UDP) en source ou en destination. Pendant une coupure, les octets comptés en sortie n'ont pas quitté le nœud (le filtre `tc` agit après `nftables`).
- **Pas de `docker exec` dans un nœud pendant une mesure du coût au repos** : il compterait dans le cgroup du nœud. Les fichiers de la charge témoin sont lus à la fin du passage.
- **Charge témoin** : un petit programme Python (`python:3.12-alpine`) écrit un fichier numéroté de 4 096 octets toutes les 6 s (écriture `.tmp` puis renommage, D4) sur un volume du nœud (`hostPath`), et journalise l'instant (UTC à la milliseconde), le numéro et l'UID de son pod. Il reprend la numérotation au plus grand numéro présent. Le témoin hors décision (déploiement ordinaire sans tolérance, un par Edge) fait tourner le même programme dans un autre dossier.

## Résultat (campagne du 2026-12-16 au 2026-12-17)

**Verdict selon la règle, sans ajustement : k3s est retenu.** Les trois critères tiennent sur tous les passages prévus. KubeEdge n'a donc pas à être mesuré. Cette décision, prise dans k3d (amendement A), reste **à confirmer sur VM**, en vérifiant **d'abord le coût au repos** (cgroup v2, et une mémoire proche du seuil : voir plus bas).

**Lieu de la mesure** : la session cloud de l'agent D, une VM d'environ **4 vCPU et 16 Go**, en cgroup v1. **Ce n'est pas la machine du pire cas** (D12 : 2 vCPU, 4 Go), ni Ubuntu 24.04. Les trois adaptations ci-dessus s'appliquent.

**Déroulé** : 13 passages, du 2026-12-16 à 22:37 UTC au 2026-12-17 à 06:45 UTC, lancés par `lancer-campagne.sh` (plan P01 à P13 de `banc.py`). Tous sont valides : chaque coupure a été vérifiée par `ping` (0 réponse sur 3 pendant la coupure, au moins 2 sur 3 après le rétablissement).
- **Incident d'outillage (P6)** : la VM de la session a redémarré pendant P04. Le passage a été mis de côté (`P04-…-interrompu-…`, hors analyse) puis refait en entier sur un cluster neuf.
- **Version du code** : P01 porte le commit `ee02373` avec la mention « modifié ». La différence avec `cadbf2d` (P02 à P13) ne concerne que des fichiers de `results/` (un instantané partiel retiré), pas le code du banc.

Données brutes : [`results/`](results/), un dossier par passage (relevés des pods, des nœuds, des compteurs et des cgroups, journaux de la charge témoin, événements, journaux k3s). Le cahier d'essais est dans `results/cahier.md` et l'analyse complète dans `results/analyse.json` (`uv run python analyse.py results`).

### Critère 1 — Coupures de 2 et 15 min (5 passages de chaque, alternés entre les deux Edge)

| Mesure | 2 min | 15 min | Exigé |
|---|---|---|---|
| Redémarrages ou suppressions de pods sur l'Edge | 0 | 0 | 0 |
| UID du producteur changé | jamais | jamais | jamais |
| Plus grand écart entre deux segments | 6,02 s | 6,04 s | ≤ 12 s |
| Numéros manquants, tailles fausses | 0 | 0 | 0 |

Le critère tient à chaque passage et sur les deux Edge, coupé ou non : **tenu**.

### Critère 2 — Trafic de contrôle (3 passages au repos, 60 min chacun)

| Passage | Edge `agent-0` | Edge `agent-1` |
|---|---|---|
| P01 | 4,45 kbit/s | 5,39 kbit/s |
| P06 | 5,31 kbit/s | 4,55 kbit/s |
| P11 | 4,44 kbit/s | 4,41 kbit/s |

Le maximum des débits moyens est **5,39 kbit/s**, pour un seuil de 23 kbit/s : **tenu**. Le trafic passe surtout par l'API (6443/TCP). À chaque passage, le port 8472/UDP (flannel) n'est actif que sur un des deux Edge et 10250/TCP sur l'autre. Dans P01, l'Edge actif en 8472/UDP est celui où l'ordonnanceur a placé `coredns` et `metrics-server` (réglages par défaut de k3s) ; ce lien n'a pas été vérifié aux autres passages. Aucun octet n'est passé par WireGuard (51820-51821/UDP).

### Critère 3 — Coût au repos de l'agent (3 passages, 30 min chacun)

| Passage | CPU `agent-0` | CPU `agent-1` | Mémoire max `agent-0` | Mémoire max `agent-1` |
|---|---|---|---|---|
| P01 | 1,79 % | 2,08 % | 313 Mo | **485 Mo** |
| P06 | 1,90 % | 1,95 % | 361 Mo | 432 Mo |
| P11 | 1,82 % | 1,75 % | 354 Mo | 311 Mo |

(Mo = 10^6 octets ; CPU en part d'un vCPU.) Le maximum est **2,1 % d'un vCPU** (seuil 10 %) et **485 Mo** (seuil 500 Mo) : **tenu**. `analyse.py` compare à 500 × 2^20 octets ; avec la lecture la plus stricte (500 × 10^6 octets), le critère tient aussi.

**Marge faible sur la mémoire** : seulement 15 Mo, soit 3 % du seuil. La mesure suit la règle : `memory.usage_in_bytes`, cache de fichiers compris. Elle varie beaucoup d'un passage à l'autre (311 à 485 Mo), alors que la mémoire propre des processus (`total_rss`, hors décision) reste entre 121 et 130 Mo. La différence est donc surtout du cache de fichiers. Or ce cache dépend de la mémoire libre de la machine : il se comporte autrement sur une VM de 4 Go et en cgroup v2. C'est pourquoi la confirmation sur VM doit vérifier ce critère en premier ; il peut y échouer.

### Observé hors décision (P4, P7)

- **Pic de trafic sur une minute au repos** : jusqu'à 28,2 kbit/s (P11, `agent-0`) et 23,8 kbit/s (P06, `agent-0`). Ces pics dépassent ponctuellement 23 kbit/s, mais la règle porte sur le débit moyen. Aux autres passages, le pic reste sous 9 kbit/s.
- **Resynchronisation après une coupure de 15 min** : sur l'Edge coupé, pendant les 9 min qui suivent le rétablissement, le débit moyen est de 4,0 à 4,1 kbit/s et le pic sur une minute de 7,1 kbit/s au plus. Aucune rafale notable.
- **Témoin sans tolérance** : il est **évincé à chacune des 5 coupures de 15 min**, entre 350 et 360 s après le début de la coupure, et jamais lors des coupures de 2 min. C'est le risque attendu : les tolérances explicites de P1 sont **indispensables** pour les pods de l'Edge.
- **Pods du Cloud** : aucun redémarrage pendant les 13 passages.
- **Pods du système sur les Edge** : avec les réglages par défaut, k3s place `coredns`, `metrics-server` et `local-path-provisioner` sur les agents, donc sur les Edge. Ce point est à régler au déploiement (S5) : épingler ces pods au Cloud éviterait du trafic de contrôle sur le WAN. C'est une hypothèse, non mesurée ici.
