# VM de test de VidP-Edge (S5-4 c, D12) : Ubuntu 24.04 sous KVM/libvirt, configurées au premier
# démarrage par cloud-init (utilisateur ubuntu, clé SSH, adresse fixe). Ansible fait le reste.

locals {
  passerelle = cidrhost(var.reseau, 1)
  prefixe    = split("/", var.reseau)[1]
  # Adresse MAC stable par machine, pour reconnaître sa carte dans la configuration réseau.
  noms = sort(keys(var.machines))
  mac  = { for i, nom in local.noms : nom => format("52:54:00:77:%02x:%02x", floor(i / 256), i % 256) }
}

resource "libvirt_pool" "vidp" {
  name = "vidp"
  type = "dir"
  target {
    path = var.dossier_pool
  }
}

resource "libvirt_volume" "ubuntu" {
  name   = "ubuntu-24.04.qcow2"
  pool   = libvirt_pool.vidp.name
  source = var.image_ubuntu
  format = "qcow2"
}

resource "libvirt_volume" "disque" {
  for_each       = var.machines
  name           = "${each.key}.qcow2"
  pool           = libvirt_pool.vidp.name
  base_volume_id = libvirt_volume.ubuntu.id
  size           = each.value.disque_go * 1024 * 1024 * 1024
  format         = "qcow2"
}

resource "libvirt_network" "vidp" {
  name      = "vidp"
  mode      = var.internet ? "nat" : "none"
  addresses = [var.reseau]
  autostart = true
  dhcp {
    enabled = false
  }
  dns {
    enabled = var.internet
  }
}

resource "libvirt_cloudinit_disk" "init" {
  for_each = var.machines
  name     = "${each.key}-init.iso"
  pool     = libvirt_pool.vidp.name
  user_data = join("\n", ["#cloud-config", yamlencode({
    hostname         = each.key
    manage_etc_hosts = true
    ssh_pwauth       = false
    users = [{
      name                = "ubuntu"
      sudo                = "ALL=(ALL) NOPASSWD:ALL"
      shell               = "/bin/bash"
      ssh_authorized_keys = [var.cle_ssh_publique]
    }]
  })])
  network_config = yamlencode({
    version = 2
    ethernets = {
      # Sans Internet (D12) : réseau libvirt isolé, sans NAT. La route par défaut vers la
      # passerelle reste, car k3s en a besoin (routage des adresses de service, doc. de k3s sur
      # l'installation sans Internet) ; elle ne mène nulle part. Seul le DNS est omis : netplan
      # refuse « nameservers: null » (cloud-init en erreur, vu en CI le 2026-12-23).
      principale = merge(
        {
          match     = { macaddress = local.mac[each.key] }
          set-name  = "eth0"
          addresses = ["${each.value.adresse}/${local.prefixe}"]
          routes    = [{ to = "default", via = local.passerelle }]
        },
        # Liste d'au plus un objet : une condition « ? {…} : {} » serait refusée (types différents).
        [for dns in [{ nameservers = { addresses = [local.passerelle] } }] : dns if var.internet]...
      )
    }
  })
}

resource "libvirt_domain" "vm" {
  for_each  = var.machines
  name      = "vidp-${each.key}"
  vcpu      = each.value.vcpu
  memory    = each.value.memoire_mo
  cloudinit = libvirt_cloudinit_disk.init[each.key].id
  autostart = true

  cpu {
    mode = "host-passthrough"
  }

  # Épinglage des VM mesurées sur un cœur physique chacune (T3, epinglage.py), s'il est demandé.
  # La transformation XSLT passe par xsltproc (installé par preparer_hote.sh).
  dynamic "xml" {
    for_each = lookup(var.epinglage, each.key, "") == "" ? [] : [var.epinglage[each.key]]
    content {
      xslt = templatefile("${path.module}/epinglage.xsl.tftpl", { cpuset = xml.value })
    }
  }

  network_interface {
    network_id = libvirt_network.vidp.id
    mac        = local.mac[each.key]
  }

  disk {
    volume_id = libvirt_volume.disque[each.key].id
  }

  # Pas d'écran SPICE (choix par défaut du fournisseur, absent des QEMU de serveur) : VNC local
  # seulement, la console série sert au diagnostic.
  graphics {
    type        = "vnc"
    listen_type = "none"
  }

  console {
    type        = "pty"
    target_type = "serial"
    target_port = "0"
  }
}
