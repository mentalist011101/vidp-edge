# deploy/ansible/

Déploiement des machines par Ansible (S5-4, décisions D2, D6, D9, D12) :
- **partie a** : le socle des machines et le cluster k3s ;
- **partie b** : les services de l'application sur k3s, les images vérifiées et le mTLS branché ;
- **partie c**, à venir : Terraform pour nos VM de test, la copie des images sans registre et le redéploiement chronométré.

**Ansible** se lance depuis un poste de contrôle et se connecte aux machines par SSH. Il décrit l'état voulu ; le relancer ne change que ce qui diffère (on dit qu'il est **idempotent**).

## Contenu

| Élément | Rôle |
|---|---|
| `inventaires/` | Les machines et leurs rôles. Un rôle = un groupe (`edge`, `cloud`, `observation`, D2) ; une machine peut être dans plusieurs groupes. Exemples pour 4, 3 et 2 machines ; `ci-une-machine.yml` sert seulement à la CI. |
| `group_vars/all.yml` | Variables communes : version et empreintes de k3s, réseaux de k3s, composants désactivés. |
| `site.yml` | Playbook principal. |
| `roles/commun` | Vérifie Ubuntu 24.04 (D12), installe chrony, ufw et curl, écrit les noms des machines dans `/etc/hosts`, dont `cloud` et `observation` pour la machine qui porte ce rôle. Ferme SSH aux mots de passe (D9). |
| `roles/chrony` | Pose les fichiers de [`observability/chrony/`](../../observability/chrony/) : l'observation sert de référence de temps, les autres la suivent (S4-2 c, D8). Sur la référence, autorise l'adresse exacte de chaque machine de l'inventaire. |
| `roles/pare_feu` | ufw : tout est refusé en entrée, sauf ce que décrit le tableau suivant. |
| `roles/k3s` | k3s v1.35.11 (version du banc S2-6) : serveur au Cloud, agents sur les Edge (D6). |
| `roles/images` | Sur le poste de contrôle, avant toute modification des machines : chaque image d'`images.json` doit être désignée par son empreinte et signée par le workflow « Images » sur main (cosign, D9). |
| `roles/pki` | Certificats du mTLS (S5-1, voir plus bas). |
| `roles/services` | Secrets en fichiers, vidéos de la caméra, manifestes Kubernetes des services (voir « Services »). |

**Pare-feu.** Les ports internes ne sont ouverts qu'aux adresses des machines de l'inventaire. Cela marche aussi quand les machines n'ont que des adresses publiques.

| Machine | Ouvert à tous | Ouvert aux machines de l'inventaire |
|---|---|---|
| toutes | 22/tcp (SSH) | |
| nœuds k3s (Cloud, Edge) | | 10250/tcp (kubelet), 8472/udp (réseau des pods, VXLAN), et tout depuis les réseaux des pods et des services de k3s (documentation de k3s pour ufw) |
| Cloud | 80 et 443/tcp (page publique, Nginx, D11) | 6443/tcp (API de k3s, jointe par les agents) ; **8443/tcp (entrée mTLS) aux seuls Edge** |
| Observation | | 123/udp (NTP), 9090/tcp (métriques reçues par Prometheus), 3100/tcp (journaux reçus par Loki) |

