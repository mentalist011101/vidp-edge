# VidP-Edge

Pipeline vidéo adaptatif entre l'Edge et le Cloud — projet du cours Cloud Computing (ENSPY, 2026/2027, Djob Mvondo), projet 1 de l'énoncé `Projet_Cloud_Edge_dark_v4.pdf`.

Des vidéos arrivent en flux continu sur deux nœuds Edge aux ressources limitées. Chaque Edge les analyse sur place (langue, sous-titres, versions 360p et 480p), garde l'original, et n'envoie au Cloud que l'utile. Le Cloud agrège, stocke et expose le tout sur une page web publique. Le système doit rester utile quand le lien WAN ralentit ou coupe.

```
 Edge A ─┐                                   ┌─► page web publique
 Edge B ─┼── WAN (bridé par tc, mTLS) ──► Cloud
         │                                   └─► stockage + workers
 Observation (Prometheus, Grafana, eBPF) ◄── chemin non bridé
```

## État du projet

| Phase | État |
|---|---|
| Conception (11 débats d'architecture) | Terminée — voir [`docs/JOURNAL.md`](docs/JOURNAL.md) |
| Levée des risques (sprint 0) | En cours |
| Implémentation, mesures, rapport | Mesures à venir ; squelette du rapport dans [`docs/rapport/RAPPORT.md`](docs/rapport/RAPPORT.md) — voir [`docs/SPRINTS.md`](docs/SPRINTS.md) |

## Énoncé

- Dépôt du cours : https://github.com/djobiii2078/cloud_course_resources
- Énoncé du projet (PDF officiel) : https://github.com/djobiii2078/cloud_course_resources/blob/main/projet/Projet_Cloud_Edge_dark_v4.pdf
- Copie, résumé des exigences et notes de l'explication orale : [`docs/enonce/`](docs/enonce/README.md)

## Documentation

| Document | Contenu |
|---|---|
| [`docs/enonce/`](docs/enonce/README.md) | Énoncé, barème, livrables, notes de l'explication orale du professeur |
| [`docs/JOURNAL.md`](docs/JOURNAL.md) | Journal de suivi : toutes les décisions, les options écartées et leurs raisons, le glossaire des notions |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Vue d'ensemble de l'architecture retenue |
| [`docs/PROTOCOLE.md`](docs/PROTOCOLE.md) | Protocole expérimental : comment on mesure et on prouve |
| [`docs/SPRINTS.md`](docs/SPRINTS.md) | Plan de travail par sprint, avec les responsables |
| [`docs/rapport/RAPPORT.md`](docs/rapport/RAPPORT.md) | Rapport technique (squelette ; résultats après les mesures) |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Méthode de travail : branches, PR, relecture, commits |
| [`CLAUDE.md`](CLAUDE.md) | Instructions pour l'assistant de code (contexte, règles, conventions) |

## Arborescence

```
common/            Code partagé : identifiants d'événement, horodatages UTC, journaux JSON, santé
edge/              Services du nœud Edge (ingestion, transcodage, transcription, buffer, envoi, politique)
cloud/             Services du Cloud (API de réception, workers, page web)
deploy/ansible/    Configuration et déploiement des machines
deploy/terraform/  Création de l'infrastructure
observability/     Prometheus, Grafana, eBPF, Fluent Bit, Loki
experiments/       Scripts d'essai, injection de pannes, analyse, données brutes
spikes/            Tests rapides du sprint 0 (levée des risques)
tests/             Tests automatisés
docs/              Documentation et journal de décisions
```

## Développement

Un seul `pyproject.toml` à la racine, avec un groupe de dépendances optionnel par rôle (`edge`, `cloud`) et un groupe `dev` (ruff, pytest). Les versions exactes sont verrouillées par [uv](https://docs.astral.sh/uv/) dans `uv.lock`, versionné.

```bash
pip install "uv==0.13.9"          # une fois
uv sync --all-extras              # crée .venv avec Python 3.12 et les versions du verrou
uv run ruff check .               # style
uv run pytest                     # tests
uv lock                           # après un changement de dépendances dans pyproject.toml
```

Chaque service se configure **uniquement par variables d'environnement** (préfixes `EDGE_` et `CLOUD_`, voir `edge/settings.py` et `cloud/settings.py`), expose `/healthz` (le processus est vivant) et `/readyz` (il est prêt : buffer accessible pour l'Edge, base joignable pour le Cloud), et écrit ses journaux en JSON sur la sortie standard.

Conteneurs de développement (Codespace ou poste) : un Edge, le Cloud et PostgreSQL.

```bash
docker compose -f docker-compose.dev.yml up --build
curl localhost:8000/readyz        # Edge
curl localhost:8001/readyz        # Cloud
docker compose -f docker-compose.dev.yml down -v
```

**Compose sert au développement seulement.** L'orchestrateur de déploiement est en cours de débat (D6 : Compose, k3s ou KubeEdge, choisi par banc d'essai) ; les services n'en dépendent pas. Un `Dockerfile` par rôle (`edge/Dockerfile`, `cloud/Dockerfile`) n'installe que le groupe de ce rôle et tourne avec un utilisateur non-root.

