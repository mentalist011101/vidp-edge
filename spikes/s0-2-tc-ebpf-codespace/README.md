# S0-2 — `tc` et eBPF dans un Codespace

## Question
Peut-on développer et tester dans un GitHub Codespace la partie réseau : brider le débit, couper le lien, compter les octets par destination avec eBPF ?

## Méthode
1. `tc qdisc add dev eth0 root netem rate 5mbit` puis mesurer le débit réel (par exemple avec `iperf3` vers un conteneur local ou un téléchargement).
2. Coupure : `netem loss 100%`, puis rétablissement.
3. Filtrer par destination (bridage seulement vers une adresse) avec `tc filter`.
4. eBPF : `bpftrace` (ou bcc) pour compter les octets envoyés par adresse de destination.
5. Noter ce qui échoue et pourquoi (droits, noyau, conteneur).

**Précisions écrites avant le test (2026-12-01)**
- On n'applique pas `tc` à `eth0` : une coupure de `eth0` couperait le Codespace lui-même. On crée un « faux WAN » : un espace de noms réseau (`netns`, une pile réseau isolée dans le même noyau, comme celle d'un conteneur) relié à la machine par une paire `veth` (un câble virtuel). Le côté machine joue la carte réseau de l'Edge ; `tc` s'applique à sa sortie, comme sur l'Edge réel. Deux adresses dans le netns : 10.99.0.2 (« Cloud ») et 10.99.0.3 (« autre »).
- Un point « fonctionne » si :
  1. débit mesuré par `iperf3` à ±10 % de 5 Mbit/s ;
  2. aucune réponse `ping` pendant la coupure, et le `ping` reprend après rétablissement (on note aussi le temps de reprise d'un transfert TCP en cours) ;
  3. vers 10.99.0.2 : ±10 % de 5 Mbit/s ; vers 10.99.0.3 : plus de 10 × 5 Mbit/s ; la coupure ciblée bloque 10.99.0.2 et pas 10.99.0.3 ;
  4. les octets comptés par eBPF pour chaque destination sont à ±1 % des octets envoyés selon `iperf3`.

## Comment lancer

```bash
sudo apt-get install -y iperf3 bpftrace iputils-ping
sudo ./run_spike.sh                  # résultats bruts dans results/
python summarize.py results/         # tableau et verdict
```

## Règle de décision (écrite avant le test)
- Si les points 1 à 4 fonctionnent : la partie réseau se développe dans le Codespace.
- Si `tc` fonctionne mais pas eBPF : développer `tc` dans le Codespace, eBPF sur une vraie VM dès qu'elle est disponible.
- Si `tc` ne fonctionne pas : il faut une VM Linux (fournie par le prof ou gratuite) dès le sprint 1.

## Résultat

Mesuré le 2026-12-01 dans un Codespace à 2 cœurs (noyau 6.8.0-1070-azure ; le Codespace est un conteneur Docker **privilégié** : toutes les capacités, BTF du noyau présent). Outils : iproute2 6.1.0, iperf3 3.16, bpftrace 0.20.2. Données brutes : `results/`, résumé : [`results/summary.md`](results/summary.md).

**Règle appliquée : les points 1 à 4 fonctionnent → la partie réseau (`tc`, eBPF) se développe dans le Codespace.**

| Point | Mesure | Fonctionne |
|---|---|---|
| 0. Référence sans `tc` | 35 Gbit/s (veth, en mémoire) | — |
| 1. `netem rate 5mbit` | 4,72 Mbit/s mesurés par iperf3 (−5,6 %) | oui |
| 2. Coupure `netem loss 100%` (10 s) | 0 réponse `ping` pendant la coupure ; `ping` revient 0,17 s après le rétablissement ; un transfert TCP en cours ne reprend qu'après **2,1 s** | oui |
| 3. Filtre par destination (`htb` + `u32`) | vers 10.99.0.2 : 4,69 Mbit/s ; vers 10.99.0.3 : 8,8 Gbit/s ; coupure ciblée : 10.99.0.2 perd 5/5 `ping`, 10.99.0.3 0/5 | oui |
| 4. eBPF (`bpftrace`, sonde sur `tcp_sendmsg`) | 52 429 334 octets comptés pour 52 428 800 envoyés vers 10.99.0.2 ; 20 972 054 pour 20 971 520 vers 10.99.0.3 (écart = connexion de contrôle d'iperf3, ~0,5 ko) | oui |

**Ce qu'on apprend en plus :**
- Le débit mesuré est 5 à 6 % sous la consigne : `tc` compte les en-têtes, iperf3 ne compte que les données utiles. Pour une consigne « 5 Mbit/s » du prof, notre application verra ≈ 4,7 Mbit/s.
- **Reprise de TCP après une coupure** : le lien revient en 0,17 s, mais une connexion TCP déjà ouverte attend son prochain essai de retransmission, dont le délai double à chaque échec. Ici, 2,1 s après 10 s de coupure ; après 2 min, ce délai peut atteindre plusieurs dizaines de secondes. Pour D3 : des délais d'attente courts côté client et une **nouvelle connexion** après une erreur rattraperont plus vite qu'une connexion qui attend.
- La sonde `tcp_sendmsg` compte les octets **remis à TCP par l'application** : sans en-têtes ni retransmissions, et seulement en TCP. Pour les « octets WAN par destination » de D8, il faudra une sonde au niveau IP ou de la carte réseau (ou comparer les deux).

**Limites :**
- `netns` + `veth` dans le même noyau n'est pas un vrai WAN ; on n'a pas touché à `eth0` pour ne pas couper le Codespace.
- Ça marche parce que le Codespace est un conteneur privilégié. Sur les VM de démo, il faudra être root (prévu en D9 : `tc` et eBPF isolés dans un conteneur privilégié dédié).
- Un seul passage. Le premier passage avait échoué sur les points 2 et 3 parce que `ping` n'était pas installé (`iputils-ping` ajouté aux prérequis) ; les résultats ci-dessus viennent du second passage complet.
