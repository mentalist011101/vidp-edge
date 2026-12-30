# Terraform : VM de test (S5-4 c)

Terraform décrit l'infrastructure dans du code : ici, nos **VM de test** Ubuntu 24.04. Il les crée, les recrée à l'identique et les détruit. Ansible les configure ensuite (`deploy/ansible/`).

Si les VM de démonstration sont fournies, on n'utilise pas Terraform : on écrit l'inventaire à la main et on joue Ansible seul (D12).

## Choix

- **KVM/libvirt**, avec le fournisseur `dmacvicar/libvirt` 0.8.3 :
  - KVM, c'est la virtualisation du noyau Linux, et libvirt le service qui la pilote ;
  - c'est gratuit et ça marche sur un poste Linux comme sur une machine de CI GitHub ;
  - un fournisseur payant (AWS, Azure…) demandera l'accord de Luciano.
- **cloud-init** configure chaque VM à son premier démarrage : utilisateur `ubuntu`, clé SSH du poste de contrôle, nom, adresse fixe.
- **Rôles = groupes Ansible (D2)** : la variable `machines` donne à chaque VM ses groupes (`edge`, `cloud`, `observation`), son adresse et sa taille.
  - Par défaut : 4 VM de 2 vCPU et 4 Go, le pire cas de D12.
  - Une machine peut porter plusieurs groupes (repli sur 3 ou 2 machines).
- **`internet = false`** : réseau isolé, sans route vers Internet. Il sert à l'essai de la démo sans Internet (partie c2).
- **Inventaire généré** : `terraform output -raw inventaire` produit l'inventaire Ansible des VM créées.

## Utilisation (poste Linux avec KVM)

```bash
sudo apt-get install -y libvirt-daemon-system qemu-system-x86 qemu-utils genisoimage dnsmasq-base
curl -LO https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img
echo "ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2  ubuntu-24.04-server-cloudimg-amd64.img" | sha256sum -c -
cd deploy/terraform
terraform init
terraform apply -var image_ubuntu="$PWD/../../ubuntu-24.04-server-cloudimg-amd64.img" \
  -var cle_ssh_publique="$(cat ~/.ssh/id_ed25519.pub)"
terraform output -raw inventaire > ../ansible/inventaires/terraform.yml
cd ../ansible && ansible-playbook -i inventaires/terraform.yml site.yml -e @secrets.yml
terraform -chdir=../terraform destroy   # à la fin
```

`.terraform.lock.hcl` fixe l'empreinte du fournisseur pour Linux x86-64. Sur une autre plateforme, lance `terraform providers lock -platform=<plateforme>`.

## Session dans un Codespace neuf (T3, PROTOCOLE.md points 1 et 13)

Une session de la campagne part d'un Codespace neuf de 4 cœurs, 16 Go et 32 Go de disque, sur **le commit de la campagne**. Une session qui ne déploie pas ce commit ne mesure pas (point 13, règle 5). Étapes, depuis le dossier du dépôt :

1. **Vérifier le commit :**

   ```bash
   git checkout <commit de la campagne>
   ```

