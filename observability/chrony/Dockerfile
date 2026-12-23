# chrony_exporter (S4-2 c) : expose à Prometheus l'état de synchronisation de chrony.
# Le binaire officiel du projet est vérifié par son empreinte SHA-256. Construire depuis la
# racine du dépôt :
#   docker build -f observability/chrony/Dockerfile -t vidp-chrony-exporter .
FROM debian:bookworm-slim AS telechargement
ARG VERSION=0.16.0
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp/e
RUN base="https://github.com/SuperQ/chrony_exporter/releases/download/v${VERSION}" \
    && curl -fsSLO "${base}/chrony_exporter-${VERSION}.linux-amd64.tar.gz" \
    && curl -fsSLO "${base}/sha256sums.txt" \
    && grep " chrony_exporter-${VERSION}.linux-amd64.tar.gz$" sha256sums.txt | sha256sum -c - \
    && tar xzf "chrony_exporter-${VERSION}.linux-amd64.tar.gz" --strip-components=1

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=telechargement /tmp/e/chrony_exporter /chrony_exporter
EXPOSE 9123
ENTRYPOINT ["/chrony_exporter"]
