# Exporteur eBPF du réseau (S4-2 b, D8). Conteneur dédié et privilégié (D9 : « tc et eBPF
# isolés »), seul à pouvoir charger des programmes dans le noyau. Outil de mesure, hors du
# système. Construire depuis la racine du dépôt :
#   docker build -f observability/ebpf/Dockerfile -t vidp-ebpf .
FROM ubuntu:24.04

# bpftrace 0.20 (validé par le spike S0-2) et prometheus_client, paquets d'Ubuntu 24.04.
RUN apt-get update \
    && apt-get install -y --no-install-recommends bpftrace python3 python3-prometheus-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/ebpf
COPY observability/ebpf/reseau.bt observability/ebpf/exporteur.py ./

EXPOSE 9435
CMD ["python3", "exporteur.py"]
