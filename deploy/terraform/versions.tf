terraform {
  required_version = ">= 1.6"
  required_providers {
    # Fournisseur libvirt : VM KVM sur une machine Linux (poste, serveur ou machine de CI).
    libvirt = {
      source  = "dmacvicar/libvirt"
      version = "0.8.3"
    }
  }
}

provider "libvirt" {
  uri = var.libvirt_uri
}
