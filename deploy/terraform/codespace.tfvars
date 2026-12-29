# Campagne de mesures dans un Codespace de 4 cœurs et 16 Go (T3, PROTOCOLE.md point 1) : seules
# edge-a et cloud sont mesurées. Cloud en 4 Go comme D12 (confirmation de #58 sur une vraie VM) ;
# observation réduite à Prometheus, Loki, Grafana et chrony. Épinglage : epinglage.py.
# Disques dans le disque de 32 Go du Codespace (/workspaces), hors du dépôt.
dossier_pool = "/workspaces/vidp-pool"
# Archives des images effacées du poste après leur import (#256, accord de Luciano le
# 2026-12-29) : sans cela, le déploiement ne tient pas dans le disque. Le Codespace ne peut plus
# redéployer sans Internet ; le poste de la démo garde son cache complet.
archives_images = "effacer"
machines = {
  edge-a      = { groupes = ["edge"], adresse = "10.77.0.11", vcpu = 2, memoire_mo = 4096, disque_go = 12 }
  cloud       = { groupes = ["cloud"], adresse = "10.77.0.20", vcpu = 2, memoire_mo = 4096, disque_go = 12 }
  observation = { groupes = ["observation"], adresse = "10.77.0.30", vcpu = 1, memoire_mo = 1536, disque_go = 6 }
}