**k3s sans téléchargement sur les machines** (installation « air-gap » de la documentation de k3s ; pas d'Internet à la démo, D12) :
- le poste de contrôle télécharge une fois le binaire, les images du système de k3s et l'installeur, dans `.cache/` (hors Git) ;
- chaque fichier est vérifié par son empreinte SHA-256, inscrite dans `group_vars/all.yml` ;
- Ansible copie ces fichiers sur les machines, puis lance l'installeur sans téléchargement.

**Réglages de k3s :**
- Traefik, le répartiteur intégré (servicelb) et metrics-server sont désactivés : Nginx sert le trafic (D11) et Prometheus les métriques (D8). Cela économise de la mémoire sur le Cloud de 4 Go.
- Chaque nœud porte une étiquette par rôle (`vidp/edge=true`, `vidp/cloud=true`, `vidp/observation=true`), pour placer les services (partie b).

## Services (partie b)

Le rôle `services` écrit tous les manifestes dans un seul fichier du serveur k3s, `/var/lib/rancher/k3s/server/manifests/vidp.yaml`. k3s applique ce fichier dès qu'il change et retire ce qui en disparaît ; c'est sa fonction de manifestes « auto-deploy ». Le rôle attend ensuite que chaque service soit prêt.

**Où tourne chaque service**, dans l'espace de noms `vidp` :

| Service | Où | Particularités |
|---|---|---|
| `postgres` | Cloud | Mot de passe lu dans un fichier (`POSTGRES_PASSWORD_FILE`). |
| `cloud` (API) | Cloud | Mot de passe de la base lu par libpq dans `PGPASSFILE` : l'URL ne contient aucun secret. |
| `cloud-worker` | Cloud | Un seul processus (D12, #58). |
| `nginx-mtls` | Cloud | Gabarit [`deploy/nginx/mtls.conf.template`](../nginx/mtls.conf.template). **Réseau de l'hôte**, port 8443 : les Edge arrivent par l'adresse du nœud Cloud (D6), et le pare-feu de la machine filtre ce port. |
| un Deployment par Edge, du nom de la machine | cet Edge | L'Edge et sa caméra simulée dans le même pod : l'Edge lit `rtsp://127.0.0.1:8554/camN`. |

**Ce qui vaut pour tous les services :**
- Les **images de nos services** viennent d'`images.json`, désignées par leur empreinte, et sont tirées de GHCR. Les paquets sont publics : aucun accès à configurer.
- Les **images tierces** (PostgreSQL, Nginx non-root, MediaMTX) sont aussi désignées par leur empreinte, dans `group_vars/all.yml`.
- Les conteneurs sont **durcis** (D9) : utilisateur non-root, système de fichiers en lecture seule, aucune capacité, profil seccomp par défaut. Deux exceptions, vérifiées sur les nœuds : voir « Droits des conteneurs ».
- Les **états** sont dans des volumes `local-path`, des dossiers sur le nœud du pod fournis par k3s : base, médias, travail, buffer et imports de chaque Edge.

**Ce qui vaut pour les Edge :**
- Ils **tolèrent sans délai** les teintes `unreachable` et `not-ready` (banc S2-6). Sans cela, une coupure du WAN de plus de 5 min ferait évincer le pod de l'Edge, qui doit justement continuer seul.
- Ils joignent le Cloud par `https://cloud:8443`. Le nom `cloud` est dans le certificat du Cloud, et le pod le résout vers l'adresse du nœud Cloud (`hostAliases`).
- Ils lisent `EDGE_TLS_*` dans `/etc/vidp/pki`, monté en lecture seule. Le nom d'inventaire de l'Edge est son `EDGE_NODE_ID` et le CN de son certificat.
- Les vidéos de `camera/videos/*.mp4` du poste de contrôle sont copiées dans `/var/lib/vidp/camera/videos` ; sans vidéo, la caméra diffuse une mire. Le flux est `cam1`, `cam2`… dans l'ordre de l'inventaire, ou `edge_flux` par machine.

**Pas encore là** : services d'observation sur les VM (PR à part), entrée HTTPS publique (D11), voie par copie des images sans registre (partie c).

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
ansible-vault create secrets.yml   # k3s_jeton, postgres_mot_de_passe et grafana_mot_de_passe, au moins 16 caractères aléatoires chacun
```

`images.json` est l'artefact « images » d'une exécution du workflow « Images » sur main. On le place dans `deploy/ansible/`, ou on donne son chemin par `-e images_manifeste=…`. La vérification des signatures demande `cosign` sur le poste de contrôle (version de `COSIGN_VERSION` dans le workflow).

```bash
ansible-playbook -i inventaires/exemple-4-machines.yml site.yml -e @secrets.yml --ask-vault-pass
```

**Points à connaître :**
- **Jouer le playbook sur tout l'inventaire**, sans `--limit` : chaque machine a besoin de l'adresse des autres (`/etc/hosts`, pare-feu, chrony), lue au début du playbook.
- **`adresse_privee`** : par défaut, c'est l'adresse de la carte réseau principale. À fixer dans l'inventaire si les machines ont plusieurs cartes.
- **L'observation n'est pas dans le cluster k3s**, sauf si elle partage la machine du Cloud. La façon d'y lancer Prometheus, Loki et Grafana relève de la partie b.

## Vérification (job de CI)

Le job « Ansible » de la CI ([`ansible.yml`](../../.github/workflows/ansible.yml)) :
1. lint le playbook, avec le profil le plus strict d'ansible-lint (production) ;
2. le joue sur la machine du job (Ubuntu 24.04), placée dans les trois groupes, avec les images de la dernière exécution réussie du workflow « Images » sur main, vérifiées par cosign ;
3. vérifie que le second passage ne change rien ;
4. contrôle le résultat :
   - chrony est configuré comme référence ;
   - ufw est actif et refuse les entrées par défaut ;
   - le nœud k3s est prêt, avec ses étiquettes ;
   - CoreDNS est disponible, ce qui prouve que le pare-feu laisse passer le réseau des services ;
   - Traefik et metrics-server sont absents ;
   - les services sont prêts, les certificats posés ;
   - Nginx refuse une requête sans certificat client (400) ;
   - **envoi réel** : la caméra diffuse une mire, l'Edge découpe et envoie par Nginx en mTLS, et le Cloud liste la vidéo de l'Edge.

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

2. Relancer le playbook principal avec ce nœud et cette série :

   ```bash
   ansible-playbook -i <inventaire> deploy/ansible/site.yml -e @secrets.yml --ask-vault-pass -e '{"pki_revoquer": {"edge-a": "45797AD2…"}}'
   ```

   Le rôle révoque le certificat, refait `crl.pem`, donne à `edge-a` un certificat neuf (autre clé, autre série) et copie la liste sur le Cloud. Rejouer la même commande ne change rien : la série est déjà révoquée, et le certificat neuf n'est pas touché.

3. Rien à faire pour Nginx ni pour l'Edge : le rôle `services` met l'empreinte de `crl.pem` dans le pod de Nginx et celle du certificat dans le pod de chaque Edge. Quand le fichier change, k3s redémarre le pod, qui relit la liste ou charge le certificat neuf. Avec `pki.yml` seul, la liste est copiée mais Nginx ne la relit pas : relancer ensuite `site.yml`.
4. Versionner `files/pki/index.txt`, `files/pki/crlnumber` et `files/pki/crl.pem`, des fichiers publics. Sans eux, un déploiement depuis un autre poste oublierait la révocation.

Sans Ansible, la même chose se fait à la main avec `deploy/pki/pki.sh revoquer <dossier> <nœud> [<série>]`. La liste vaut 397 jours. Le rôle la refait à chaque passage s'il lui reste moins de 30 jours : une liste périmée ferait refuser **tous** les Edge.

**Contraintes :**

- le nom d'inventaire d'un Edge est son `EDGE_NODE_ID` ;
- `EDGE_CLOUD_URL` doit utiliser un nom ou une adresse présents dans le certificat du Cloud.

**Branchés par S5-4 b (#170) :**
- le rôle est inclus dans `site.yml` ;
- `/etc/vidp/pki` est monté dans les conteneurs (Edge : `EDGE_TLS_*` ; Cloud : Nginx) ;
- le port 8443 du Cloud est ouvert aux seuls Edge.

Une machine qui porte à la fois le Cloud et un Edge reçoit les deux certificats.

### Variables d'un essai (S6)

`edge_env_essai` est un dictionnaire facultatif, vide par défaut, ajouté aux variables d'environnement du conteneur `edge`. On peut le fixer pour tous les Edge (`-e @mode.yml`) ou pour un seul (variables d'hôte de l'inventaire). Écris les valeurs entre guillemets (`"true"`, `"30"`) : elles sont passées telles quelles, en texte.

Pour rejouer seulement les services, avec la vérification des images :

```bash
ansible-playbook -i inventaires/<inventaire>.yml site.yml --tags services -e @secrets.yml -e @mode.yml
```

k3s applique le manifeste réécrit et redémarre les Edge dont les variables ont changé.

## Droits des conteneurs (S5-2, D9)

**Règle** pour chaque conteneur de l'espace `vidp` :
- utilisateur non-root ;
- aucune capacité Linux (une **capacité** est une part des droits de root, par exemple `NET_ADMIN` pour régler le réseau) ;
- racine du conteneur en lecture seule ;
- `no_new_privs` : un programme lancé ne peut pas gagner de droits ;
- filtre seccomp par défaut : les appels système dangereux sont refusés.

Deux exceptions, et seulement celles-ci :

| Conteneur | Où | Droits | Pourquoi |
|---|---|---|---|
| `ebpf` | chaque Edge | root, **CAP_BPF et CAP_PERFMON** seulement, réseau de l'hôte | bpftrace charge ses programmes et crée ses tables (BPF), s'attache aux tracepoints et lit la mémoire du noyau (PERFMON). Il refuse de tourner sous un autre utilisateur que root. |
| `fluent-bit` | chaque nœud k3s | root, **aucune capacité** | lit les journaux des pods, des fichiers de root, en lecture seule |

L'exporteur eBPF tournait avant en mode **privilégié** : toutes les capacités, et tous les périphériques de l'hôte. Les deux capacités ont été trouvées par essai : bpftrace lancé par root avec seulement l'ensemble limite indiqué (`setpriv --bounding-set`), sur le script `reseau.bt`. Avec BPF et PERFMON, il produit ses tables ; avec l'une des deux seulement, ou aucune, il échoue. L'avertissement sur `RLIMIT_MEMLOCK` est sans effet : depuis le noyau 5.11, la mémoire des programmes eBPF est comptée par le cgroup.

**Vérification sur les conteneurs qui tournent.** `verifier_droits.py`, lancé sous root sur un nœud k3s, lit l'état réel du processus principal de chaque conteneur, et non la configuration demandée :
- `/proc/<pid>/status` : uid effectif, capacités effectives, `NoNewPrivs`, mode seccomp ;
- `/proc/<pid>/mountinfo` : la racine est-elle en lecture seule ?

`--requis` donne les conteneurs qui doivent tourner sur ce nœud : un conteneur qui redémarre en boucle n'échappe donc pas au contrôle. Le script rend 1 au moindre écart.

```bash
sudo python3 verifier_droits.py --requis edge,camera,ebpf,fluent-bit
```

Les workflows Ansible (une machine) et VM (chaque nœud, chaque variante) le lancent et écrivent le tableau dans le résumé de l'exécution.

Résultat du workflow VM du 2026-12-24 sur la PR #252, variante « Deux Edge » ([exécution 51594853098](https://github.com/mentalist011101/vidp-edge/actions/runs/51594853098)), images de main. Les noms des pods sont abrégés ; le noyau est celui d'Ubuntu 24.04 (D12) :

| Nœud | Conteneur | uid | Capacités | Racine en lecture seule | no_new_privs | seccomp | Résultat |
|---|---|---|---|---|---|---|---|
| edge-a, edge-b | `edge` | 10001 | aucune | oui | oui | filtre | conforme |
| edge-a, edge-b | `camera` | 10001 | aucune | oui | oui | filtre | conforme |
| edge-a, edge-b | `ebpf` | 0 | BPF, PERFMON | oui | oui | filtre | conforme (exception) |
| tous | `fluent-bit` | 0 | aucune | oui | oui | filtre | conforme (exception) |
| cloud | `cloud` | 10001 | aucune | oui | oui | filtre | conforme |
| cloud | `cloud-worker` | 10001 | aucune | oui | oui | filtre | conforme |
| cloud | `nginx` | 10001 | aucune | oui | oui | filtre | conforme |
| cloud | `postgres` | 70 | aucune | oui | oui | filtre | conforme |

Dans la même exécution, une connexion sans clé a été refusée par les quatre VM avec `Permission denied (publickey)`. La métrique `ebpf` de chaque Edge est restée remontée : bpftrace tourne avec ces deux seules capacités.

**`tc` et nftables** (perturbations des essais, S6) ne tournent dans aucun conteneur du système. Le script d'essai (`experiments/essai/`) les lance par SSH avec `sudo`, depuis le poste de contrôle. Aucun conteneur du pipeline n'a `NET_ADMIN`.

**SSH par clé seulement.** Le rôle `commun` écrit `/etc/ssh/sshd_config.d/00-vidp.conf`, validé par `sshd -t` avant d'être posé : pas de mot de passe ni de clavier interactif, root par clé seulement. Ce fichier est lu en premier, et sshd garde la première valeur lue : il l'emporte donc sur `50-cloud-init.conf`. Le workflow VM tente une connexion sans clé sur chaque VM et attend `Permission denied (publickey)`.

## Métriques (rôle `metriques`, S5-4 c)

Même collecte qu'en développement (`observability/prometheus/`), installée sur les machines :

| Où | Quoi | Écoute |
|---|---|---|
| toutes les machines | node_exporter, chrony_exporter (services systemd) | 127.0.0.1:9100, 127.0.0.1:9123 |
| observation | Prometheus serveur, qui reçoit les agents par remote-write ; règles `regles.yml` | :9090 (pare-feu : machines de l'inventaire) |
| chaque nœud k3s | Prometheus en mode agent, journal de 24 h, envoi vers l'observation | 127.0.0.1:9091 |
| chaque Edge | exporteur eBPF (pod privilégié, D9) | :9435 (pare-feu fermé) |

- **Binaires officiels** : vérifiés par leur empreinte sur le poste de contrôle, puis copiés. Les machines ne téléchargent rien.
- **Ce que l'agent lit** : la machine (`node`), l'horloge (`chrony`) et les conteneurs (`cadvisor`, intégré au kubelet), plus les applications du nœud (`edge`, `cloud`, `cloud-worker`), découvertes par l'API de k3s. Sur un Edge, il lit aussi l'eBPF (`ebpf`).
- **Étiquette `node`** : chaque série porte le nom d'inventaire de sa machine.
- **Interroger depuis le poste de contrôle** : le port 9090 n'est ouvert qu'aux machines de l'inventaire. Passe par SSH :

```bash
ssh observation "curl -s 'http://127.0.0.1:9090/api/v1/query_range?query=...&start=...&end=...&step=15s'"
```

Machine partagée (repli sur 3 ou 2 machines) : si l'observation est aussi un nœud k3s, c'est son agent qui lit ses exporteurs, pour ne pas les compter deux fois.

## Journaux (rôle `journaux` et manifeste, S5-4 c)

- **Loki** : binaire officiel vérifié par empreinte, en service systemd sur l'observation (`:3100`, ouvert aux machines de l'inventaire). Configuration : `observability/loki/loki.yml`, données dans `/var/lib/vidp/loki`.
- **Fluent Bit** : un pod par nœud k3s (DaemonSet `fluent-bit`, image `ghcr.io/fluent/fluent-bit` désignée par empreinte). Il lit les journaux des pods de VidP (`/var/log/pods`, format CRI) et garde son buffer sur le disque du nœud (`/var/lib/vidp/fluent-bit`) pendant les coupures.
- **Libellés Loki** : `job=vidp`, `service`, `level`, et `node` = nom d'inventaire du nœud, comme pour Prometheus.

Interroger depuis le poste de contrôle (le port 3100 n'est ouvert qu'aux machines de l'inventaire) :

```bash
ssh observation "curl -sG http://127.0.0.1:3100/loki/api/v1/query_range --data-urlencode 'query={job=\"vidp\", node=\"edge-a\"} | json | event=\"edge-a/…\"'"
```

## Tableau de bord (rôle `tableaux`, S4-5)

- **Grafana** : binaire officiel (adresse et empreinte publiées par grafana.com), vérifié sur le poste de contrôle, en service systemd sur l'observation. Le tableau de la démo et les sources de données viennent de `observability/grafana/`.
- **Accès** : Grafana n'écoute que sur `127.0.0.1:3000` de l'observation, donc aucun port n'est ouvert. On l'ouvre par un tunnel SSH, par exemple depuis le Codespace :

  ```bash
  ssh -N -L 3000:127.0.0.1:3000 ubuntu@<adresse de l'observation>
  ```

  Puis http://localhost:3000, en accès anonyme en lecture seule. Le compte `admin` a le mot de passe `grafana_mot_de_passe` de `secrets.yml` (Ansible Vault, D9).
- **Sans Internet** : Grafana n'installe aucune extension au démarrage et n'envoie aucune statistique.

## Sans Internet (S5-4 c2, D12)

Les machines ne téléchargent rien : tout vient du poste de contrôle, qui garde un cache (`deploy/ansible/.cache`). Le même chemin sert avec ou sans Internet, et il est testé dans les deux cas (variante « Sans Internet » du workflow VM : réseau isolé sans NAT ni DNS, Internet et registres vérifiés injoignables). La même variante rejoue ensuite `site.yml` depuis un poste de contrôle sans Internet : un espace de noms réseau de test qui ne joint que le pont des VM.

- **Images :**
  - sur le poste de contrôle, `skopeo` copie une fois chaque image (linux/amd64) dans un fichier, nommé d'après son empreinte. Une image déjà présente dans containerd sur tous les nœuds qui la font tourner n'est pas copiée, même si son fichier manque au poste ;
  - chaque nœud k3s reçoit seulement les images qu'il fait tourner ;
  - containerd les importe, puis chaque image reçoit le nom exact du manifeste (`dépôt@sha256:…`), ce qui permet à kubelet de la trouver sur place.
  - **Sans archive sur le nœud (#256) :** le poste envoie le fichier par SSH à `k3s ctr images import -`, qui le lit sur son entrée standard. Copier l'archive dans la VM avant l'import faisait grossir son disque de la taille de l'archive, sans retour, et a saturé le disque du Codespace en T6. La commande `ssh` reprend de l'inventaire l'adresse (`ansible_host`), l'utilisateur (`ansible_user`), le port (`ansible_port`) et la clé (`ansible_ssh_private_key_file` ou `ANSIBLE_PRIVATE_KEY_FILE`), et suit `ANSIBLE_HOST_KEY_CHECKING`. Elle ignore les autres réglages SSH d'Ansible (`ansible_ssh_common_args`, bastion). L'import est coupé au bout de 30 minutes, ou quand la VM ne répond plus à SSH pendant 2 minutes, au lieu d'attendre sans fin.
  - **Blocs libérés rendus à l'hôte :** les disques des VM de test sont en `discard="unmap"` (Terraform), et `fstrim` tourne après chaque import. Notion : `fstrim` signale au disque les blocs que le système de fichiers n'utilise plus ; avec `discard`, QEMU les retire du fichier qcow2 de l'hôte, qui sinon ne rétrécit jamais.

  Nos images sont vérifiées par cosign avant (D9).
- **Vérification des signatures, sans Internet (#254) :** `cosign verify` interroge GHCR et le journal public de Sigstore. Une vérification réussie est donc notée dans le cache, sous `.cache/signatures/<empreinte>.verifiee` : la référence, l'identité attendue du signataire, l'émetteur, et la date.
  - Les passages suivants acceptent l'image sans réseau si la fiche correspond exactement. Une image désignée par son empreinte ne change pas : une vérification réussie le reste.
  - Toute différence fait revérifier en ligne : autre image, autre identité (par exemple une autre branche), autre émetteur, ou SBOM exigée en plus.
  - Sans Internet, une image jamais vérifiée est refusée. Un échec n'est jamais noté.
  - La fiche est écrite dans un fichier temporaire, puis renommée.

  Ce cache ne protège pas d'une personne qui pourrait écrire sur le poste de contrôle : elle pourrait aussi modifier le playbook. Une vérification entièrement hors ligne existe aussi (`verifier_image.sh --local … --racine trusted_root.json`), mais elle demande d'enregistrer chaque image entière avec `cosign save`. Elle n'est pas branchée dans le playbook.
- **Paquets :** `ufw` et `curl` sont dans l'image Ubuntu 24.04. `chrony` et les deux dépendances qui y manquent (`tzdata-legacy`, `libcap2-bin`) sont téléchargés depuis le dépôt Ubuntu (empreintes épinglées, `roles/commun/defaults/main.yml`), copiés, puis installés sans dépôt.
- **Binaires :** k3s et son archive d'images, Prometheus, les exporteurs, Loki et Grafana passent tous par le cache du poste de contrôle. L'archive de Loki y est dépaquetée.
- **Route par défaut :** k3s en exige une, même sans Internet (routage des adresses de service). Les VM de test sans Internet gardent donc une route vers la passerelle d'un réseau isolé : elle ne mène nulle part. Sur une machine qui n'en aurait aucune, l'adresse privée retombe sur celle de l'inventaire, mais k3s ne démarrerait pas : il faut lui donner une route par défaut, même vers une interface factice.
- **Avant la démo :**
  - lancer `site.yml` une fois avec Internet, pour remplir le cache, dont les vérifications de signature ;
  - garder `deploy/ansible/.cache` ;
  - prévoir `skopeo` sur le poste de contrôle (installé par `deploy/terraform/preparer_hote.sh`).

  Les paquets de `noble-updates` peuvent disparaître du dépôt Ubuntu quand une version plus récente sort : c'est le cache qui fait foi.