## Redéploiement

Cette section suffit pour tout redéployer **depuis une machine vierge, sur des adresses IP fournies** (S5-5), sans connaître le code. Compter une demi-heure la première fois, surtout pour les téléchargements, puis quelques minutes pour les fois suivantes.

**Deux sortes de machines :**
- le **poste de contrôle** : la machine d'où l'on déploie (un portable, un Codespace). Il pilote les autres par SSH et ne fait pas partie du système ;
- les **machines du système**, de 2 à 4, sous Ubuntu 24.04 : deux Edge, le Cloud et l'observation. Avec 3 ou 2 machines, une même machine porte plusieurs rôles (D2).

**Il faut :**
- un poste de contrôle sous Ubuntu 24.04, avec `sudo` et Internet ;
- pour chaque machine du système, son adresse IP et un compte qui accepte la clé SSH du poste de contrôle et a droit à `sudo` sans mot de passe ;
- l'accès au dépôt GitHub, pour récupérer `images.json`.

Pas de machines fournies, mais un poste Linux avec KVM ? On peut créer des VM de test avec Terraform : voir [`deploy/terraform/README.md`](deploy/terraform/README.md). Le même script chronomètre alors aussi la création des VM.

### 1. Le poste de contrôle

```bash
git clone https://github.com/mentalist011101/vidp-edge.git
```

```bash
cd vidp-edge
```

