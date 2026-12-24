"""Injecteur du test de charge du Cloud (T5, #221) : rejoue les sorties d'un Edge au rythme d'un
ou de deux flux, par le client F4 de l'Edge et le mTLS (docs/PROTOCOLE.md, « Test de charge du
Cloud à deux flux »).

Il tourne sur la VM `edge-a`, services de l'Edge arrêtés, dans l'image de l'Edge (même client,
même certificat, même chemin réseau, même horloge) : `experiments/charge/lancer.py` le lance
dans un pod. Il se lance aussi à la main contre le Compose de développement, jamais pour une
mesure.

Calendrier d'un flux, à partir de t0 (règle du protocole) :
- `video.json` à t0, avec un identifiant de vidéo propre à l'essai et au flux ;
- le segment n (360p puis 480p) à t0 + 6 (n + 1) s ; le bloc k (brouillon puis Opus) à
  t0 + 30 (k + 1) s ;
- à un même instant, l'ordre du contrat : vidéo, sous-titres, 360p, audio Opus, 480p ;
- le corpus est rejoué en boucle ; la numérotation et les positions continuent d'une boucle à
  l'autre, si bien qu'aucune clé n'est envoyée deux fois.

Les envois ne s'attendent pas entre eux : chacun part à son heure dans un fil d'un groupe de
`fils`, et un Cloud lent ne décale pas le calendrier. Un envoi qui part plus de 1 s après son
heure rend l'essai invalide (la charge n'est plus celle prévue). Comme l'Edge (D3), un envoi
non confirmé (404, 5xx, Cloud injoignable) est réessayé après un délai qui double, jusqu'à la
fin des envois en vol ; un nouvel essai n'est pas tenu au calendrier. 403, 409 et 422 ne sont
pas réessayés.

Sorties dans `sortie/`, écrites au fil de l'eau sauf le résumé :
- `injecteur.csv` : le format lu par l'analyseur (`experiments/analyseur/charge.py`, #247), une
  ligne par appel, colonnes `cle, flux, variante, prevu, debut, fin, statut` (code HTTP, vide si
  l'appel n'a pas abouti) ;
- `injecteur.jsonl` : les mêmes appels avec le détail (tentative, durée, retard, octets, erreur) ;
- `injecteur.json` : résumé, écrit en dernier.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import json
import logging
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

try:
    from experiments.charge import corpus as corpus_mod
except ImportError:  # dans le pod : corpus.py est à côté de ce fichier
    import corpus as corpus_mod  # type: ignore[no-redef]

from edge.envoyeur import Client, CloudInjoignable, ConfigEnvoyeur, Requete, backoff

log = logging.getLogger("charge.injecteur")

# Ordre d'envoi à un même instant (contrat de #20, INTERFACES section 7).
RANG = {"video": 0, "st": 1, "360p": 2, "opus": 3, "480p": 4}
CONFIRME = frozenset({200, 201})
REFUSE = frozenset({403, 409, 422})
RETARD_MAX_S = 1.0  # règle de validité du protocole
JOURNAL = "injecteur.jsonl"
CSV = "injecteur.csv"
COLONNES_CSV = ("cle", "flux", "variante", "prevu", "debut", "fin", "statut")  # analyseur, #247
RESUME = "injecteur.json"
# Connexion gardée ouverte puis fermée par le serveur pendant l'attente (uvicorn la ferme après
# 5 s d'inactivité ; Nginx après 75 s) : la requête est refaite aussitôt sur une connexion neuve,
# une fois, comme le font les clients HTTP pour une requête idempotente.
CONNEXION_PERIMEE = ("BrokenPipeError", "ConnectionResetError", "RemoteDisconnected")


def iso(t: float) -> str:
    """Horodatage UTC à la milliseconde (CLAUDE.md, D8)."""
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z")


@dataclass(frozen=True)
class Flux:
    """Un flux rejoué : son nom (C1, C6), son corpus et l'identifiant de sa vidéo."""

    nom: str
    corpus: Path
    video: str
    manifeste: dict = field(compare=False, repr=False)


@dataclass(frozen=True, order=True)
class Envoi:
    prevu: float
    rang: int
    flux_rang: int
    numero: int
    tentative: int = 1
    flux: str = field(default="", compare=False)
    variante: str = field(default="", compare=False)  # video, st, 360p, opus, 480p
    element: dict | None = field(default=None, compare=False, repr=False)
    boucle: int = field(default=0, compare=False)


