"""Structure du déploiement Ansible (S5-4 a). Le playbook est joué pour de vrai par le job
« Ansible » de la CI ; ces tests vérifient seulement la cohérence des fichiers."""

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

RACINE = Path(__file__).resolve().parents[1]
ANSIBLE = RACINE / "deploy" / "ansible"
GROUPES = {"edge", "cloud", "observation"}


def hotes_par_groupe(inventaire: Path) -> dict[str, set[str]]:
    groupes = yaml.safe_load(inventaire.read_text())["all"]["children"]
    return {nom: set(g["hosts"]) for nom, g in groupes.items()}


@pytest.mark.parametrize("inventaire", sorted((ANSIBLE / "inventaires").glob("*.yml")),
                         ids=lambda p: p.stem)
def test_inventaire_a_les_trois_roles(inventaire: Path) -> None:
    groupes = hotes_par_groupe(inventaire)
    assert set(groupes) == GROUPES
    assert len(groupes["cloud"]) == 1 and len(groupes["observation"]) == 1
    assert groupes["edge"]


@pytest.mark.parametrize(("nom", "machines"), [("exemple-4-machines", 4),
                                               ("exemple-3-machines", 3),
                                               ("exemple-2-machines", 2)])
def test_replis_de_d2(nom: str, machines: int) -> None:
    groupes = hotes_par_groupe(ANSIBLE / "inventaires" / f"{nom}.yml")
    assert len(set().union(*groupes.values())) == machines


def test_versions_et_empreintes() -> None:
    variables = yaml.safe_load((ANSIBLE / "group_vars" / "all.yml").read_text())
    assert variables["k3s_version"] == "v1.35.11+k3s1"  # version du banc S2-6
    assert set(variables["k3s_empreintes"]) == {"k3s", "images", "install"}
    for empreinte in variables["k3s_empreintes"].values():
        assert re.fullmatch(r"[0-9a-f]{64}", empreinte)
    assert "k3s_jeton" not in variables  # secret : Ansible Vault (D9)
    for ligne in (ANSIBLE / "requirements.txt").read_text().splitlines():
        if ligne and not ligne.startswith("#"):
            assert "==" in ligne, ligne


def test_chrony_utilise_les_fichiers_de_l_observabilite() -> None:
    defauts = (ANSIBLE / "roles" / "chrony" / "defaults" / "main.yml").read_text()
    assert "observability/chrony" in defauts
    for nom in ("observation.conf", "noeud.conf"):
        assert (RACINE / "observability" / "chrony" / nom).is_file()
    assert "confdir /etc/chrony/conf.d" in (
        RACINE / "observability" / "chrony" / "observation.conf").read_text()


def test_pare_feu_ouvre_ntp_a_l_observation() -> None:
    defauts = yaml.safe_load((ANSIBLE / "roles" / "pare_feu" / "defaults" / "main.yml").read_text())
    assert {"port": "123", "proto": "udp"} in defauts["pare_feu_internes"]["observation"]
    assert {"port": "6443", "proto": "tcp"} in defauts["pare_feu_internes"]["cloud"]


def test_port_mtls_ouvert_aux_seuls_edges() -> None:
    defauts = yaml.safe_load((ANSIBLE / "roles" / "pare_feu" / "defaults" / "main.yml").read_text())
    assert defauts["pare_feu_depuis_edge"] == {"cloud": [{"port": "8443", "proto": "tcp"}]}
    assert "groups['edge']" in defauts["pare_feu_edges"]
    for ports in (defauts["pare_feu_internes"], defauts["pare_feu_publics"]):
        assert all(p["port"] != "8443" for liste in ports.values() for p in liste)


def test_images_tierces_par_empreinte_et_secrets_hors_variables() -> None:
    variables = yaml.safe_load((ANSIBLE / "group_vars" / "all.yml").read_text())
    for image in variables["images_tierces"].values():
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), image
    assert "postgres_mot_de_passe" not in variables  # secret : Ansible Vault (D9)


def test_playbook_verifie_les_images_en_premier() -> None:
    jeux = yaml.safe_load((ANSIBLE / "site.yml").read_text())
    assert jeux[0]["roles"] == ["images"]
    roles = [r if isinstance(r, str) else r["role"] for j in jeux for r in j.get("roles", [])]
    assert roles.index("pki") < roles.index("k3s") < roles.index("services")


def test_manifestes_edge_tolerent_la_coupure() -> None:
    gabarit = (ANSIBLE / "roles" / "services" / "templates" / "vidp.yaml.j2").read_text()
    for cle in ("node.kubernetes.io/unreachable", "node.kubernetes.io/not-ready"):
        assert f"{{key: {cle}, operator: Exists, effect: NoExecute}}" in gabarit
    assert "tolerationSeconds" not in gabarit  # sans délai : jamais évincé (banc S2-6)
    assert "hostNetwork: true" in gabarit  # Nginx : le pare-feu filtre le port 8443
    assert "image: {{ images_vidp[" in gabarit and ":latest" not in gabarit


def test_variables_d_essai_de_l_edge_et_etiquette_services() -> None:
    """edge_env_essai alimente l'env de l'Edge ; --tags services revérifie les images."""
    gabarit = (ANSIBLE / "roles" / "services" / "templates" / "vidp.yaml.j2").read_text()
    assert "hostvars[edge].edge_env_essai | default({})" in gabarit
    pieces = yaml.safe_load((ANSIBLE / "site.yml").read_text())
    etiquetees = [p["name"] for p in pieces if "services" in p.get("tags", [])]
    assert len(etiquetees) == 3
    assert any("Images vérifiées" in nom for nom in etiquetees)
    # Une image changée est aussi copiée et importée sans registre quand seuls les services
    # sont rejoués (D12).
    assert any("sans registre" in nom for nom in etiquetees)


