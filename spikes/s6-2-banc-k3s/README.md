# S6-2 — Banc d'essai k3s (KubeEdge en repli)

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

## Règle de décision (validée par Luciano le 2026-12-04, écrite avant toute mesure)

- Coupures WAN de 2 min et de 15 min : aucun conteneur de l'Edge redémarré ni supprimé, pendant la coupure ni après (nombre de redémarrages et identifiant des pods inchangés), traitement continu, zéro perte.
- Trafic de contrôle Kubernetes sur le WAN ≤ 1 % du volume vidéo nominal (≈ 23 kbit/s pour 2,32 Mbit/s), mesuré hors trafic applicatif.
- Coût au repos de l'agent k3s sur l'Edge ≤ 10 % d'un vCPU et ≤ 500 Mo de mémoire.
- Si un critère échoue : KubeEdge est mesuré avec les mêmes critères.

## Compléments de la règle — PROPOSITIONS, à valider par Luciano

Rédigés selon la liste de contrôle d'une règle de décision (`docs/PROTOCOLE.md`, ajoutée par la PR #47). **Aucun n'est adopté tant que Luciano ne l'a pas validé ; aucune mesure n'est lancée avant.**

**P1 — Configuration mesurée (à valider par Luciano).** Écrite et versionnée avant la mesure :
- les pods de l'Edge sont déployés en **DaemonSet**, sur un **nœud désigné** (étiquette `vidp/role=edge` et nom du nœud) ;
- avec des **tolérances `unreachable` et `not-ready` sans délai**, écrites explicitement même si le DaemonSet les ajoute d'office ;
- les autres réglages de k3s restent par défaut, et la version de k3s est épinglée et notée.

Témoin hors décision : un déploiement ordinaire sans tolérance, pour montrer le risque (éviction attendue après ~5 min de coupure).

**P2 — Nombre de passages et façon de les combiner (à valider par Luciano).**

| Critère | Passages | Ce qui décide |
|---|---|---|
| Coupures | 5 passages de 2 min et 5 de 15 min (D10), alternés | Le critère doit tenir **à chaque passage et sur les deux Edge** : un seul échec suffit à échouer |
| Trafic de contrôle | 3 passages | Le **maximum** des 3 débits moyens |
| Coût au repos | 3 passages | Le **maximum** des 3 |

**P3 — Tolérances chiffrées (à valider par Luciano).**
- Coupures : comptes exacts, sans tolérance (0 redémarrage, UID inchangé, pertes = 0 au sens de `docs/PROTOCOLE.md`). « **Traitement continu** » = aucune interruption de plus de **12 s** (deux segments de 6 s) dans la production des segments de l'Edge, pendant la coupure et après, d'après les horodatages par étape (D8).
- Fenêtre « après » : **10 min** après le rétablissement. Elle couvre le délai d'éviction par défaut (~5 min) et la resynchronisation du nœud.
- Trafic de contrôle et coût au repos : seuils stricts (≤ 23 kbit/s ; ≤ 10 % d'un vCPU et ≤ 500 Mo), sans marge.

**P4 — Mesure du trafic de contrôle (à valider par Luciano).**
- **Ce qu'on compte** : les octets IP (en-têtes compris), dans les deux sens, sur la carte réseau de l'Edge, pour les ports du plan de contrôle de k3s : 6443/TCP (API), 10250/TCP (kubelet), 8472/UDP (réseau des pods, flannel VXLAN), 51820-51821/UDP si flannel utilise WireGuard. Comptage par compteurs nftables, ou par eBPF au niveau IP (S0-2 a montré que la sonde `tcp_sendmsg` ne compte que les données utiles).
- **« Hors trafic applicatif »** : pods de l'Edge déployés mais **sans flux** pendant la mesure. Les envois de l'application passent par l'entrée Nginx du Cloud (D11), pas par le réseau des pods : à vérifier, sinon le trafic VXLAN mêlerait application et contrôle.
- **Durée** : 10 min de chauffe exclue, puis **60 min** de mesure. Débit = octets × 8 / durée.
- Rapportés hors décision : le pic par minute, et le pic de resynchronisation après une coupure de 15 min.

**P5 — Mesure du coût au repos (à valider par Luciano).**
- « Au repos » = pods de l'Edge déployés, sans flux.
- 10 min de chauffe, puis 30 min de mesure.
- CPU : utilisation moyenne du cgroup de l'agent k3s (`k3s-agent.service`, qui contient kubelet, containerd, flannel et kube-proxy), **hors conteneurs applicatifs**, en part d'un vCPU.
- Mémoire : maximum de `memory.current` du même cgroup.

**P6 — Cas non concluants et cas particuliers (à valider par Luciano).**
- **Incident d'outillage** (coupure `tc` non vérifiée par `ping`, compteur absent, horloge décalée) : passage invalide, noté dans le cahier d'essais et refait.
- **Redémarrage dû à un défaut de notre code**, reproductible sans coupure : le passage compte comme un échec. On corrige, puis on refait **tous** les passages.
- **Coût au repos hors d'une vraie VM** : dans k3d, l'agent est un conteneur qui partage le noyau du Codespace, donc son coût n'est pas représentatif. Ce critère ne se décide que sur une VM (pire cas D12 : 2 vCPU, 4 Go). S'il n'y a pas de VM à temps, il est **non concluant** : k3s reste le choix par défaut, la limite est déclarée, et KubeEdge n'est pas mesuré pour ce seul motif.
- **Si KubeEdge échoue aussi** : rapporter les chiffres et rouvrir D6, sans retour automatique à Compose.

**P7 — Tout regarder, même ce qui ne décide pas (à valider par Luciano).** Les deux Edge sont observés, et les redémarrages des pods du Cloud sont rapportés, hors décision. Le redéploiement depuis une machine vierge, critère de la règle d'origine de D6, n'est plus dans la règle : il est chronométré par S5-5 et rapporté.

## Méthode proposée dans le Codespace (à valider par Luciano)

Pour mettre au point le banc avant les VM :

1. **k3d** : un cluster de 1 serveur (le « Cloud ») et 2 agents (les deux « Edge »), versions de k3d et de k3s épinglées ; agents étiquetés `vidp/role=edge`.
2. **Coupure** : `tc netem loss 100%` appliqué à la carte réseau d'un agent, depuis le Codespace, dans l'espace de noms réseau du conteneur (`nsenter -t <pid> -n tc …`). Toute la carte de l'Edge est coupée, comme dans le pire cas D12. S0-2 a montré que `tc` fonctionne dans le Codespace.
3. **Comptage** : compteurs nftables par port dans le même espace de noms réseau ; un `ping` vers le serveur vérifie que la coupure est effective.
4. **Relevés** : `kubectl get pods -o json` toutes les 10 s (UID, `restartCount`, nœud, état), état des nœuds et événements d'éviction, horodatés en UTC à la milliseconde.
5. **Un script par essai** (D10) : chauffe, régime nominal, coupure, rétablissement, 10 min d'observation, export des données brutes dans `results/`.

Limites de k3d : les nœuds partagent le noyau du Codespace, le réseau Docker n'est pas un WAN, et le coût de l'agent n'est pas représentatif (P6). Les critères des coupures et du trafic de contrôle y sont **indicatifs** ; la décision se prend sur les VM quand elles sont disponibles.

## Résultat
_Aucune mesure avant la validation des compléments par Luciano._