def calendrier(f: Flux, flux_rang: int, t0: float, duree_s: float) -> list[Envoi]:
    """Envois d'un flux pendant `duree_s` secondes à partir de t0 (premières tentatives)."""
    m = f.manifeste
    seg_s, bloc_s = m["segment_s"], m["bloc_audio_s"]
    par_cle = {(e["variante"], e["numero"]): e for e in m["elements"]}
    envois = [Envoi(t0, RANG["video"], flux_rang, 0, flux=f.nom, variante="video")]
    n = 0
    while seg_s * (n + 1) <= duree_s:
        boucle, i = divmod(n, m["segments"])
        for v in ("360p", "480p"):
            envois.append(Envoi(t0 + seg_s * (n + 1), RANG[v], flux_rang, n, flux=f.nom,
                                variante=v, element=par_cle[(v, i)], boucle=boucle))
        n += 1
    k = 0
    while bloc_s * (k + 1) <= duree_s:
        boucle, i = divmod(k, m["blocs"])
        for v in ("st", "opus"):
            envois.append(Envoi(t0 + bloc_s * (k + 1), RANG[v], flux_rang, k, flux=f.nom,
                                variante=v, element=par_cle[(v, i)], boucle=boucle))
        k += 1
    return sorted(envois)


def requete(envoi: Envoi, f: Flux, node: str, t0: float) -> Requete:
    """Le PUT de F4 de cet envoi, avec la clé et les positions de l'essai."""
    m = f.manifeste
    decalage = envoi.boucle * m["duree_s"]  # position de la boucle dans la vidéo rejouée
    n, video = quote(node), quote(f.video)
    if envoi.variante == "video":
        meta = json.loads((f.corpus / m["video"]["fichier"]).read_text())
        meta.update(node=node, video=f.video, debut=iso(t0), mode="direct",
                    titre=f"Charge {f.nom}")
        return Requete(f"/api/v1/videos/{n}/{video}", json.dumps(meta).encode(),
                       {"Content-Type": "application/json"})
    e = envoi.element or {}
    corps = (f.corpus / e["fichier"]).read_bytes()
    if envoi.variante == "st":
        st = json.loads(corps)
        st.update(node=node, video=f.video, bloc=envoi.numero, reprise=0,
                  debut_s=round(e["debut_s"] + decalage, 3), produit=iso(envoi.prevu))
        ecart = st["debut_s"] - json.loads(corps)["debut_s"]  # segments en temps de vidéo
        st["segments"] = [dict(s, debut_s=round(s["debut_s"] + ecart, 3),
                               fin_s=round(s["fin_s"] + ecart, 3)) for s in st["segments"]]
        return Requete(f"/api/v1/sous-titres/{n}/{video}/{envoi.numero}",
                       json.dumps(st, ensure_ascii=False).encode(),
                       {"Content-Type": "application/json"})
    entetes = {"X-VidP-Sha256": e["sha256"], "X-VidP-Duree-S": str(e["duree_s"]),
               "X-VidP-Debut-S": str(round(e["debut_s"] + decalage, 3)),
               "X-VidP-Reprise": "0", "X-VidP-Produit": iso(envoi.prevu)}
    if envoi.variante == "opus":
        return Requete(f"/api/v1/audio/{n}/{video}/{envoi.numero}", corps,
                       {"Content-Type": "audio/ogg", **entetes})
    return Requete(f"/api/v1/segments/{n}/{video}/{envoi.variante}/{envoi.numero}", corps,
                   {"Content-Type": "video/mp2t", **entetes})


def cle(envoi: Envoi, node: str, f: Flux) -> str:
    if envoi.variante == "video":
        return f"{node}/{f.video}"
    return f"{node}/{f.video}/{envoi.numero}/{envoi.variante}"


@dataclass
class Config:
    cloud_url: str
    node: str
    flux: list[Flux]
    sortie: Path
    duree_s: float  # envois du calendrier : chauffe + charge (protocole : 5 + 20 min)
    vol_s: float  # nouveaux essais encore permis ensuite (protocole : 5 min)
    fils: int = 16
    demarrage_s: float = 2.0  # t0 = maintenant + demarrage_s
    tls_ca: Path | None = None
    tls_cert: Path | None = None
    tls_cle: Path | None = None
    delai_connexion_s: float = 3.0
    delai_requete_s: float = 30.0
    essai_base_s: float = 1.0
    essai_plafond_s: float = 30.0