def test_revocation_redemarre_nginx_et_l_edge() -> None:
    """#178 : Nginx ne relit crl.pem qu'au démarrage ; l'Edge charge son certificat au démarrage.
    L'empreinte de chacun dans le gabarit du pod fait redémarrer le pod quand le fichier change."""
    gabarit = (ANSIBLE / "roles" / "services" / "templates" / "vidp.yaml.j2").read_text()
    lire = "{{ lookup('ansible.builtin.file', services_pki_travail ~ "
    assert f"vidp/crl-sha256: {lire}'/crl.pem')" in gabarit
    assert f"vidp/certificat-sha256: {lire}'/' ~ edge ~ '.crt')" in gabarit
    roles = ANSIBLE / "roles"
    services = yaml.safe_load((roles / "services" / "defaults" / "main.yml").read_text())
    pki = yaml.safe_load((roles / "pki" / "defaults" / "main.yml").read_text())
    assert services["services_pki_travail"] == pki["pki_travail"]


def test_deploiement_sans_internet() -> None:
    """D12 : aucune machine ne télécharge ; adresse privée sans route par défaut."""
    variables = (ANSIBLE / "group_vars" / "all.yml").read_text()
    assert "or ansible_host" in variables and "interface_privee" in variables
    commun = (ANSIBLE / "roles" / "commun" / "tasks" / "main.yml").read_text()
    assert "update_cache" not in commun and "deb:" in commun
    paquets = yaml.safe_load((ANSIBLE / "roles" / "commun" / "defaults" / "main.yml").read_text())
    assert paquets["commun_paquets"][-1]["chemin"].split("/")[-1].startswith("chrony_")
    assert all(len(p["empreinte"]) == 64 for p in paquets["commun_paquets"])
    for role in (ANSIBLE / "roles").iterdir():
        for fichier in (role / "tasks").glob("*.yml"):
            texte = fichier.read_text()
            # Aucune tâche ne lit un dépôt (retirer un paquet n'en demande pas).
            assert "update_cache" not in texte, fichier
    importer = (ANSIBLE / "roles" / "images" / "tasks" / "importer.yml").read_text()
    assert "images_absentes" in importer and "fstrim" in importer
    # Archive produite seulement pour une image absente d'au moins un nœud (#256), une à la
    # fois, cloud-worker d'abord.
    assert importer.index("images ls -q") < importer.index("include_tasks: importer_une.yml")
    assert "'images_a_copier') | flatten | unique" in importer
    assert "selectattr('key', 'equalto', vidp['cloud-worker'])" in importer


def test_import_des_images_sans_archive_sur_le_noeud() -> None:
    """#256 (T6) : une image à la fois, lue par SSH ; l'archive n'est plus copiée dans la VM."""
    une = (ANSIBLE / "roles" / "images" / "tasks" / "importer_une.yml").read_text()
    copier, importer, effacer = yaml.safe_load(une)
    assert "skopeo --override-os=linux" in copier["ansible.builtin.shell"]["cmd"]
    for tache in (copier, importer, effacer):
        assert tache["run_once"] and tache["delegate_to"] == "localhost"
    assert importer["timeout"] > 0 and importer["loop"] == "{{ ansible_play_hosts }}"
    assert importer["when"] == "image.key in hostvars[hote].images_absentes"
    commande = importer["ansible.builtin.shell"]["cmd"]
    assert "< {{ archive | quote }}" in commande
    assert "'' if locale else 'ssh '" in commande  # job « Ansible » : connexion locale
    # En local, l'archive va au groupe de commandes, pas seulement à la dernière (« && »).
    assert "('{ ' ~ distante ~ '; }') if locale" in commande
    distante = importer["vars"]["distante"]
    assert distante.index("images import --local --discard-unpacked-layers -") < distante.index(
        "images tag --force")
    assert "ansible.builtin.copy" not in une and "/var/lib/vidp/images" not in une
    assert "ServerAliveInterval" in importer["vars"]["options"]
    # Archive effacée du poste seulement quand l'inventaire le demande (Codespace).
    assert effacer["when"] == "images_archives == 'effacer'"
    defauts = yaml.safe_load((ANSIBLE / "roles" / "images" / "defaults" / "main.yml").read_text())
    assert defauts["images_archives"] == "garder"


def test_verification_des_images_en_cache() -> None:
    """#254 : le rôle images passe par le cache des vérifications ; preuve sans Internet en CI."""
    images = (ANSIBLE / "roles" / "images" / "tasks" / "main.yml").read_text()
    assert "--cache" in images and '"{{ cache_controle }}/signatures"' in images
    workflow = (RACINE / ".github" / "workflows" / "vm.yml").read_text()
    assert "Second passage, poste de contrôle sans Internet" in workflow
    assert "ip netns exec controle" in workflow
def test_durcissement_s5_2() -> None:
    """D9 : aucun conteneur privilégié ; eBPF avec BPF et PERFMON seulement ; SSH par clé."""
    gabarit = (ANSIBLE / "roles" / "services" / "templates" / "vidp.yaml.j2").read_text()
    assert "privileged: true" not in gabarit
    assert gabarit.count("capabilities: {drop: [ALL], add: [BPF, PERFMON]}") == 1
    assert "add:" not in gabarit.replace("add: [BPF, PERFMON]", "")
    commun = (ANSIBLE / "roles" / "commun" / "tasks" / "main.yml").read_text()
    for ligne in ("PasswordAuthentication no", "KbdInteractiveAuthentication no",
                  "PermitRootLogin prohibit-password"):
        assert ligne in commun
    assert "/etc/ssh/sshd_config.d/00-vidp.conf" in commun and "sshd -t -f %s" in commun
