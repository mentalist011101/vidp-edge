variable "libvirt_uri" {
  description = "Connexion à libvirt (machine qui héberge les VM)."
  type        = string
  default     = "qemu:///system"
}

variable "image_ubuntu" {
  description = "Image cloud d'Ubuntu 24.04 (fichier local ou URL), vérifiée avant par son empreinte."
  type        = string
}

variable "cle_ssh_publique" {
  description = "Clé publique SSH du poste de contrôle (Ansible), posée pour l'utilisateur ubuntu."
  type        = string
}

variable "dossier_pool" {
  description = "Dossier des disques des VM sur la machine hôte."
  type        = string
  default     = "/var/lib/libvirt/vidp"
}

variable "reseau" {
  description = "Réseau des VM ; la machine hôte a la première adresse (passerelle)."
  type        = string
  default     = "10.77.0.0/24"
}

variable "internet" {
  description = "true : les VM sortent vers Internet par la machine hôte (NAT). false : aucune route vers Internet (D12, démo sans Internet)."
  type        = bool
  default     = true
}

# Rôles = groupes Ansible (D2). Taille par défaut : pire cas de D12 (2 vCPU, 4 Go).
variable "machines" {
  description = "Machines à créer : groupes Ansible, adresse, processeurs, mémoire (Mio) et disque (Gio)."
  type = map(object({
    groupes    = list(string)
    adresse    = string
    vcpu       = optional(number, 2)
    memoire_mo = optional(number, 4096)
    disque_go  = optional(number, 20)
  }))
  default = {
    edge-a      = { groupes = ["edge"], adresse = "10.77.0.11" }
    edge-b      = { groupes = ["edge"], adresse = "10.77.0.12" }
    cloud       = { groupes = ["cloud"], adresse = "10.77.0.20" }
    observation = { groupes = ["observation"], adresse = "10.77.0.30" }
  }

  validation {
    condition = alltrue([
      for m in values(var.machines) : length(setsubtract(m.groupes, ["edge", "cloud", "observation"])) == 0
    ])
    error_message = "Groupes possibles : edge, cloud, observation."
  }
  validation {
    condition = alltrue([
      for g in ["edge", "cloud", "observation"] : length([for m in values(var.machines) : m if contains(m.groupes, g)]) >= 1
    ]) && length([for m in values(var.machines) : m if contains(m.groupes, "cloud")]) == 1
    error_message = "Il faut au moins un Edge, une observation, et exactement un Cloud."
  }
}

variable "epinglage" {
  description = "Fils de l'hôte réservés à chaque VM (cpuset libvirt, par exemple \"0,2\"), écrit par epinglage.py. Vide : aucune VM épinglée."
  type        = map(string)
  default     = {}
  validation {
    condition     = alltrue([for c in values(var.epinglage) : can(regex("^[0-9]+([,-][0-9]+)*$", c))])
    error_message = "Chaque valeur d'epinglage est une liste de fils de l'hôte, par exemple \"0,2\" ou \"0-1\"."
  }
}

variable "archives_images" {
  description = "Archives des images sur le poste de contrôle après leur import (#256) : « garder » (cache complet, redéploiement sans Internet) ou « effacer » (Codespace, disque de 32 Go). Passé à Ansible par l'inventaire."
  type        = string
  default     = "garder"
  validation {
    condition     = contains(["garder", "effacer"], var.archives_images)
    error_message = "archives_images vaut « garder » ou « effacer »."
  }
}