class Injecteur:
    def __init__(self, cfg: Config, horloge=time.time) -> None:
        self.cfg = cfg
        self.horloge = horloge
        self.client = Client(ConfigEnvoyeur(
            racine=cfg.sortie, cloud_url=cfg.cloud_url, tls_ca=cfg.tls_ca, tls_cert=cfg.tls_cert,
            tls_cle=cfg.tls_cle, delai_connexion_s=cfg.delai_connexion_s,
            delai_requete_s=cfg.delai_requete_s))
        self.flux = {f.nom: f for f in cfg.flux}
        self._file: list[Envoi] = []
        self._cond = threading.Condition()
        self._en_vol = 0
        self._verrou_journal = threading.Lock()
        self._lignes: list[dict] = []
        self._csv: csv.DictWriter | None = None
        self.t0 = 0.0

    # --- Journal -----------------------------------------------------------------------------

    def _noter(self, ligne: dict) -> None:
        with self._verrou_journal:
            self._lignes.append(ligne)
            self._journal.write(json.dumps(ligne, ensure_ascii=False) + "\n")
            self._journal.flush()
            if self._csv is not None:
                self._csv.writerow({k: ligne[k] for k in COLONNES_CSV[:-1]}
                                   | {"statut": "" if ligne["code"] is None else ligne["code"]})
                self._fichier_csv.flush()

    # --- Un envoi (fil du groupe) ------------------------------------------------------------

    def _envoyer(self, envoi: Envoi) -> None:
        f = self.flux[envoi.flux]
        debut = self.horloge()
        t = time.perf_counter()
        code, statut, erreur, octets, reconnexion = None, None, None, 0, False
        try:
            r = requete(envoi, f, self.cfg.node, self.t0)
            octets = len(r.corps)
            try:
                code, corps = self.client.put(r)
            except CloudInjoignable as e:
                if not str(e).startswith(CONNEXION_PERIMEE):
                    raise
                reconnexion = True  # client.put a déjà fermé la connexion
                code, corps = self.client.put(r)
            try:
                statut = json.loads(corps).get("statut") or json.loads(corps).get("erreur")
            except ValueError:
                statut = None
        except CloudInjoignable as e:
            erreur = str(e)[:300]
        except Exception as e:  # noqa: BLE001 : journalisé, l'injecteur continue
            erreur = f"{type(e).__name__}: {e}"[:300]
        duree = time.perf_counter() - t
        fin = self.horloge()
        self._noter({
            "cle": cle(envoi, self.cfg.node, f), "flux": f.nom, "variante": envoi.variante,
            "numero": envoi.numero, "tentative": envoi.tentative, "prevu": iso(envoi.prevu),
            "debut": iso(debut), "fin": iso(fin), "duree_s": round(duree, 4),
            "retard_s": round(debut - envoi.prevu, 4), "code": code, "statut": statut,
            "octets": octets, "reconnexion": reconnexion, "erreur": erreur})
        if code not in CONFIRME and code not in REFUSE:
            prochain = fin + backoff(envoi.tentative, self.cfg.essai_base_s,
                                     self.cfg.essai_plafond_s)
            if prochain < self.fin_vol:
                self._ajouter(replace(envoi, prevu=prochain, tentative=envoi.tentative + 1))
        with self._cond:
            self._en_vol -= 1
            self._cond.notify_all()

    def _ajouter(self, envoi: Envoi) -> None:
        with self._cond:
            heapq.heappush(self._file, envoi)
            self._cond.notify_all()

    # --- Boucle principale -------------------------------------------------------------------

    def executer(self) -> dict:
        cfg = self.cfg
        cfg.sortie.mkdir(parents=True, exist_ok=True)
        self.t0 = self.horloge() + cfg.demarrage_s
        self.fin_envois = self.t0 + cfg.duree_s
        self.fin_vol = self.fin_envois + cfg.vol_s
        for rang, f in enumerate(cfg.flux):
            for e in calendrier(f, rang, self.t0, cfg.duree_s):
                heapq.heappush(self._file, e)
        log.info("injecteur : %d envois prévus, t0 = %s", len(self._file), iso(self.t0))
        with (cfg.sortie / JOURNAL).open("w") as self._journal, \
                (cfg.sortie / CSV).open("w", newline="", encoding="utf-8") as self._fichier_csv, \
                ThreadPoolExecutor(cfg.fils, thread_name_prefix="envoi") as pool:
            self._csv = csv.DictWriter(self._fichier_csv, fieldnames=COLONNES_CSV)
            self._csv.writeheader()
            while True:
                with self._cond:
                    while True:
                        maintenant = self.horloge()
                        if maintenant >= self.fin_vol or (not self._file and not self._en_vol):
                            envoi = None
                            break
                        if self._file and self._file[0].prevu <= maintenant:
                            envoi = heapq.heappop(self._file)
                            self._en_vol += 1
                            break
                        attente = (self._file[0].prevu - maintenant) if self._file else 1.0
                        self._cond.wait(min(attente, 1.0))
                if envoi is None:
                    break
                pool.submit(self._envoyer, envoi)
            restants = len(self._file)  # nouveaux essais abandonnés à la fin des envois en vol
        resume = self.resume(restants)
        (cfg.sortie / RESUME).write_text(json.dumps(resume, indent=1, ensure_ascii=False) + "\n")
        return resume

    def resume(self, abandonnes: int = 0) -> dict:
        premieres = [li for li in self._lignes if li["tentative"] == 1]
        en_retard = [li for li in premieres if li["retard_s"] > RETARD_MAX_S]
        codes = Counter(f"{li['variante']}:{li['code']}" for li in self._lignes)
        confirmes = {li["cle"] for li in self._lignes if li["code"] in CONFIRME}
        prevus = len(premieres)
        raisons = []
        if en_retard:
            pire = max(en_retard, key=lambda li: li["retard_s"])
            raisons.append(f"{len(en_retard)} envoi(s) partis plus de {RETARD_MAX_S:g} s après "
                           f"leur heure (pire : {pire['cle']}, {pire['retard_s']:.3f} s)")
        return {
            "schema": 1, "node": self.cfg.node, "cloud_url": self.cfg.cloud_url,
            "t0": iso(self.t0), "fin_envois": iso(self.fin_envois), "fin_vol": iso(self.fin_vol),
            "fin": iso(self.horloge()), "duree_s": self.cfg.duree_s, "vol_s": self.cfg.vol_s,
            "fils": self.cfg.fils,
            "flux": {f.nom: {"video": f.video, "corpus": str(f.corpus),
                             "empreinte": f.manifeste["empreinte"],
                             "source": f.manifeste["source"]} for f in self.cfg.flux},
            "envois_prevus": prevus, "tentatives": len(self._lignes),
            "confirmes": len(confirmes), "non_confirmes": prevus - len(confirmes),
            "nouveaux_essais_abandonnes": abandonnes, "codes": dict(sorted(codes.items())),
            "retard_max_s": max((li["retard_s"] for li in premieres), default=0.0),
            "en_retard": len(en_retard), "invalide": raisons,
        }


