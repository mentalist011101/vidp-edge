# deploy/ansible/

Déploiement des machines par Ansible (S5-4, décisions D2, D6, D9, D12). **Partie a** (ce dossier aujourd'hui) : le socle des machines et le cluster k3s. Partie b : les services sur k3s et les images vérifiées. Partie c : Terraform pour nos VM de test et redéploiement chronométré.

**Ansible** se lance depuis un poste de contrôle et se connecte aux machines par SSH. Il décrit l'état voulu ; le relancer ne change que ce qui diffère (on dit qu'il est **idempotent**).

## Contenu

| Élément | Rôle |
|---|---|
| `inventaires/` | Les machines et leurs rôles. Un rôle = un groupe (`edge`, `cloud`, `observation`, D2) ; une machine peut être dans plusieurs groupes. Exemples pour 4, 3 et 2 machines ; `ci-une-machine.yml` sert seulement à la CI. |
| `group_vars/all.yml` | Variables communes : version et empreintes de k3s, réseaux de k3s, composants désactivés. |
| `site.yml` | Playbook principal. |
| `roles/commun` | Vérifie Ubuntu 24.04 (D12), installe chrony, ufw et curl, écrit les noms des machines dans `/etc/hosts`, dont `cloud` et `observation` pour la machine qui porte ce rôle. |
| `roles/chrony` | Pose les fichiers de [`observability/chrony/`](../../observability/chrony/) : l'observation sert de référence de temps, les autres la suivent (S4-2 c, D8). Sur la référence, autorise l'adresse exacte de chaque machine de l'inventaire. |
| `roles/pare_feu` | ufw : tout est refusé en entrée, sauf ce que décrit le tableau suivant. |
| `roles/k3s` | k3s v1.35.11 (version du banc S2-6) : serveur au Cloud, agents sur les Edge (D6). |

**Pare-feu.** Les ports internes ne sont ouverts qu'aux adresses des machines de l'inventaire. Cela marche aussi quand les machines n'ont que des adresses publiques.

| Machine | Ouvert à tous | Ouvert aux machines de l'inventaire |
|---|---|---|
| toutes | 22/tcp (SSH) | |
| nœuds k3s (Cloud, Edge) | | 10250/tcp (kubelet), 8472/udp (réseau des pods, VXLAN), et tout depuis les réseaux des pods et des services de k3s (documentation de k3s pour ufw) |
| Cloud | 80 et 443/tcp (page publique, Nginx, D11) | 6443/tcp (API de k3s, jointe par les agents) |
| Observation | | 123/udp (NTP), 9090/tcp (métriques reçues par Prometheus), 3100/tcp (journaux reçus par Loki) |

