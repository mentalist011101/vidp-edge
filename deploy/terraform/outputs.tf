# Inventaire Ansible des VM créées : rôles = groupes (D2).
#   terraform output -no-color -raw inventaire > ../ansible/inventaires/terraform.yml
output "inventaire" {
  description = "Inventaire Ansible (YAML) des VM créées."
  value = yamlencode({
    all = {
      vars = { ansible_user = "ubuntu", ansible_become = true, images_archives = var.archives_images }
      children = {
        for g in ["edge", "cloud", "observation"] : g => {
          hosts = { for nom, m in var.machines : nom => { ansible_host = m.adresse } if contains(m.groupes, g) }
        }
      }
    }
  })
}
