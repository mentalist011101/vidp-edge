# Essai de la CI (workflow « VM ») : 3 VM sur la machine du job (4 vCPU, 16 Go). Le Cloud porte
# PostgreSQL, k3s serveur et le worker large-v3-turbo : 6 Go par prudence (S3-0 : 2,9 Gio au
# plus mesuré). L'observation ne porte que chrony, référence de temps.
dossier_pool = "/mnt/vidp-pool"
machines = {
  edge-a      = { groupes = ["edge"], adresse = "10.77.0.11", vcpu = 2, memoire_mo = 4096 }
  cloud       = { groupes = ["cloud"], adresse = "10.77.0.20", vcpu = 2, memoire_mo = 6144 }
  observation = { groupes = ["observation"], adresse = "10.77.0.30", vcpu = 1, memoire_mo = 1536, disque_go = 10 }
}
