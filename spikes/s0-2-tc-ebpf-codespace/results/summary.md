| Point | Mesure | Fonctionne |
|---|---|---|
| 0. Référence sans tc | 35142.58 Mbit/s | — |
| 1. netem rate 5mbit | 4.72 Mbit/s | oui |
| 2. Coupure (loss 100 %, 10.01 s) | réponses ping pendant la coupure : 0 ; reprise ping 0.17 s, reprise TCP 2.11 s après rétablissement | oui |
| 3. Filtre par destination | vers 10.99.0.2 : 4.69 Mbit/s ; vers 10.99.0.3 : 8826.73 Mbit/s ; coupure ciblée : 10.99.0.2 coupé, 10.99.0.3 joignable | oui |
| 4. eBPF octets par destination | 10.99.0.2 : 52429334 / 52428800 octets (×1.0) ; 10.99.0.3 : 20972054 / 20971520 octets (×1.0) | oui |

Débit TCP par seconde pendant l'essai de coupure (Mbit/s) : [5.24, 5.25, 5.24, 5.24, 4.19, 1.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 69.21, 5.24, 5.24, 4.19, 5.24, 5.24, 5.24]

**Verdict (règle de la fiche)** : Points 1 à 4 fonctionnent : la partie réseau se développe dans le Codespace.
