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

2. **Préparer l'hôte.** Le script installe KVM, libvirt, Terraform et cosign, et télécharge l'image Ubuntu, avec empreintes vérifiées. C'est le même script que la CI. Il s'arrête tout de suite s'il n'y a pas de `/dev/kvm` (voir « Risque » plus bas).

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
   terraform output -raw inventaire > ../ansible/inventaires/terraform.yml
   ```

6. **Déployer.** `secrets.yml` est chiffré par Ansible Vault et contient `k3s_jeton`, `postgres_mot_de_passe` et `grafana_mot_de_passe`. `images.json` vient du workflow « Images » du commit de la campagne.

   ```bash
   cd ../ansible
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

## Vérification en CI

Le workflow `VM` (`.github/workflows/vm.yml`) a trois variantes, qui tournent en parallèle :

- **Trois VM** : `ci.tfvars`, Cloud en 6 Go.
- **Codespace** : `codespace.tfvars`, Cloud en 4 Go, avec l'épinglage d'`epinglage.py`. Elle vérifie aussi #58 : au moins une retranscription faite par large-v3-turbo, aucun processus tué faute de mémoire, aucun conteneur redémarré.
- **Deux machines** : `deux-machines.tfvars`, l'observation sur le Cloud (démo).

Chaque variante :

1. crée les VM sur la machine du job (`preparer_hote.sh`, puis Terraform) ;
2. y joue `site.yml` ;
3. vérifie ce qu'une seule machine ne montre pas :
   - l'agent k3s tourne sur la VM Edge, le serveur sur la VM Cloud ;
   - chrony des Edge et du Cloud se cale sur l'observation ;
   - pare-feu : le port 8443 est joignable depuis l'Edge, refusé depuis l'observation et depuis la machine hôte ; le port 6443 est refusé à la machine hôte ;
   - des segments partent de la VM Edge et sont acceptés par la VM Cloud à travers Nginx en mTLS.
