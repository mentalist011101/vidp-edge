# files/pki/

CA conservée du mTLS (S5-1) : `ca.crt` (public) et `ca.key.vault` (clé chiffrée par Ansible Vault). Voir `deploy/ansible/README.md`. Jamais de clé en clair ici.

Base de révocation (#178), publique, écrite ici par le rôle `pki` : `index.txt` (certificats révoqués), `crlnumber`, `crl.pem` (liste signée par la CA). À versionner après chaque révocation, sinon un déploiement depuis un autre poste l'oublierait.