2. **Préparer l'hôte.** Le script installe KVM, libvirt, Terraform et cosign, et télécharge l'image Ubuntu, avec empreintes vérifiées. C'est le même script que la CI. Il s'arrête tout de suite s'il n'y a pas de `/dev/kvm` (voir « Risque » plus bas), ou si le disque des VM n'a pas la place du déploiement : 19 Go en tout pour les disques des VM, l'image Ubuntu et le cache du poste (`VIDP_PIC_DISQUE_GO` ; pic de 17,7 à 17,9 Go mesuré par la variante « Codespace » du workflow VM le 2026-12-29, #256). Un Codespace de 32 Go n'en laisse qu'environ 20 : le reste est occupé avant toute installation (T6).

   ```bash
   deploy/terraform/preparer_hote.sh /workspaces/vidp-pool /workspaces/ubuntu.img
   ```

3. **Ansible** (versions de `requirements.txt`) :

   ```bash
   pip install -r deploy/ansible/requirements.txt
   ```

4. **Épinglage selon `lscpu`.** S'il y a deux cœurs physiques à deux fils chacun, edge-a reçoit les deux fils d'un cœur et cloud ceux de l'autre ; l'observation et l'hôte restent libres. Sinon, il n'y a pas d'épinglage et la raison est affichée : la limite est déclarée. Le résumé JSON (topologie, épinglage, raison) va dans `session.json`.

   ```bash
   cd deploy/terraform
   lscpu -p=CPU,CORE,SOCKET | python3 epinglage.py --sortie epinglage.auto.tfvars.json | tee /workspaces/epinglage.json
   ```

5. **Créer les VM.** `codespace.tfvars` donne edge-a 2 vCPU / 4 Go, cloud 2 vCPU / 4 Go et observation 1 vCPU / 1,5 Go. Terraform lit `epinglage.auto.tfvars.json` tout seul.

   ```bash
   ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/vidp
   terraform init -input=false
   terraform apply -input=false -auto-approve -var-file=codespace.tfvars \
     -var image_ubuntu=/workspaces/ubuntu.img -var cle_ssh_publique="$(cat ~/.ssh/vidp.pub)"
   terraform output -no-color -raw inventaire > ../ansible/inventaires/terraform.yml
   rm /workspaces/ubuntu.img   # copiée dans le dossier des disques : 580 Mo de moins (#256)
   ```

   **Disque du Codespace (#256).** `codespace.tfvars` règle `archives_images = "effacer"` : chaque archive d'image est téléchargée, importée dans les VM, puis effacée du poste. Le déploiement tient ainsi dans le disque de 32 Go, mais ce Codespace ne peut plus redéployer sans Internet. Le poste de la démo garde son cache complet (réglage par défaut, `garder`). L'image Ubuntu source n'est plus utile une fois les VM créées ; `preparer_hote.sh` la retélécharge si on recrée les VM.

6. **Déployer.** `secrets.yml` est chiffré par Ansible Vault et contient `k3s_jeton`, `postgres_mot_de_passe` et `grafana_mot_de_passe`. `images.json` vient du workflow « Images » du commit de la campagne.

   ```bash
   cd ../ansible
   # Le dossier du dépôt est ouvert en écriture à tous dans un Codespace : Ansible y ignore
   # ansible.cfg sans ANSIBLE_CONFIG (T6, 2026-12-29).
   export ANSIBLE_CONFIG=$PWD/ansible.cfg
   export ANSIBLE_PRIVATE_KEY_FILE=~/.ssh/vidp ANSIBLE_HOST_KEY_CHECKING=False
   ansible all -i inventaires/terraform.yml -m ansible.builtin.wait_for_connection -a timeout=600
   ansible-playbook -i inventaires/terraform.yml site.yml -e @secrets.yml --ask-vault-pass
   ```

7. **Tableau de bord**, par un tunnel SSH, puis http://localhost:3000 dans le navigateur du Codespace (port transféré) :

   ```bash
   ssh -i ~/.ssh/vidp -N -L 3000:127.0.0.1:3000 ubuntu@10.77.0.30
   ```

8. **Vérifications du point 9 (empreintes des vidéos, chrony), puis les essais** par le script de S6. Fin de session : sortir les données (point 13, règle 7), puis supprimer le Codespace.

**Risque, à vérifier à la répétition (T6) :** les VM ont besoin de KVM, donc de la virtualisation imbriquée dans le Codespace (`/dev/kvm`). La CI la prouve sur les machines de GitHub Actions, pas sur Codespaces. Sans `/dev/kvm`, `preparer_hote.sh` s'arrête à la première ligne et le plan de la campagne est à revoir.

**Repli à 2 machines** (démo, ou mémoire insuffisante) : `deux-machines.tfvars`. Le Cloud porte aussi l'observation, et l'adresse du tunnel devient `10.77.0.20`.

## Répétition T6 en une commande (#258)

`repetition_t6.sh` enchaîne les étapes 2 à 6 ci-dessus, puis vérifie les points de T6 que la première répétition (2026-12-29) n'a pas pu tester. Chiffres non comptés (PROTOCOLE.md, point 12). Avant de le lancer, dans le Codespace neuf :
- `/workspaces/secrets.yml`, hors du dépôt ; s'il est chiffré, le mot de passe d'Ansible Vault dans `/workspaces/vault-password` (ou `--mot-de-passe-vault`, ou `ANSIBLE_VAULT_PASSWORD_FILE`) ;
- `camera/videos/cam1.mp4` (`experiments/videos.md`) : sans elle, la caméra diffuse une mire, le déploiement passe mais l'essai est invalide ;
- `gh auth status` correct si `deploy/ansible/images.json` manque : le script prend celui de la dernière exécution réussie du workflow « Images » sur main.

```bash
deploy/terraform/repetition_t6.sh
```

Options : `--sans-essai` (s'arrête après le Cloud en 4 Go), `--essai HY:P2` (mode et perturbation de l'essai, HY:P2 par défaut), `--sortie <dossier>` (hors du dépôt), `--secrets <fichier>`.

Étapes, chacune chronométrée (UTC, milliseconde), son journal dans `journaux/<étape>.log` :

| Étape | Ce qu'elle fait |
|---|---|
| `depart` | `df -h`, commit de HEAD et d'`origin/main`, arbre modifié ou non |
| `verifications` | `/dev/kvm`, secrets (et mot de passe s'ils sont chiffrés), secrets hors du dépôt, empreinte de `cam1.mp4` |
| `outils`, `hote` | `deploy/preparer_controle.sh` (Ansible, cosign, skopeo), puis `preparer_hote.sh` (KVM, libvirt, Terraform, place sur le disque) |
| `images` | `images.json` du dépôt, sinon de la dernière exécution réussie du workflow « Images » |
| `epinglage` | `epinglage.py` selon `lscpu` |
| `swtpm` | `swtpm` s'installe, crée l'état d'un TPM 2.0, et libvirt propose le vTPM émulé (#59) |
| `deploiement` | `redeployer.py --tfvars codespace.tfvars` : VM, `site.yml`, premier segment reçu ; image Ubuntu effacée après la création des VM |
| `cloud_4go` | #58 : une retranscription faite au Cloud en 30 min au plus, aucun arrêt faute de mémoire |
| `essai` | un essai complet (75 min au plus) par `python -m experiments.essai` : taille de son dossier |
| `remise_a_zero` | la remise à zéro d'un essai, seule : sa durée remplace les 10 min de `--remise-a-zero-min` (PROTOCOLE, point 13) |

Réglages qui ont piégé la première répétition, faits par le script : `ANSIBLE_CONFIG` exporté, inventaire lu par `terraform output -no-color`, secrets hors du dépôt.

**Disque.** Le script relève l'espace libre de `/workspaces` toutes les 5 s (`disque.tsv`) et le pic des disques des VM, de l'image et du cache (`suivre_disque.sh`, `pic-disque.txt`). Sous 1 Go libre, il arrête l'étape en cours avec tous ses processus, éteint les VM (`virsh destroy`, les disques restent) et ne lance plus rien : libvirt mettrait sinon les VM en pause sur une erreur d'écriture, et Ansible attendrait sans fin. Réglages : `VIDP_T6_SEUIL_LIBRE` (octets), `VIDP_T6_INTERVALLE` (secondes).

**Compte rendu**, même après un échec ou un arrêt : `rapport.md` (et `rapport.json`) dans `/workspaces/t6-<horodatage>/`, avec la durée de chaque étape et des sous-étapes du déploiement, le pic de disque, l'espace libre le plus bas et le résultat de chaque point de T6. L'arrêt pour inactivité du Codespace n'est pas testable par le script. Le code de sortie est 0 si aucune étape n'a échoué ni été arrêtée.

## Répétition de la démo à deux Edge (T4)

Ces répétitions vérifient que la démo marche à deux Edge, comme avec les machines du professeur (PROTOCOLE.md point 1, « Deux Edge, hors campagne »). **Leurs chiffres ne sont pas comptés et ne servent à aucune décision.**

1. **Mêmes étapes que la session ci-dessus**, avec deux différences :
   - le fichier `codespace-deux-edge.tfvars`, qui ajoute edge-b (`10.77.0.12`) ;
   - **pas d'épinglage** : il est prévu pour la campagne à un seul Edge, et 7 vCPU de VM pour 4 fils ne le permettent pas. Ne pas lancer `epinglage.py`, et supprimer un `epinglage.auto.tfvars.json` resté d'une session précédente.

   ```bash
   rm -f epinglage.auto.tfvars.json
   terraform apply -input=false -auto-approve -var-file=codespace-deux-edge.tfvars \
     -var image_ubuntu=/workspaces/ubuntu.img -var cle_ssh_publique="$(cat ~/.ssh/vidp.pub)"
   ```

2. **Vidéos :** C1 sur edge-a, C6 sur edge-b, avec les fichiers préparés listés dans `experiments/videos.md`, copiés tels quels dans `camera/videos/` avant `site.yml`. On vérifie leur empreinte :

   ```bash
   sha256sum camera/videos/cam1.mp4 camera/videos/cam2.mp4   # à comparer à experiments/videos.md
   ```

3. **Essais :** le script de S6 avec son option à deux Edge (T1, agent B). Le tableau Grafana montre les deux Edge (variable `Edge`).

**Mémoire :** les 4 VM demandent 13,5 Go sur les 16 Go du Codespace. Une VM n'occupe sa mémoire qu'à l'usage, mais si l'hôte manque de mémoire, on réduit edge-b (`memoire_mo`), et on le déclare dans le compte rendu de la répétition.

## Vérification en CI

Le workflow `VM` (`.github/workflows/vm.yml`) a quatre variantes, qui tournent en parallèle :

- **Trois VM** : `ci.tfvars`, Cloud en 6 Go.
- **Codespace** : `codespace.tfvars`, Cloud en 4 Go, avec l'épinglage d'`epinglage.py`. Elle vérifie aussi #58 : au moins une retranscription faite par large-v3-turbo, aucun processus tué faute de mémoire, aucun conteneur redémarré.
- **Deux machines** : `deux-machines.tfvars`, l'observation sur le Cloud (démo).
- **Deux Edge** : `codespace-deux-edge.tfvars` (T4). Les deux Edge envoient en mTLS, et leurs métriques et journaux arrivent sur l'observation.

Chaque variante :

1. crée les VM sur la machine du job (`preparer_hote.sh`, puis Terraform) ;
2. y joue `site.yml` ;
3. vérifie ce qu'une seule machine ne montre pas :
   - l'agent k3s tourne sur la VM Edge, le serveur sur la VM Cloud ;
   - chrony des Edge et du Cloud se cale sur l'observation ;
   - pare-feu : le port 8443 est joignable depuis l'Edge, refusé depuis l'observation et depuis la machine hôte ; le port 6443 est refusé à la machine hôte ;
   - des segments partent de la VM Edge et sont acceptés par la VM Cloud à travers Nginx en mTLS.

## Redéploiement chronométré (S5-4 c3)

`deploy/redeployer.py` refait tout le déploiement depuis des VM neuves et chronomètre chaque étape :
1. Détruit les VM existantes (non chronométré).
2. `vm` : création par Terraform, SSH joignable, cloud-init terminé.
3. `site` : `site.yml` complet.
4. `premier_segment` : un segment de chaque Edge accepté par Nginx (mTLS), puis par le Cloud.

```bash
python3 deploy/redeployer.py --tfvars codespace.tfvars --secrets ~/secrets.yml \
  --image-ubuntu /workspaces/ubuntu.img --cle-ssh ~/.ssh/vidp --dossier-pool /workspaces/vidp-pool
```

- Chaque lancement écrit `experiments/runs/<AAAAMMJJ>T<hhmmss>Z_redeploiement/` (PROTOCOLE, point 10) :
  - `plan.json`, `version.json` (commit, arbre modifié ou non, `images.json`), `session.json` (`lscpu` de l'hôte, épinglage) ;
  - `configuration/` (le fichier de variables) ;
  - `etapes.json` (début et fin UTC à la milliseconde, durée de chaque étape, total) ;
  - `journaux/` (sortie de chaque commande) ;
  - puis `TERMINE`, ou `INVALIDE` avec la raison.

  Le fichier de secrets n'est jamais copié. Avec Ansible Vault, définir `ANSIBLE_VAULT_PASSWORD_FILE`.
- Options :
  - `--sans-internet` : VM sur un réseau isolé, sans NAT ni DNS (D12) ;
  - `--sans-detruire` : garder les VM existantes.
  - `--inventaire <fichier>` à la place de `--tfvars` : machines fournies, déjà installées ; la première étape devient `machines` (SSH et sudo). C'est le parcours du README racine, section « Redéploiement ».
- **Le cache d'abord** : `deploy/ansible/.cache` doit déjà être rempli par un premier `site.yml`. Sinon, le temps compte aussi les téléchargements depuis Internet.
- En CI, la variante « Trois VM » du workflow VM passe par ce script. Son dossier est l'artefact `redeploiement`. Ses durées ne sont pas des mesures du projet : la machine de GitHub n'est pas celle de la démo.
