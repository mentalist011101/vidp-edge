# Démo à 2 machines (D2, repli) : un Edge, et le Cloud qui porte aussi l'observation
# (Prometheus, Loki, Grafana, chrony). Même forme que inventaires/exemple-2-machines.yml.
# Cloud en 6 Go, comme ci.tfvars, puisqu'il porte en plus l'observation.
dossier_pool = "/mnt/vidp-pool"
machines = {
  edge-a = { groupes = ["edge"], adresse = "10.77.0.11", vcpu = 2, memoire_mo = 4096 }
  cloud  = { groupes = ["cloud", "observation"], adresse = "10.77.0.20", vcpu = 2, memoire_mo = 6144 }
}
