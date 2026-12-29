# Répétitions de la démo à deux Edge dans un Codespace de 4 cœurs et 16 Go (T4, PROTOCOLE.md
# point 1, « Deux Edge, hors campagne ») : C1 sur edge-a, C6 sur edge-b. Chiffres non comptés.
# 7 vCPU de VM pour 4 fils et 13,5 Go pour 16 Go : pas d'épinglage (prévu pour la campagne à un
# Edge seulement) ; la mémoire des VM n'est occupée qu'à l'usage. Repli si elle manque :
# -var-file ce fichier puis réduire edge-b, déclaré dans le compte rendu de la répétition.
dossier_pool = "/workspaces/vidp-pool"
# Archives des images effacées du poste après leur import, comme codespace.tfvars (#256).
archives_images = "effacer"
machines = {
  edge-a      = { groupes = ["edge"], adresse = "10.77.0.11", vcpu = 2, memoire_mo = 4096, disque_go = 12 }
  edge-b      = { groupes = ["edge"], adresse = "10.77.0.12", vcpu = 2, memoire_mo = 4096, disque_go = 12 }
  cloud       = { groupes = ["cloud"], adresse = "10.77.0.20", vcpu = 2, memoire_mo = 4096, disque_go = 12 }
  observation = { groupes = ["observation"], adresse = "10.77.0.30", vcpu = 1, memoire_mo = 1536, disque_go = 6 }
}
