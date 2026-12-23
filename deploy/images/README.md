# deploy/images/ — chaîne des images (S5-3)

Les images sont construites, analysées, signées et publiées par le workflow [« Images »](../../.github/workflows/images.yml). Elles sont vérifiées avant chaque déploiement. Décisions : D6 (images par GitHub Actions, registre GHCR, modèles inclus) et D9 (Trivy, SBOM, signature cosign, désignation par empreinte).

## Images

| Image | Construite depuis | Contenu |
|---|---|---|
| `edge` | `edge/Dockerfile` | Découpeur, transcripteur, envoyeur (modèle `small` inclus) |
| `cloud` | `cloud/Dockerfile`, étape `api` | API de réception et de lecture |
| `cloud-worker` | `cloud/Dockerfile`, étape `worker` | Retranscription (modèle `large-v3-turbo` inclus) |
| `exporteur-ebpf` | `observability/ebpf/Dockerfile` | Octets par destination (D8) |

Sur `main`, elles sont publiées sous `ghcr.io/mentalist011101/vidp-edge/<image>:<commit>`. L'étiquette est le commit, jamais `latest`. Le déploiement désigne chaque image par son empreinte (`@sha256:…`), donnée dans l'artefact `images.json` de l'exécution.

## Étapes du workflow

1. **Construction** de chaque image, poussée vers GHCR (sur `main`) ou vers un registre local au job (sur une PR : rien n'est publié).
2. **Trivy** analyse les vulnérabilités. L'image est **bloquée** si elle contient une vulnérabilité **critique qui a un correctif** (`bilan_trivy.py`). Les autres sont comptées dans le résumé de l'exécution, et le rapport complet est un artefact.
3. **SBOM** au format CycloneDX : la liste des composants de l'image (paquets du système et paquets Python), produite par Trivy.
4. **Signature cosign sans clé**. GitHub Actions remet au workflow un jeton d'identité (OIDC). Sigstore en tire un certificat de courte durée au nom de ce workflow, sur cette branche, et la signature est inscrite dans un journal public (Rekor). Aucune clé privée n'est à garder ni à protéger. Le SBOM est attaché à l'image en attestation signée.
5. **Vérification** comme au déploiement, avec `verifier_image.sh`.
6. Job « Refus d'une image non signée » : petites images d'essai, pour montrer que la vérification refuse une image non signée, une image désignée par étiquette ou signée par une autre identité. Il montre aussi qu'elle accepte, hors ligne, une image signée enregistrée.

## Vérifier une image avant de la déployer

```bash
deploy/images/verifier_image.sh --sbom ghcr.io/mentalist011101/vidp-edge/cloud@sha256:…
```

Le script rend la référence (code 0), ou refuse (code 1) si :

- l'image n'est pas désignée par son empreinte ;
- elle n'est pas signée par le workflow « Images » sur `main` de ce dépôt ;
- avec `--sbom`, son SBOM signé manque.

Il demande `cosign` (version du workflow, `COSIGN_VERSION`).

**Sans Internet (démo, D12).** L'image est enregistrée à l'avance avec `cosign save`, qui garde l'image, sa signature et la preuve d'inscription au journal. La racine de confiance de Sigstore (`trusted_root.json`) est copiée avec elle. La vérification n'a alors besoin d'aucun réseau :

```bash
cosign save --dir images/cloud ghcr.io/mentalist011101/vidp-edge/cloud@sha256:…
```

```bash
deploy/images/verifier_image.sh --local images/cloud --racine trusted_root.json
```

Le job « Refus d'une image non signée » le vérifie dans un conteneur sans réseau. `trusted_root.json` s'obtient avec `cosign initialize`, sous `~/.sigstore/`.

Le branchement dans Ansible (vérifier chaque image avant de la lancer, plan B de copie sans registre) relève de S5-4.