Le script installe Ansible (l'outil qui configure les machines par SSH), cosign (qui vérifie la signature de nos images) et skopeo (qui copie les images sans registre), aux versions épinglées :

```bash
deploy/preparer_controle.sh
```

Il faut ensuite activer l'environnement dans chaque nouveau terminal :

```bash
source ~/.vidp-outils/bin/activate
```

### 2. Les images

`images.json` désigne chaque image de nos services par son empreinte. On le récupère sur GitHub :
1. onglet **Actions** du dépôt, workflow **Images** ;
2. dernière exécution réussie sur `main`, artefact **images** ;
3. décompresser `images.json` dans `deploy/ansible/`.

Un artefact expire au bout de 90 jours. S'il n'y en a plus, cliquer sur **Run workflow** sur `main`.

### 3. L'inventaire : quelle machine joue quel rôle

Partir de l'exemple qui correspond au nombre de machines (4, 3 ou 2) :

```bash
cp deploy/ansible/inventaires/exemple-4-machines.yml deploy/ansible/inventaires/demo.yml
```

Dans `demo.yml`, remplacer les adresses `192.0.2.x` par les vraies, et `ansible_user` par le compte SSH. Ne pas renommer `cloud` ni `observation`. Les noms des Edge deviennent leur identifiant dans les données et dans leur certificat.

Clé SSH du poste de contrôle, si elle n'est pas `~/.ssh/id_ed25519` :

```bash
export ANSIBLE_PRIVATE_KEY_FILE=~/.ssh/ma_cle
```

### 4. Les secrets

Les secrets ne vont jamais dans le dépôt (D9). Ils sont dans un fichier chiffré par **Ansible Vault**, l'outil d'Ansible qui chiffre un fichier avec un mot de passe. Tout est rangé hors du dépôt, dans `~/vidp/`.

D'abord, le mot de passe du coffre, dans un fichier lisible par soi seul :

```bash
mkdir -p ~/vidp && (umask 077 && openssl rand -hex 24 > ~/vidp/vault-password)
```

```bash
export ANSIBLE_VAULT_PASSWORD_FILE=~/vidp/vault-password
```

Ensuite, le fichier de secrets. Ces trois secrets sont tirés au hasard :

```bash
(umask 077 && printf 'k3s_jeton: %s\npostgres_mot_de_passe: %s\ngrafana_mot_de_passe: %s\n' \
  "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > ~/vidp/secrets.yml)
```

```bash
ansible-vault encrypt ~/vidp/secrets.yml
```

Le tableau de bord se consulte sans compte. Le mot de passe de Grafana (compte `admin`) ne sert qu'à le modifier. Pour le lire :

```bash
ansible-vault view ~/vidp/secrets.yml
```

### 5. Déployer

Depuis la racine du dépôt :

```bash
python3 deploy/redeployer.py --inventaire deploy/ansible/inventaires/demo.yml --secrets ~/vidp/secrets.yml
```

Le script chronomètre trois étapes :
- `machines` : SSH et `sudo` sur chaque machine ;
- `site` : le playbook complet. Il installe le socle, le pare-feu, k3s et les certificats mTLS, puis copie les images vérifiées sans registre et lance les services ;
- `premier_segment` : un segment de chaque Edge est accepté par le Cloud.

À la fin, il affiche un résumé JSON. Le dossier `experiments/runs/<date>_redeploiement/` contient les durées (`etapes.json`), le commit déployé et les journaux de chaque commande. Il se termine par `TERMINE`, ou par `INVALIDE` avec la raison.

Relancer la même commande est sans danger : Ansible ne refait que ce qui diffère.

### 6. Après le premier déploiement : conserver la CA

Le premier passage crée l'**autorité de certification** du mTLS : la clé qui signe les certificats du Cloud et des Edge. Il faut la conserver, chiffrée, dans le dépôt. Sinon, un redéploiement depuis un autre poste créerait une autre CA, et les Edge seraient refusés :

```bash
ansible-vault encrypt --output deploy/ansible/files/pki/ca.key.vault deploy/ansible/pki/ca.key
```

```bash
cp deploy/ansible/pki/ca.crt deploy/ansible/files/pki/
```

Faire une PR avec ces deux fichiers, et garder le fichier `vault-password` en lieu sûr, hors du dépôt. Les redéploiements suivants doivent utiliser **le même** mot de passe du coffre.

### 7. Voir le résultat

Le tableau de bord Grafana tourne sur l'observation. On l'atteint par un tunnel SSH, puis on ouvre http://localhost:3000 :

```bash
ssh -N -L 3000:127.0.0.1:3000 <compte>@<adresse de l'observation>
```

Le Cloud liste les vidéos reçues :

```bash
ssh <compte>@<adresse du Cloud> "sudo k3s kubectl -n vidp exec deploy/cloud -- python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/v1/videos').read().decode())\""
```

Sans vidéo dans `camera/videos/`, chaque caméra simulée diffuse une mire. Pour rejouer de vraies vidéos, poser des fichiers `.mp4` dans `camera/videos/` sur le poste de contrôle avant l'étape 5.

### Sans Internet (démo, D12)

Les machines du système n'ont pas besoin d'Internet. Les paquets, k3s et les images passent par le poste de contrôle, qui les garde dans `deploy/ansible/.cache/`. Il suffit d'un premier déploiement avec Internet pour remplir ce cache ; ensuite, ces fichiers ne sont plus retéléchargés.

**Limite actuelle :** le poste de contrôle a toujours besoin d'Internet pendant l'étape 5, car la vérification des signatures (cosign) interroge GHCR et le journal public de Sigstore à chaque passage. Détails dans [`deploy/ansible/README.md`](deploy/ansible/README.md), section « Sans Internet ».

### En cas d'échec

| Message | Cause probable |
|---|---|
| `UNREACHABLE` ou `Permission denied (publickey)` | Mauvaise adresse, mauvais compte ou clé non acceptée : tester `ssh <compte>@<adresse>`. |
| `Missing sudo password` | Le compte n'a pas `sudo` sans mot de passe. |
| `Attempting to decrypt but no vault secrets found` | `ANSIBLE_VAULT_PASSWORD_FILE` n'est pas défini dans ce terminal. |
| `could not locate file` à propos d'`images.json` | Étape 2 : le fichier doit être dans `deploy/ansible/`. |
| `aucun segment accepté en 900 s` | Les services ont démarré, mais aucun Edge n'a envoyé. Lire `journaux/premier_segment.log`, puis sur le Cloud `sudo k3s kubectl -n vidp logs deploy/nginx-mtls`. |

Le détail de chaque rôle (pare-feu, k3s, mTLS, métriques, journaux) est dans [`deploy/ansible/README.md`](deploy/ansible/README.md).

## Équipe

| Membre | GitHub |
|---|---|
| FOKOUO SAADIE Luciano | [mentalist011101](https://github.com/mentalist011101) |
| Binôme | [esmirida](https://github.com/esmirida) |
