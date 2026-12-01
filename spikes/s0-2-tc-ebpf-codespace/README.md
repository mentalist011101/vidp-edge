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
sudo apt-get install -y iperf3 bpftrace
sudo ./run_spike.sh                  # résultats bruts dans results/
python summarize.py results/         # tableau et verdict
```

## Règle de décision (écrite avant le test)
- Si les points 1 à 4 fonctionnent : la partie réseau se développe dans le Codespace.
- Si `tc` fonctionne mais pas eBPF : développer `tc` dans le Codespace, eBPF sur une vraie VM dès qu'elle est disponible.
- Si `tc` ne fonctionne pas : il faut une VM Linux (fournie par le prof ou gratuite) dès le sprint 1.

## Résultat
_À compléter._
