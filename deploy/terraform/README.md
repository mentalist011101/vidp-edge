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

## Vérification en CI

Le workflow `VM` (`.github/workflows/vm.yml`) :

1. crée 3 VM sur la machine du job (`ci.tfvars` : edge-a, cloud, observation) ;
2. y joue `site.yml` ;
3. vérifie ce qu'une seule machine ne montre pas :
   - l'agent k3s tourne sur la VM Edge, le serveur sur la VM Cloud ;
   - chrony des Edge et du Cloud se cale sur l'observation ;
   - pare-feu : le port 8443 est joignable depuis l'Edge, refusé depuis l'observation et depuis la machine hôte ; le port 6443 est refusé à la machine hôte ;
   - des segments partent de la VM Edge et sont acceptés par la VM Cloud à travers Nginx en mTLS.