def identifiant_video(prefixe: str, flux: str) -> str:
    """Identifiant valide dans une adresse (IDENT du contrat) : minuscules, chiffres, tirets."""
    brut = f"{prefixe}-{flux}".lower()
    propre = "".join(c if c.isalnum() and c.isascii() else "-" for c in brut).strip("-")
    return propre


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Injecteur du test de charge du Cloud (T5)")
    p.add_argument("--cloud-url", required=True)
    p.add_argument("--node", required=True, help="nom du nœud, celui du certificat (edge-a)")
    p.add_argument("--flux", action="append", required=True, metavar="NOM=CORPUS",
                   help="un flux et son corpus ; deux fois pour 2F")
    p.add_argument("--prefixe", required=True, help="préfixe des identifiants de vidéo")
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--duree", type=float, default=1500.0, help="chauffe + charge (s)")
    p.add_argument("--vol", type=float, default=300.0, help="envois en vol ensuite (s)")
    p.add_argument("--fils", type=int, default=16)
    p.add_argument("--tls-ca", type=Path)
    p.add_argument("--tls-cert", type=Path)
    p.add_argument("--tls-cle", type=Path)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    flux = []
    for texte in args.flux:
        nom, _, chemin = texte.partition("=")
        manifeste = corpus_mod.verifier(Path(chemin))
        flux.append(Flux(nom, Path(chemin), identifiant_video(args.prefixe, nom), manifeste))
    cfg = Config(args.cloud_url, args.node, flux, args.sortie, args.duree, args.vol, args.fils,
                 tls_ca=args.tls_ca, tls_cert=args.tls_cert, tls_cle=args.tls_cle)
    resume = Injecteur(cfg).executer()
    print(json.dumps({k: resume[k] for k in ("envois_prevus", "confirmes", "retard_max_s",
                                             "invalide")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
