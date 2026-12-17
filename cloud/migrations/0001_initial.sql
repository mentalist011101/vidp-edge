-- 0001 : vidéos, segments et sous-titres reçus des Edge (S1-4 ; INTERFACES.md, sections 7 et 9).
--
-- Idempotence (D3, D4) : chaque table a une clé unique qui correspond à la clé d'envoi
-- (EventId) ; un envoi rejoué trouve sa ligne et reçoit « déjà reçu ». Les clés sont gardées
-- sans limite de temps. `produit` = horloge de l'Edge, `recu` = horloge du Cloud (D8).
-- Valeurs fermées : contraintes CHECK plutôt que types ENUM, plus simples à faire évoluer.

CREATE TABLE videos (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    node                text        NOT NULL,
    video               text        NOT NULL,
    titre               text        NOT NULL,
    mode                text        NOT NULL CHECK (mode IN ('direct', 'import')),
    debut               timestamptz NOT NULL,
    segment_s           integer     NOT NULL CHECK (segment_s > 0),
    bloc_audio_s        integer     NOT NULL CHECK (bloc_audio_s > 0),
    variantes           text[]      NOT NULL,
    audio               boolean     NOT NULL,
    -- SHA-256 du schéma V reçu, sous forme canonique : même empreinte → 200, sinon 409.
    empreinte           text        NOT NULL,
    recu                timestamptz NOT NULL,
    -- Appel « fin » de l'Edge : NULL tant que la vidéo continue.
    fin_dernier_segment integer     CHECK (fin_dernier_segment >= 0),
    fin_produit         timestamptz,
    fin_recu            timestamptz,
    UNIQUE (node, video)                                -- clé edge-a/<video>/-/-
);

CREATE TABLE segments (
    video_id  bigint           NOT NULL REFERENCES videos (id),
    variante  text             NOT NULL CHECK (variante IN ('360p', '480p')),
    numero    integer          NOT NULL CHECK (numero >= 0),
    reprise   integer          NOT NULL CHECK (reprise >= 0),
    debut_s   double precision NOT NULL CHECK (debut_s >= 0),
    duree_s   double precision NOT NULL CHECK (duree_s > 0),
    octets    bigint           NOT NULL CHECK (octets > 0),
    sha256    text             NOT NULL,
    produit   timestamptz      NOT NULL,
    recu      timestamptz      NOT NULL,
    PRIMARY KEY (video_id, variante, numero)            -- clé edge-a/<video>/<n>/<variante>
);

CREATE TABLE sous_titres (
    video_id     bigint           NOT NULL REFERENCES videos (id),
    bloc         integer          NOT NULL CHECK (bloc >= 0),
    version      text             NOT NULL CHECK (version IN ('brouillon', 'finale')),
    reprise      integer          NOT NULL CHECK (reprise >= 0),
    debut_s      double precision NOT NULL CHECK (debut_s >= 0),
    duree_s      double precision NOT NULL CHECK (duree_s >= 0),
    modele       text             NOT NULL,
    voix         boolean          NOT NULL,
    langue       text             CHECK (langue IN ('fr', 'en')),
    proba_langue real,
    incertain    boolean          NOT NULL,
    calcul_s     real             NOT NULL,
    -- Liste « segments » du schéma S telle quelle : toujours lue par bloc entier.
    repliques    jsonb            NOT NULL,
    empreinte    text             NOT NULL,
    produit      timestamptz      NOT NULL,
    recu         timestamptz      NOT NULL,
    PRIMARY KEY (video_id, bloc, version)               -- clé edge-a/<video>/<bloc>/st
);
