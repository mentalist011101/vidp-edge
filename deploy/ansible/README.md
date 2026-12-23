# deploy/ansible/

Rôles `edge`, `cloud`, `observation` ; inventaire quelconque (4, 3 ou 2 machines) ; autorité de certification et certificats mTLS ; secrets via Ansible Vault ; vérification des signatures d'images.

Décisions : D2, D6, D9. Sprint 5.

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

**Contraintes :**

- le nom d'inventaire d'un Edge est son `EDGE_NODE_ID` ;
- `EDGE_CLOUD_URL` doit utiliser un nom ou une adresse présents dans le certificat du Cloud.

**Reste à S5-4 (#32) :**

- inclure le rôle dans le playbook complet ;
- monter `/etc/vidp/pki` dans les conteneurs (Edge : `EDGE_TLS_*`, Cloud : Nginx) ;
- ouvrir le port 8443 du Cloud aux seuls Edge.

