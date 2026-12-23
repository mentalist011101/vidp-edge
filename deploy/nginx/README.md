# deploy/nginx/

Entrées Nginx du Cloud (D11). Pour l'instant, **l'entrée mTLS** (S5-1, D9) : `mtls.conf.template`, gabarit de l'image officielle `nginx` (copié dans `/etc/nginx/templates/`, `${CLOUD_AMONT}` remplacé au démarrage, par exemple `cloud:8000`). Certificats dans `/etc/nginx/pki/` : `ca.crt`, `cloud.crt`, `cloud.key` et la liste de révocation `crl.pem` (rôle Ansible `pki`).

| Cas | Réponse | Côté Edge |
|---|---|---|
| Certificat d'Edge signé par notre CA, nœud de l'URL = CN du certificat | requête transmise à l'API (port 8443 → `CLOUD_AMONT`) | réponse de l'API |
| Pas de certificat, ou certificat d'une autre autorité | **400**, rien n'est transmis | nouvel essai plus tard : rien n'est perdu (erreur de configuration à corriger) |
| Certificat révoqué (inscrit dans `crl.pem`, #178) | **400**, rien n'est transmis | nouvel essai plus tard : un Edge légitime révoqué par erreur repart dès qu'il a son certificat neuf |
| Certificat valide d'un autre nœud (edge-b envoie au nom d'edge-a) | **403** `{"erreur": "noeud_certificat"}`, rien n'est transmis | refus définitif, compté comme perte `refuse` |
| Autre méthode que PUT, ou route hors de la réception | 403 ou 404 | — |

- **Pourquoi le contrôle se fait dans Nginx** : c'est là que le certificat est lu. L'API ne reçoit que des requêtes déjà vérifiées et n'a pas à faire confiance à un en-tête.
- **`client_max_body_size 32m`** : la limite est au-dessus du plafond de l'API (20 Mo), pour que ce soit l'API qui refuse un segment trop gros (422, définitif) plutôt que Nginx (413, que l'Edge réessaierait).

**Liste de révocation** (`ssl_crl`) : Nginx la lit au démarrage. Après une révocation, il faut le redémarrer ou le recharger (`nginx -s reload`) : le déploiement par Ansible (rôle `services`) le redémarre de lui-même quand `crl.pem` change. Elle doit toujours exister et ne pas être périmée, sinon Nginx refuse **tous** les Edge : le rôle `pki` la crée vide, et la refait s'il lui reste moins de 30 jours.

Test avec un vrai Nginx (Docker requis) :

```bash
VIDP_E2E=1 uv run pytest tests/e2e/test_mtls.py -v
```

Restent à faire :

- l'entrée HTTPS publique (page, lecture HLS), en D11 / S5 ;
- le durcissement de l'image (non-root, lecture seule), en S5-2.
