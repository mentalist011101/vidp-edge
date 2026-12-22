-- Éléments reçus pour être traités au Cloud (S3-1, contrat F4 du 2026-12-22) : blocs audio
-- Opus et morceaux de l'original. Ils ne sont jamais publiés : fichiers dans le volume de
-- travail (CLOUD_TRAVAIL_DIR), pas dans /media. Table à part de `segments`, qui reste la liste
-- exacte de ce que servent les listes HLS.

-- Qui analyse la vidéo (champ `traitement` de video.json) : « edge » ou « cloud » (Cloud-only).
ALTER TABLE videos
    ADD COLUMN traitement text NOT NULL DEFAULT 'edge' CHECK (traitement IN ('edge', 'cloud'));

CREATE TABLE recus (
    video_id  bigint           NOT NULL REFERENCES videos (id),
    variante  text             NOT NULL CHECK (variante IN ('opus', 'original')),
    numero    integer          NOT NULL CHECK (numero >= 0),  -- bloc (opus) ou morceau (original)
    reprise   integer          NOT NULL CHECK (reprise >= 0),
    debut_s   double precision NOT NULL CHECK (debut_s >= 0),
    duree_s   double precision NOT NULL CHECK (duree_s > 0),
    octets    bigint           NOT NULL CHECK (octets > 0),
    sha256    text             NOT NULL,
    produit   timestamptz      NOT NULL,
    recu      timestamptz      NOT NULL,
    PRIMARY KEY (video_id, variante, numero)            -- clé edge-a/<video>/<n>/<variante>
);