**k3s sans téléchargement sur les machines** (installation « air-gap » de la documentation de k3s ; pas d'Internet à la démo, D12) :
- le poste de contrôle télécharge une fois le binaire, les images du système de k3s et l'installeur, dans `.cache/` (hors Git) ;
- chaque fichier est vérifié par son empreinte SHA-256, inscrite dans `group_vars/all.yml` ;
- Ansible copie ces fichiers sur les machines, puis lance l'installeur sans téléchargement.

**Réglages de k3s :**
- Traefik, le répartiteur intégré (servicelb) et metrics-server sont désactivés : Nginx sert le trafic (D11) et Prometheus les métriques (D8). Cela économise de la mémoire sur le Cloud de 4 Go.
- Chaque nœud porte une étiquette par rôle (`vidp/edge=true`, `vidp/cloud=true`, `vidp/observation=true`), pour placer les services (partie b).

## Lancer

Les outils du poste de contrôle sont épinglés dans `requirements.txt` :

```bash
pip install -r deploy/ansible/requirements.txt
```

Le **jeton du cluster k3s** est un secret (D9). Il va dans un fichier chiffré par **Ansible Vault**, l'outil d'Ansible qui chiffre un fichier par un mot de passe. Ce mot de passe n'est jamais dans le dépôt.

```bash
cd deploy/ansible
```

```bash
ansible-vault create secrets.yml   # contenu : k3s_jeton: <au moins 16 caractères aléatoires>
```

```bash
ansible-playbook -i inventaires/exemple-4-machines.yml site.yml -e @secrets.yml --ask-vault-pass
```

**Points à connaître :**
- **Jouer le playbook sur tout l'inventaire**, sans `--limit` : chaque machine a besoin de l'adresse des autres (`/etc/hosts`, pare-feu, chrony), lue au début du playbook.
- **`adresse_privee`** : par défaut, c'est l'adresse de la carte réseau principale. À fixer dans l'inventaire si les machines ont plusieurs cartes.
- **L'observation n'est pas dans le cluster k3s**, sauf si elle partage la machine du Cloud. La façon d'y lancer Prometheus, Loki et Grafana relève de la partie b.

## Vérification

Le job « Ansible » de la CI ([`ansible.yml`](../../.github/workflows/ansible.yml)) :
1. lint le playbook, avec le profil le plus strict d'ansible-lint (production) ;
2. le joue sur la machine du job (Ubuntu 24.04), placée dans les trois groupes ;
3. vérifie que le second passage ne change rien ;
4. contrôle le résultat :
   - chrony est configuré comme référence ;
   - ufw est actif et refuse les entrées par défaut ;
   - le nœud k3s est prêt, avec ses étiquettes ;
   - CoreDNS est disponible, ce qui prouve que le pare-feu laisse passer le réseau des services ;
   - Traefik et metrics-server sont absents.

**Pas encore vérifié** (partie c, sur nos VM) :
- un agent sur une autre machine que le serveur ;
- le pare-feu entre machines ;
- une machine réellement sans Internet : les paquets chrony et ufw viennent encore d'apt.

## mTLS : autorité de certification et certificats (S5-1)

```bash
ansible-playbook -i <inventaire> deploy/ansible/pki.yml --ask-vault-pass
```

Le rôle `pki` :

1. reprend la CA conservée dans `files/pki/` (`ca.crt` en clair, `ca.key.vault` chiffrée par Ansible Vault), ou en crée une au premier déploiement ;
2. crée sur la machine de contrôle, avec `deploy/pki/pki.sh`, le certificat du Cloud (noms et adresses : `DNS:cloud` et l'`ansible_host` des machines du groupe `cloud`) et un certificat par machine du groupe `edge`, dont le CN est le **nom d'inventaire** ;
3. vérifie que chaque certificat est bien signé par cette CA, puis copie sur chaque nœud `ca.crt`, son certificat et sa clé dans `/etc/vidp/pki/` (clé en 0600, utilisateur 10001 des images).

Le travail se fait dans `deploy/ansible/pki/`, hors de Git (clés en clair). Relancer le rôle ne refait rien : il est idempotent.

**Première CA : la conserver.** Sans elle, un redéploiement créerait une nouvelle CA, et les certificats déjà copiés seraient refusés. Le rôle affiche les commandes à lancer :

```bash
ansible-vault encrypt --output deploy/ansible/files/pki/ca.key.vault deploy/ansible/pki/ca.key
cp deploy/ansible/pki/ca.crt deploy/ansible/files/pki/
```

Ensuite, on versionne ces deux fichiers. Le mot de passe du coffre ne va jamais dans le dépôt (`vault-password*` est exclu de Git). Sans ce mot de passe, le rôle s'arrête avant de créer quoi que ce soit. Le test `test_aucune_cle_privee_en_clair_dans_le_depot` échoue si une clé privée non chiffrée est versionnée.

**Révoquer un Edge compromis (#178).** Une **liste de révocation** (CRL) est un fichier signé par notre CA qui énumère les certificats à refuser. Nginx la lit (`ssl_crl`) et refuse le certificat d'un Edge révoqué, même s'il est encore dans sa période de validité.

1. Relever le numéro de série du certificat à retirer :

   ```bash
   openssl x509 -in deploy/ansible/pki/edge-a.crt -noout -serial
   ```

2. Relancer le rôle avec ce nœud et cette série :

   ```bash
   ansible-playbook -i <inventaire> deploy/ansible/pki.yml --ask-vault-pass -e '{"pki_revoquer": {"edge-a": "45797AD2…"}}'
   ```

   Le rôle révoque le certificat, refait `crl.pem`, donne à `edge-a` un certificat neuf (autre clé, autre série) et copie la liste sur le Cloud. Rejouer la même commande ne change rien : la série est déjà révoquée, et le certificat neuf n'est pas touché.

3. Recharger Nginx sur le Cloud (`nginx -s reload`), qui ne relit la liste qu'au démarrage.
4. Versionner `files/pki/index.txt`, `files/pki/crlnumber` et `files/pki/crl.pem`, des fichiers publics. Sans eux, un déploiement depuis un autre poste oublierait la révocation.

Sans Ansible, la même chose se fait à la main avec `deploy/pki/pki.sh revoquer <dossier> <nœud> [<série>]`. La liste vaut 397 jours. Le rôle la refait à chaque passage s'il lui reste moins de 30 jours : une liste périmée ferait refuser **tous** les Edge.

**Contraintes :**

- le nom d'inventaire d'un Edge est son `EDGE_NODE_ID` ;
- `EDGE_CLOUD_URL` doit utiliser un nom ou une adresse présents dans le certificat du Cloud.

**Reste à S5-4 (#32) :**

- inclure le rôle dans le playbook complet ;
- monter `/etc/vidp/pki` dans les conteneurs (Edge : `EDGE_TLS_*`, Cloud : Nginx) ;
- ouvrir le port 8443 du Cloud aux seuls Edge.
