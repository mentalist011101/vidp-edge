# Interfaces de la tranche minimale (sprint 1)

Contrat entre les blocs du pipeline pour la tranche verticale du sprint 1, adopté le 2026-12-11 (issue #69). Il s'appuie sur D1, D3, D4, D7, D8, D11 et S1-a du [journal](JOURNAL.md) et sur le code existant (`common/ids.py`, `common/timeutil.py`, `edge/settings.py`). Objectif : que chacun code son bloc en parallèle, le teste seul avec un bouchon, et que l'intégration se limite à brancher.

**Décisions de Luciano du 2026-12-11** (reportées dans le journal) :

- **Numérotation unique qui survit aux coupures** : une coupure de la caméra ne crée pas de nouvelle vidéo ; segments et blocs audio gardent une numérotation continue et unique (section 3). Ajouté à D3.
- **API JSON pour un front React** développé à part : le Cloud expose une API de lecture en JSON (section 8) ; les pages générées par le serveur avec htmx sont abandonnées. Révision de D11.
- **Deux Edge dans le Compose de développement**, pour simuler deux machines (D2).
- **Un seul conteneur par Edge** : sur une même machine Edge, le découpeur, le transcripteur et l'envoyeur tournent dans le même conteneur, chacun dans son propre fil d'exécution, avec le volume de l'Edge pour seule interface entre eux (section 5).

Les points encore ouverts sont marqués **[OUVERT]** et regroupés en section 10.

## 1. Périmètre

Une vidéo C1 rejouée par la caméra simulée traverse un Edge, arrive au Cloud une seule fois et devient lisible sur la page, avec le brouillon de sous-titres. Tout tourne dans `docker-compose.dev.yml`.

Hors tranche (sprints suivants) : buffer SQLite et priorités fines (S2-1), backoff et coupure WAN (S2-2), mTLS et Nginx (S5), retranscription au Cloud et envoi de l'audio (S3), substitution du 360p dans la liste 480p (S0-3), k3s.

## 2. Les blocs

| Bloc | Rôle | Entrée | Sortie | Propriétaire | Tâche |
|---|---|---|---|---|---|
| B1 Caméra simulée | Rediffuser une vidéo à vitesse réelle comme une caméra IP | Fichier H.264 ≤ 720p | Flux RTSP (F1) | Agent A ; Serena relit et présente | S1-1 |
| B2 Découpeur | Un seul ffmpeg, trois sorties ; numéroter, horodater, relancer | Flux RTSP (F1) | Segments, blocs audio et descripteurs dans le volume de l'Edge (F2) | Luciano | S1-2 |
| B3 Transcripteur brouillon | Transcrire chaque bloc audio de 30 s | Blocs audio (F2) | Sous-titres JSON (F3) | Agent A | S1-3 |
| B4 Envoyeur | Envoyer au Cloud tout élément prêt, jusqu'à confirmation | Descripteurs (F2) | Appels HTTP (F4) | Agent B ; Serena relit et présente | S1-5 |
| B5 Réception Cloud | Enregistrer sans doublon, stocker, construire les listes HLS, servir l'API de lecture | Appels HTTP (F4) | Base, fichiers, API de lecture (F5), listes HLS (F6) | Agent C ; Douglas relit et présente | S1-4 |
| B6 Front | Liste des vidéos, lecture, transcription (React) | F5 et F6 | Page | Ida | S1-6 suite |
| B7 Cas de test | Fabriquer les cas limites du son | C1, C6, C9 | Fichiers de test | Agent A | S1-7 |

B7 n'a pas d'interface : il fournit des entrées à B1 et B3.

**Répartition du 2026-12-15** : les blocs non commencés de Serena, Douglas et Ida sont repris par des agents de code (A, B, C), chacun dans sa session ; Serena et Douglas relisent et présentent leurs blocs à la démo ; Ida garde le front React (B6). L'agent D tient la plateforme, l'intégration (tests de bout en bout) et les documents partagés, dont ce contrat. Luciano relit et fusionne toutes les PR.

```
B1 caméra ──F1 RTSP──► B2 découpeur ──F2 fichiers──► B3 transcripteur
                              │                          │
                              └────── F2 descripteurs ◄──┘ (F3 sous-titres)
                                          │
                                     B4 envoyeur ──F4 HTTP──► B5 Cloud ──F5 JSON / F6 HLS──► B6 front
```

## 3. Conventions communes

**Identifiants**

- `node` = `EDGE_NODE_ID` (`edge-a`, `edge-b`).
- `video` = nom du flux + date de première capture en UTC, en `[a-z0-9-]` seulement : `cam1-20261214-090000`. Une vidéo commence quand l'Edge ne trouve pas d'état pour ce flux (premier démarrage) ; une coupure de la caméra ou un redémarrage de ffmpeg **ne crée pas** de nouvelle vidéo.
- **Numérotation unique** (décision du 2026-12-11) : dans une vidéo, les segments sont numérotés `0, 1, 2…` **sans jamais revenir en arrière** ; les blocs audio aussi, avec leur propre compteur. Le découpeur garde les compteurs dans `etat.json` (section 5) et relance ffmpeg avec `-start_number` (HLS) et `-segment_start_number` (audio) égaux au numéro suivant. Chaque démarrage de ffmpeg ouvre une nouvelle **reprise** (`0` au premier démarrage, puis `1`, `2`…), portée par chaque élément.
- **Clé d'envoi** : `EventId(node, video, segment, variante).key()` (D3), dans `common/ids.py`. Le 4e champ s'appelle `variante` (tranché le 2026-12-15, section 10), comme dans les chemins de F4 et les descripteurs ; il prend les valeurs `360p`, `480p` ou `st` (sous-titres, avec `segment` = numéro du bloc) ; il est absent pour la vidéo elle-même. Les descripteurs internes, jamais envoyés, utilisent `audio` (blocs audio) et `original` (morceaux de l'original, section 5). Comme les numéros ne reviennent jamais en arrière, une clé désigne un seul élément, coupures comprises.

**Temps**

- Horodatages en ISO 8601 UTC à la milliseconde avec `Z` (`common/timeutil.py`).
- Positions en secondes depuis le début de la vidéo (`debut_s`), jamais depuis le début d'un bloc ou d'une reprise. Chaque reprise a un **décalage** `decalage_s` : `0` pour la première ; pour les suivantes, le temps écoulé entre le début de la vidéo et son lancement, mais jamais moins que la fin du contenu déjà produit (`fin_s`), pour que les positions ne reculent pas. Un élément de la reprise commence à `decalage_s` + la somme des durées réelles des éléments qui le précèdent dans la reprise (en pratique `decalage_s + 6 × (n − n_r)`, `n_r` étant le premier numéro de la reprise). Le temps passé pendant une coupure n'a ni segment ni bloc.
- **Alignement** : à l'intérieur d'une reprise, un seul ffmpeg produit vidéo et son, donc même horloge (S1-a). Segments et blocs se rapprochent par `debut_s`, pas par leurs numéros, puisqu'une reprise peut s'arrêter au milieu d'un bloc.

**Fichiers et schémas**

- **Écriture atomique** (leçon de D4) : tout fichier lu par un autre bloc est écrit en `.tmp` puis renommé. Un fichier sans descripteur n'existe pas pour les autres blocs.
- **Modèles partagés** : les schémas JSON ci-dessous deviennent des modèles pydantic dans `common/contrat.py`, importés par l'Edge et le Cloud, avec un exemple valide par schéma dans `common/exemples/`. C'est ce qui évite que les deux côtés divergent.
- Chaque JSON porte `"schema": 1`.

## 4. F1 : caméra simulée → découpeur

| Point | Contrat |
|---|---|
| Adresse | `rtsp://camera:8554/cam1` dans le Compose (variable `EDGE_SOURCE_URL`) ; un flux par Edge (`cam1` pour `edge-a`, `cam2` pour `edge-b`) |
| Transport | RTSP par TCP (S1-a) : `-rtsp_transport tcp` côté Edge |
| Vidéo | H.264, ≤ 720p, ≤ 30 i/s (S1-a) ; C6 converti une fois à l'avance |
| Son | AAC (ou absent pour les cas de B7) |
| Rediffusion | `ffmpeg -re -stream_loop -1 -i fichier -c copy -f rtsp -rtsp_transport tcp …` vers MediaMTX ; option sans boucle pour un essai de bout en bout qui se termine |

**Tester seul.** B1 : `ffprobe -rtsp_transport tcp rtsp://localhost:8554/cam1` donne codec et résolution ; `ffmpeg -rtsp_transport tcp -i … -t 20 -f null -` lit 20 s sans erreur ; arrêter MediaMTX puis le relancer. B2 sans B1 : lire le fichier directement avec `-re`, ou une mire `-re -f lavfi -i testsrc2=size=1280x720:rate=30 -f lavfi -i sine` ; ffmpeg ne fait pas la différence.

## 5. F2 : volume de l'Edge (découpeur, transcripteur, envoyeur)

Racine : `EDGE_BUFFER_DIR` (`/data/buffer`), volume de l'Edge. Les trois blocs tournent dans le même conteneur (décision du 2026-12-11), mais ne se parlent que par ces fichiers : aucun appel direct de l'un à l'autre, ce qui permet de les tester seuls et de les séparer plus tard sans changer le contrat. Conséquence à savoir : le CPU de Whisper et celui de ffmpeg ne se distinguent plus par conteneur dans cAdvisor ; pour les mesures, il faudra les lire par processus.

```
/data/buffer/
  videos/<video>/
    video.json                 # métadonnées de la vidéo (schéma V), écrit une fois
    etat.json                  # compteurs et reprises du découpeur (schéma E)
    360p/seg_000017.ts
    480p/seg_000017.ts
    audio/blk_000003.wav
    audio/blk_000003.opus      # même bloc en Opus, écrit par le bloc audio (edge/audio.py, #126)
    original/orig_000017.ts    # morceau de l'original, recopié sans réencodage (2026-12-16)
    st/blk_000003.json         # sous-titres (schéma S, frontière F3)
  a-transcrire/<descripteur>.json   # écrit par B2, lu par B3
  a-envoyer/<descripteur>.json      # écrit par B2 et B3, lu par B4 (y compris le bloc Opus)
  envoye/<descripteur>.json         # déplacé par B4 après confirmation
  transcrit/<descripteur>.json      # descripteur audio déplacé par B3 après transcription
  originaux/<descripteur>.json      # écrit par B2, lu par le buffer (S2-3) ; jamais envoyé en traitement « edge »
  flux/<flux>.json                  # vidéo en cours du flux (interne à B2)
  politique.json                    # décision de la politique par flux (D5, #115, #134), écrit par B4, lu par B3
```

Le nom d'un descripteur est la clé avec `/` remplacé par `__` : `edge-a__cam1-20261214-090000__17__480p.json`.

**Formats des fichiers**

| Élément | Format |
|---|---|
| Segment vidéo | MPEG-TS, H.264 `veryfast`, CRF 23, plafonné à 800 kbit/s (360p) et 1 500 kbit/s (480p), image clé toutes les 2 s, 6 s, son AAC (S0-4, S1-a) |
| Bloc audio | WAV PCM 16 kHz mono 16 bits, 30 s (plus court en fin de reprise) |
| Bloc audio envoyé (2026-12-22) | Même bloc en **Opus**, conteneur Ogg, mono, 24 kbit/s (`ffmpeg -c:a libopus -b:a 24k -ac 1`, ffmpeg de Debian). Écrit par le bloc audio (`edge/audio.py`, #126), en `.tmp` puis renommé (D4) |
| Fin d'une vidéo (2026-12-23) | JSON `videos/<video>/fin.json` : `{"dernier_segment": 241, "fin": "…Z"}`, le corps de `PUT …/fin` tel quel (section 7) |
| Morceau d'original | MPEG-TS recopié de la source sans réencodage (`-c copy`), environ 6 s, coupé sur les images clés de la source (4e sortie du ffmpeg unique, décision du 2026-12-16, #85) ; aucun pour la mire |

Côté ffmpeg : `-f hls -hls_time 6 -hls_list_size 0 -hls_flags temp_file -start_number N -hls_segment_filename …/seg_%06d.ts` pour la vidéo ; `-f segment -segment_time 30 -segment_start_number B -segment_list …/blocs.csv -segment_list_type csv` pour l'audio. Un segment est complet quand il apparaît dans la liste tenue par ffmpeg ; le superviseur Python de B2 lit ces listes et écrit les descripteurs.

**Schéma D (descripteur d'élément prêt)**

```json
{
  "schema": 1,
  "type": "segment",
  "cle": "edge-a/cam1-20261214-090000/17/480p",
  "node": "edge-a",
  "video": "cam1-20261214-090000",
  "numero": 17,
  "variante": "480p",
  "reprise": 0,
  "fichier": "videos/cam1-20261214-090000/480p/seg_000017.ts",
  "octets": 1093120,
  "sha256": "9f2c4e…",
  "debut_s": 102.0,
  "duree_s": 6.0,
  "produit": "2026-12-14T09:01:48.412Z"
}
```

`type` vaut `video`, `segment`, `audio`, `original`, `st` ou `fin` (2026-12-23, voir plus bas). Pour `audio`, la variante distingue deux descripteurs :
- `audio` : le WAV, dans `a-transcrire/`, puis dans `transcrit/` une fois traité ; jamais envoyé ;
- `opus` : le même bloc en Opus, dans `a-envoyer/` (2026-12-22).

`original` va dans `originaux/` et n'est jamais envoyé en traitement `edge` ; en traitement `cloud`, il va dans `a-envoyer/`, voir plus bas. Le découpeur cherche un descripteur dans les cinq files avant d'en publier un, pour ne jamais republier un élément.

**Fin d'une vidéo** (décision de Luciano du 2026-12-23 ; proposition de B, option 1) : la fin passe par un descripteur, donc par le chemin commun de l'envoyeur (file, reprises, pertes, métriques), et non par une boucle à part.
- Descripteur : `type` = `fin`, `variante` = `fin`, `numero` absent ; **clé `edge-a/<video>/-/fin`**, au format en quatre champs de `EventId`. Option écartée : `edge-a/<video>/fin`, refusée par la vérification de la clé (`Descripteur._cle_coherente`). `reprise`, `debut_s` et `duree_s` sont absents.
- Fichier : `videos/<video>/fin.json`, contenant `{"dernier_segment": n, "fin": "…Z"}`, écrit en `.tmp` puis renommé (D4) ; `octets` et `sha256` sont ceux de ce fichier, `produit` = l'instant où il est écrit. Le descripteur va dans `a-envoyer/`, et l'envoyeur envoie le fichier tel quel à `PUT /api/v1/videos/{node}/{video}/fin`.
- `dernier_segment` : en traitement `edge`, le numéro du dernier segment publié ; en traitement `cloud`, le numéro du dernier morceau de l'original (décision du 2026-12-23, #128).
- **Quand** : seulement pour une source finie qui se termine sans erreur (fin d'un import, ou d'un fichier lu une seule fois en direct). Une caméra qui tourne en boucle n'en envoie jamais. Une source qui s'arrête sur une erreur n'en envoie pas : la vidéo reste « en cours ».
- **Priorité** 5 dans le buffer, après le 480p (4). Elle n'est pas nécessaire au Cloud, qui accepte une fin arrivée avant les derniers segments : `#EXT-X-ENDLIST` n'est écrit que lorsque tous les segments jusqu'à `dernier_segment` sont arrivés (`cloud/hls.py`). Elle évite seulement que la fin double des envois utiles.
- Réponses : 200 et 201 confirment, 404 (vidéo pas encore reçue) est réessayé, comme pour les autres éléments.
- Changement du code (B, dans la PR de l'envoi de la fin) : `fin` ajouté au `Literal` de `type` dans `Descripteur` et à `Variante` dans `common/contrat.py`, avec une vérification « `type` = `fin` ⇔ `variante` = `fin` et `numero` absent ».

**Morceaux de l'original** (décision de Luciano du 2026-12-16, option 1 de l'agent A, #87) : un descripteur par morceau, `type` = `original`, `variante` = `original`, `numero` = numéro du morceau. Les morceaux sont numérotés comme les segments : sans jamais revenir en arrière dans la vidéo, avec le compteur `prochain_original` de `etat.json` passé à ffmpeg à chaque relance, et `premier_original` dans chaque reprise. `debut_s` et `duree_s` viennent des bornes tenues par ffmpeg (même horloge que les segments, plus le `decalage_s` de la reprise) ; en direct, ces bornes suivent les images clés de la caméra et ne coïncident pas avec celles des segments : pour rattraper le segment *n*, on prend les morceaux qui couvrent `[debut_s, debut_s + duree_s)`. En traitement `edge`, le descripteur n'est **jamais envoyé** : il sert au buffer (S2-3) à protéger l'original tant que ses versions ne sont pas confirmées, puis à le supprimer (D4). Pour `video`, `numero`, `variante`, `reprise`, `debut_s` et `duree_s` sont `null`, et la clé vaut `edge-a/<video>/-/-` (champs absents de `EventId`).

**Schéma V (`video.json`)**

```json
{
  "schema": 1,
  "node": "edge-a",
  "video": "cam1-20261214-090000",
  "titre": "Caméra 1",
  "mode": "direct",
  "debut": "2026-12-14T09:00:00.000Z",
  "segment_s": 6,
  "bloc_audio_s": 30,
  "variantes": ["360p", "480p"],
  "audio": true,
  "traitement": "edge"
}
```

`debut` = instant où le découpeur lance ffmpeg pour la première fois (approximation, voir section 10). Pas de piste son (D1 bis) : `audio` = `false`, aucun bloc.

**Champ `traitement`** (décision de Luciano du 2026-12-22, #20, #114) : il dit qui analyse la vidéo.
- `edge` (Edge-first) : la valeur par défaut. Un `video.json` écrit sans ce champ reste valide et vaut `edge`.
- `cloud` (baseline Cloud-only, scénario obligatoire de l'énoncé) : l'Edge n'analyse rien. Le découpeur ne garde que la sortie « original » (`-c copy`), sans 360p, sans 480p et sans audio ; le transcripteur ne travaille pas. Chaque descripteur `original` est publié dans `a-envoyer/` au lieu de `originaux/`, et l'Edge l'envoie (section 7). Le Cloud transcode alors en 360p et 480p et transcrit avec le **même modèle final** qu'en Edge-first (D7 : comparaison juste). `variantes` garde `["360p", "480p"]` : ce sont les versions que le Cloud produira.
- Côté Edge, la valeur vient d'une variable d'environnement, `EDGE_TRAITEMENT` (`edge` par défaut). Le nom de cette variable reste à confirmer par l'agent B, qui la code.

**Vidéos importées** (décision du 2026-12-22, déléguée par Luciano à l'agent A, #113) : un fichier accepté par l'ingestion (`EDGE_IMPORTS_DIR/acceptes/<id>/`, S1-1) devient une vidéo `imp-<id>`, où `<id>` est l'identifiant de l'ingestion (nom du fichier ramené à `[a-z0-9-]`, puis les 12 premiers caractères de son SHA-256). Le nom est stable : un redémarrage retrouve la même vidéo, et deux dépôts du même contenu sont déjà refusés comme doublons. Dans `video.json` : `mode` = `import`, `titre` = nom du fichier déposé, `debut` = début de la découpe. Le découpeur lit `normalise.mp4` ; segments, blocs et descripteurs sont ceux du direct. **Original d'un import** : le fichier déposé, gardé tel quel dans `acceptes/<id>/source.<ext>`, sur le volume des imports hors du buffer plafonné. Le découpeur n'en fait donc pas de morceaux (aucun descripteur `original`), et la version normalisée n'est pas un original. Après un arrêt en cours de fichier, la reprise repart à `fin_s` (`-ss`, `decalage_s` = `fin_s`, numérotation continue) ; le fichier fini, `acceptes/<id>/decoupe.json` est écrit.

**Schéma E (`etat.json`, interne à B2)**

```json
{
  "schema": 1,
  "prochain_segment": 118,
  "prochain_bloc": 24,
  "prochain_original": 117,
  "fin_s": 780.317,
  "reprises": [
    {"reprise": 0, "lancee": "2026-12-14T09:00:00.000Z", "premier_segment": 0, "premier_bloc": 0, "premier_original": 0, "decalage_s": 0.0},
    {"reprise": 1, "lancee": "2026-12-14T09:11:42.317Z", "premier_segment": 105, "premier_bloc": 21, "premier_original": 105, "decalage_s": 702.317}
  ]
}
```

`fin_s` : position de la fin du dernier segment publié. Mis à jour (écriture atomique) avant chaque relance de ffmpeg et à chaque segment ou bloc publié. Au redémarrage du conteneur, le découpeur reprend la même vidéo à partir de cet état.

**Tester seul.** B2 : avec la mire, vérifier en pytest que les durées `#EXTINF` valent 6,000, que les blocs font 30,000 s, que chaque descripteur passe le modèle pydantic et que son `sha256` correspond au fichier ; tuer ffmpeg et vérifier que la numérotation continue sans trou ni doublon, avec `reprise` incrémentée. B3 : un court script découpe C1 en WAV de 30 s et dépose les descripteurs `audio` ; pas besoin de B2. B4 : des descripteurs et des fichiers factices (quelques octets suffisent), et un faux Cloud (section 7).

## 6. F3 : sous-titres (transcripteur → envoyeur, et corps d'API)

**Schéma S** (`st/blk_000003.json`, même corps envoyé au Cloud)

```json
{
  "schema": 1,
  "node": "edge-a",
  "video": "cam1-20261214-090000",
  "bloc": 3,
  "reprise": 0,
  "debut_s": 90.0,
  "duree_s": 30.0,
  "version": "brouillon",
  "modele": "small",
  "voix": true,
  "langue": "fr",
  "proba_langue": 0.97,
  "incertain": false,
  "segments": [
    {"debut_s": 90.42, "fin_s": 93.10, "texte": "Bonjour, je m'appelle Ida.", "logprob": -0.31}
  ],
  "produit": "2026-12-14T09:02:13.880Z",
  "calcul_s": 11.2
}
```

- Réglages de D7 révisé : small, faisceau 1, langue choisie entre `fr` et `en`, VAD, `condition_on_previous_text=False`, sans noms propres, repli de température par défaut.
- Les temps de faster-whisper sont relatifs au bloc : B3 ajoute le `debut_s` du bloc.
- Bloc sans voix (VAD) : `voix` = `false`, `segments` = `[]`, et le bloc est quand même envoyé, pour que la page sache qu'il est traité.
- `calcul_s` sert à vérifier le budget de 15 s par bloc (D7).
- **Brouillon abandonné** (D7, décision du 2026-12-22, déléguée par Luciano à l'agent A, #110) : `voix` = `true`, `segments` = `[]`, `langue` = `proba_langue` = `null`, `calcul_s` = temps passé avant l'abandon. Sens : « parole détectée, pas de brouillon, à transcrire au Cloud ». Un bloc transcrit avec de la voix a toujours au moins un segment, et un bloc sans parole a `voix` = `false` : la combinaison est donc sans ambiguïté. Le schéma, la table `sous_titres` et l'API ne changent pas. Deux causes, données dans le journal de l'Edge (champ `abandon`) :
  - `budget` : plus de 15 s de calcul (`EDGE_BUDGET_BLOC_S`) alors que le lien vers le Cloud est disponible ; Whisper tourne dans un processus à part, arrêté sur-le-champ ;
  - `retard` : garde-fou, bloc en attente depuis plus de `EDGE_RETARD_MAX_S` ; Whisper n'est pas lancé, seule la VAD décide entre `voix` = `false` et brouillon abandonné. Désactivé par défaut : le seuil relève de D5 et sera fixé par la mesure.
- **Lien disponible** (même décision) : le transcripteur le lit sur le volume, sans parler à l'envoyeur (section 5) : une confirmation du Cloud depuis moins de `EDGE_FENETRE_LIEN_S` (60 s), c'est-à-dire la date de modification du dossier `envoye/`, où l'envoyeur range chaque élément confirmé. Sans confirmation récente (démarrage, rien à envoyer, coupure), le lien est jugé coupé et le bloc est terminé quel que soit le temps : c'est l'erreur la moins coûteuse (du calcul en plus, jamais un sous-titre en moins pendant une coupure).
- `incertain` reste `false` tant que le seuil n'est pas fixé (section 10) ; le `logprob` moyen de chaque segment est enregistré pour le fixer plus tard.

**Tester seul.** Rejouer les blocs de C1 et les cas de B7 : sans son (aucun bloc), silences (`voix` = `false`), bruit ; vérifier le schéma et que `calcul_s` ≤ 15 sur la machine de développement (constat, pas une campagne de mesure).

## 7. F4 : API de réception du Cloud (envoyeur → Cloud)

En développement : HTTP simple vers `EDGE_CLOUD_URL` (`http://cloud:8000`). **En déploiement** (S5-1, #167) : toutes les routes de réception passent par l'entrée mTLS de Nginx (port 8443), et Nginx ne transmet à l'API qu'une requête portant un certificat client valide de notre CA. Toutes les écritures sont des **PUT adressés par la clé** : rejouer la même requête ne change rien (D3).

| Méthode et chemin | Corps | Réponses |
|---|---|---|
| `PUT /api/v1/videos/{node}/{video}` | JSON, schéma V | 201 créé ; 200 déjà reçu (identique) ; 409 même clé, contenu différent ; 422 invalide |
| `PUT /api/v1/segments/{node}/{video}/{variante}/{n}` | octets du `.ts`, `Content-Type: video/mp2t` ; en-têtes `X-VidP-Sha256`, `X-VidP-Duree-S`, `X-VidP-Debut-S`, `X-VidP-Reprise`, `X-VidP-Produit`. `variante` : `360p`, `480p`, ou `original` (morceau de l'original, traitement `cloud` seulement, 2026-12-22) | 201 ; 200 déjà reçu (même empreinte) ; 409 empreinte différente ; 404 `video_inconnue` ; 422 empreinte ne correspondant pas au corps, ou `original` pour une vidéo en traitement `edge` |
| `PUT /api/v1/audio/{node}/{video}/{bloc}` (2026-12-22) | octets du `.opus`, `Content-Type: audio/ogg` ; mêmes en-têtes que les segments | 201 ; 200 ; 409 ; 404 ; 422 |
| `PUT /api/v1/sous-titres/{node}/{video}/{bloc}` | JSON, schéma S | 201 ; 200 ; 409 ; 404 ; 422 |
| `PUT /api/v1/videos/{node}/{video}/fin` | `{"dernier_segment": 241, "fin": "…Z"}` ; `dernier_segment` = numéro du dernier segment en traitement `edge`, **numéro du dernier morceau de l'original** en traitement `cloud` (2026-12-23) | 201 ; 200 ; 404 |

- Corps de réponse : `{"cle": "edge-a/cam1-…/17/480p", "statut": "cree" | "deja_recu"}` ; en erreur `{"erreur": "video_inconnue", "detail": "…"}`.
- L'envoyeur considère **200 et 201 comme une confirmation** (déplacer le descripteur dans `envoye/`), **403, 409 et 422 comme une erreur à journaliser sans réessayer** (état `refuse`), et tout le reste (404, 5xx, délai dépassé) comme **à réessayer plus tard**. 404 arrive si un segment passe avant `video.json`. **Ordre d'envoi** (D1, complété le 2026-12-22) : vidéo, sous-titres, 360p, **audio Opus**, 480p. Les sous-titres les plus récents passent d'abord (D4). L'audio passe après l'extrait utile, mais avant le 480p, qui est le plus lourd. En traitement `cloud`, il n'y a que la vidéo et les morceaux de l'original.
- **Nœud et certificat** (décision de Luciano, 2026-12-23, S5-1) : sur l'entrée mTLS, **Nginx** compare le `{node}` de l'adresse au nom de nœud porté par le certificat client. S'ils diffèrent, Nginx répond lui-même `403` avec `{"erreur": "noeud_certificat", "detail": "…"}`, sans transmettre la requête à l'API. Cela vaut pour toutes les routes de F4. L'API du Cloud ne change pas : le certificat n'est lu qu'à un seul endroit. Option écartée : contrôle par l'API à partir d'un en-tête posé par Nginx (il touche chaque route, et l'en-tête serait falsifiable par une requête qui contournerait Nginx).
  - **400** (mis en œuvre par #167) : pas de certificat client, certificat d'une autre autorité, ou **certificat révoqué** (liste de révocation de Nginx, #178). Nginx ne transmet rien, et l'Edge **réessaie** (une poignée de main TLS refusée aussi), car la cause est de configuration et peut être corrigée sans perdre l'élément. Le nom de nœud d'un certificat est son CN, égal au nom d'inventaire Ansible et à `EDGE_NODE_ID`.
- **Fin d'une vidéo** (décision de Luciano, 2026-12-23) : l'envoyeur envoie `PUT …/fin` à la fin d'une source finie terminée sans erreur (B, après le mTLS), à partir d'un descripteur de type `fin` (section 5). Sans cet appel, la vidéo ne passe jamais à l'état « traitée » (F5), les listes ne reçoivent pas `#EXT-X-ENDLIST` (F6), et en traitement `cloud` les derniers blocs audio ne sont pas mis en file (#128).
- **Paliers** (D4) : l'audio est suspendu dès le palier 1, comme le 480p. Le brouillon reste alors le seul sous-titre : dégradation déclarée. L'audio n'est pas jeté et part au rattrapage.
- **Au Cloud** (tranché par l'agent D le 2026-12-22 sur délégation de Luciano ; S3-1 s'y aligne) :
  - **Bloc audio** reçu par `PUT /api/v1/audio/…` : il est stocké dans le volume du Cloud, puis un travail `retranscription` est mis en file. Ce travail porte **la clé de l'envoi**, `edge-a/<video>/<bloc>/opus`, pour relier journaux et horodatages de l'Edge et du Cloud (D8). Son résultat est la version `finale` des sous-titres du bloc, lue par F5 et les exports.
  - **Morceau de l'original** reçu par `PUT /api/v1/segments/…/original/{n}` : il n'entre **jamais** dans les listes HLS. Le Cloud produit lui-même ses segments 360p et 480p à partir des morceaux. Un travail `cloud-only` est mis en file avec la clé de l'envoi, `edge-a/<video>/<n>/original`. Le Cloud répond 422 si la vidéo est en traitement `edge`.
- Le Cloud enregistre `recu` (son horloge) pour chaque clé, en plus de `produit` envoyé par l'Edge (D8).
- Une caméra en boucle ne s'arrête jamais : `fin` n'est envoyée que si le flux s'arrête pour de bon (mode sans boucle).

**Tester seul.** B5 : pytest avec le client de test de FastAPI et la base PostgreSQL du Compose, segments produits par la mire ; cas obligatoires : même PUT deux fois → 201 puis 200, une seule ligne ; même clé, autre empreinte → 409 ; segment avant la vidéo → 404 ; liste HLS lisible par `ffprobe` et par le lecteur de S0-3. B4 : un faux Cloud d'une trentaine de lignes (FastAPI ou `http.server`) qui répond 201, puis 200 au rejeu, et 503 une fois sur trois ; vérifier que tout finit dans `envoye/` et que rien n'est renvoyé après confirmation.

## 8. F5 : API de lecture (Cloud → front)

Décision du 2026-12-11 : le front est une application **React** développée à part, qui ne lit que cette API et les listes HLS. Le Cloud ne génère plus de pages (révision de D11).

- **Une seule origine** : en déploiement, le front compilé (fichiers statiques) est servi par Nginx sous `/`, l'API sous `/api/v1` et les vidéos sous `/media`, donc pas de CORS. En développement, le serveur de développement du front (port 5173) appelle l'API ; le Cloud autorise cette origine par la variable `CLOUD_CORS_ORIGINS`.
- **Sans Internet à la démo (D12)** : le front est compilé à l'avance (CI ou poste) avec toutes ses dépendances, hls.js compris ; aucune ressource chargée depuis un CDN.
- Les noms de champs reprennent le `videos.json` des gabarits de la PR #68, avec des nombres là où ils avaient du texte.

`GET /api/v1/videos` → liste :

```json
[
  {
    "id": "edge-a/cam1-20261214-090000",
    "titre": "Caméra 1",
    "site": "edge-a",
    "etat": "en_cours",
    "debut": "2026-12-14T09:00:00.000Z",
    "duree_s": null,
    "retard_s": 7.4,
    "langue": "fr"
  }
]
```

`GET /api/v1/videos/{node}/{video}` → la même chose plus :

```json
{
  "hls": "/media/edge-a/cam1-20261214-090000/maitre.m3u8",
  "transcription": [
    {"t": 90.42, "fin": 93.10, "texte": "Bonjour, je m'appelle Ida.", "langue": "fr", "version": "brouillon"}
  ]
}
```

- `etat` : `en_cours` ou `traitee` ; `duree_s` = `null` en direct (le front affiche « direct »).
- `retard_s` = maintenant − (`debut` + fin du dernier segment continu reçu), pour l'affichage du retard (D1 ter).
- Le front interroge le détail toutes les 5 s (D3 : interrogation régulière par le navigateur).
- Le texte venu de l'API est affiché comme du texte, jamais injecté comme du HTML.
- La documentation OpenAPI générée par FastAPI (`/docs`) fait foi pour le front.

**Tester seul.** B6 : des fichiers JSON conformes à F5 servis par un faux serveur (ou des données d'exemple dans le front), et les segments de S0-3 pour la vidéo. B5 : comparer ses réponses aux mêmes fichiers d'exemple dans `common/exemples/`.

## 9. F6 : stockage et listes HLS du Cloud

```
/data/media/<node>/<video>/
  maitre.m3u8
  360p/index.m3u8   360p/seg_000017.ts
  480p/index.m3u8   480p/seg_000017.ts
  480p/complet.m3u8   (seulement après une substitution, quand tout le 480p est arrivé)
```

- Servi en développement par FastAPI sous `/media` (Nginx plus tard, D11).
- Une liste par variante plus une liste maîtresse ; `#EXT-X-PLAYLIST-TYPE:EVENT` pendant le traitement ; seulement la suite continue de segments depuis le premier ; `#EXT-X-ENDLIST` après `fin` (D11).
- `#EXTINF` = `X-VidP-Duree-S` reçu, pas la durée nominale.
- Quand `reprise` change entre deux segments consécutifs, le Cloud insère `#EXT-X-DISCONTINUITY` : une coupure de la caméra ne casse pas la lecture.
- **Bascule 360p/480p (S0-3 option A, S3-3, 2026-12-22)** : la liste 480p porte le segment 360p à la place d'un 480p en retard, sous la forme `../360p/seg_000017.ts`, encadré de `#EXT-X-DISCONTINUITY`. Sans cela, la liste 480p s'arrêterait au premier 480p manquant, car un lecteur HLS change de qualité selon le débit, pas selon les segments présents.
  - **Quand** : le segment n est substitué si son 480p n'est pas là et que la suite continue du 360p compte au moins `CLOUD_HLS_AVANCE_SUBSTITUTION` segments après n (2 par défaut, 0 : jamais). Un segment de retard est normal, puisque l'Edge envoie le 360p d'un segment avant son 480p (section 7).
  - **Figé** : une entrée publiée ne change plus. Une liste `EVENT` ne fait que grandir (RFC 8216, 6.2.1). Un segment substitué reste donc en 360p dans `index.m3u8`, même si son 480p arrive ensuite ; les substitutions sont gardées dans la table `substitutions` (migration 0004).
  - **Après** : quand la fin est connue et tout le 480p reçu, le Cloud écrit `480p/complet.m3u8` (`VOD`, 480p seulement), et la liste maîtresse pointe vers elle. Les nouveaux spectateurs ont le 480p complet ; ceux qui lisent déjà gardent `index.m3u8`, qui ne change pas.
  - La liste 360p n'emprunte jamais le 480p : le 360p passe avant dans l'ordre d'envoi.
- **Ce que lit le front (corrigé le 2026-12-22, #152, d'après le front #148)** :
  - le **lecteur** (hls.js) ne lit que `maitre.m3u8` (champ `hls`, section 8) ;
  - la **frise des segments** lit aussi les listes de variantes, dont l'adresse se déduit de `maitre.m3u8` : la variante au plus petit `BANDWIDTH` est le repli (360p), celle au plus grand la principale (480p) ;
  - la frise lit toujours `<variante>/index.m3u8`, même quand la maîtresse pointe vers `480p/complet.m3u8`. Ce renvoi signale seulement que tout le 480p est arrivé ; c'est `index.m3u8` qui garde la trace des substitutions ;
  - le front s'appuie sur ces éléments du format, qui ne doivent donc pas changer sans prévenir l'équipe du front :
    - les noms `seg_NNNNNN.ts` (numéro sur 6 chiffres) ;
    - la forme `../360p/seg_NNNNNN.ts` d'un segment substitué dans la liste 480p ;
    - `#EXT-X-DISCONTINUITY` dans la liste 360p, qui marque une nouvelle reprise ;
    - `#EXT-X-ENDLIST`, qui marque une liste terminée ;
    - la présence de `index.m3u8` pour chaque variante, du début à la fin.

## 10. Points encore ouverts

| Point | Source | Proposition pour la tranche |
|---|---|---|
| Mesure de confiance et seuil « incertain » | D1 bis | `logprob` moyen enregistré ; seuil plus tard |
| Définition de `debut` et de `lancee` | D8, S1-2 | Instant où le découpeur lance ffmpeg ; l'écart avec l'image réellement captée n'est pas mesuré (approximation déclarée) |

Points tranchés le 2026-12-11 : numérotation après une coupure (section 3) ; API JSON et front React (section 8) ; deux Edge dans le Compose de développement ; un seul conteneur par Edge (section 5).

Points tranchés le 2026-12-22 (proposition de l'agent D sur #20, validée par Luciano) : audio envoyé en Opus 24 kbit/s (variante `opus`, appel `PUT /api/v1/audio/…`), dans l'ordre vidéo, sous-titres, 360p, audio, 480p ; brut du mode Cloud-only envoyé par l'appel des segments (variante `original`), avec le champ `traitement` de `video.json`. Options écartées : WAV brut (≈ 11 % du volume vidéo, D7) ; réutiliser la clé `…/audio` du WAV, qui casserait la règle « une clé, un seul descripteur » ; audio avant le 360p, qui retarderait l'extrait utile ; un chemin séparé pour le brut (D11 : un seul mécanisme) ; **l'audio par l'appel des segments** (variante `audio`). Cet appel a la logique HLS d'un segment vidéo : `video/mp2t`, numéro de segment, listes réécrites à chaque réception. Un bloc audio a un autre type de contenu et une autre numérotation (par bloc), et il n'entre dans aucune liste. Un appel dédié garde chaque règle de réception simple. Option proposée par l'agent C, écartée le 2026-12-22. Parties Edge (encodage Opus dans B3, ordre dans B4, `EDGE_TRAITEMENT` dans B2) : codées par l'agent B (décision de Luciano du 2026-12-22) ; partie Cloud : S3-1, agent C.

Points tranchés le 2026-12-23 (décisions de Luciano) : `PUT …/fin`, que l'Edge n'envoyait pas (constat de #161), est ajouté à l'envoyeur par B après le mTLS ; `dernier_segment` vaut en traitement `cloud` le numéro du dernier morceau de l'original (proposition de l'agent C, #128) ; refus `403 noeud_certificat` par Nginx (section 7).

Point tranché le 2026-12-23 (#166) : la caméra simulée tourne **sur la machine de chaque Edge**, lue par l'interface locale. Une coupure WAN de l'Edge (D12 : `tc` sur toute la carte) ne doit pas couper sa source ; la caméra simule un appareil du réseau local (PROTOCOLE.md, « Essais de S6 », point 1).

Point tranché le 2026-12-15 : le 4e champ de `EventId` s'appelle `variante` (valeurs `360p`, `480p`, `st`), comme dans les chemins de F4 (section 3). Option écartée : garder `resolution`, inexact pour les sous-titres.

## 11. Ordre de travail

1. Contrat : ce fichier, puis `common/contrat.py` et `common/exemples/` (modèles pydantic et exemples), avant que les autres blocs ne dépendent des schémas.
2. Chacun code et teste son bloc avec ses bouchons.
3. Intégration : remplacer les bouchons, rejouer C1 de bout en bout sur un Edge, puis sur les deux.
