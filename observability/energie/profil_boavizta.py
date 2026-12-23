"""Paramètres Boavizta d'un processeur, calculés par le code de Boavizta lui-même (S4-4).

Le modèle de Boavizta ajuste P(x) = a·ln(b·(x + c)) + d sur le TDP du processeur (scipy). Plutôt
que de refaire cet ajustement, on appelle leur paquet, dans un environnement isolé (il fixe une
version de FastAPI incompatible avec le projet) :

    uvx --from boaviztapi==3.0.0 python observability/energie/profil_boavizta.py \\
        "Intel Xeon Gold 6230"

Le nom vient de `lscpu` (« Model name ») sur la VM. Il affiche le bloc à recopier dans le fichier
des machines : TDP, fils d'exécution, famille (pour choisir la microarchitecture CCF) et a, b, c, d.
"""

from __future__ import annotations

import importlib.metadata
import sys

from boaviztapi.models.component.cpu import attributes_from_cpu_name
from boaviztapi.models.consumption_profile.consumption_profile import (
    CPUConsumptionProfileModel,
)


def main() -> int:
    nom = " ".join(sys.argv[1:])
    trouve = attributes_from_cpu_name(nom, True) if nom else None
    if trouve is None:
        print(f"# « {nom} » inconnu de Boavizta (nom masqué dans la VM ?). Donner le vrai "
              "processeur (hébergeur, /proc/cpuinfo de l'hôte) ou décrire la machine à la main.",
              file=sys.stderr)
        return 1
    nom_trouve, fabricant, famille, gamme, tdp, coeurs, fils = trouve[:7]
    modele = CPUConsumptionProfileModel()
    params = modele.compute_consumption_profile_model(
        cpu_manufacturer=fabricant, cpu_model_range=gamme, cpu_tdp=tdp)
    version = importlib.metadata.version("boaviztapi")
    print(f"# {nom_trouve} : {fabricant}, famille {famille}, gamme {gamme}, TDP {tdp} W, "
          f"{coeurs} cœurs, {fils} fils ; paramètres {modele.params.source} (boaviztapi {version})")
    if fils:
        print(f"fils_cpu_physique = {fils}")
    else:
        print("# fils_cpu_physique : inconnu de Boavizta, à prendre sur la fiche du fabricant")
    print("boavizta = { " + ", ".join(f"{k} = {float(v):.6g}" for k, v in params.items()) + " }")
    return 0


if __name__ == "__main__":
    sys.exit(main())
