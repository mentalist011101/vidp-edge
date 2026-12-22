-- File de travaux du Cloud (D11) : une table PostgreSQL lue avec FOR UPDATE SKIP LOCKED.
-- Un worker prend un travail en le verrouillant ; les autres sautent les lignes verrouillées
-- au lieu d'attendre. Chaque travail pris a une échéance (durée limite) : passé ce délai sans
-- résultat, il est remis en file, ce qui couvre le worker tué ou bloqué.

CREATE TABLE travaux (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Ce qu'il faut faire (retranscription, cloud-only… : contrat F4) : chaque worker
    -- déclare les types qu'il sait traiter.
    type             text        NOT NULL CHECK (type ~ '^[a-z][a-z0-9_-]*$'),
    -- Clé métier, par exemple la clé d'envoi de l'élément à traiter : enfiler deux fois le
    -- même travail (PUT rejoué) n'en crée qu'un.
    cle              text        NOT NULL CHECK (cle <> ''),
    video_id         bigint      REFERENCES videos (id) ON DELETE CASCADE,
    donnees          jsonb       NOT NULL DEFAULT '{}'::jsonb,
    -- Plus grand d'abord ; à priorité égale, le plus ancien.
    priorite         smallint    NOT NULL DEFAULT 0,
    etat             text        NOT NULL DEFAULT 'en_attente'
                                 CHECK (etat IN ('en_attente', 'en_cours', 'fait', 'echec')),
    -- Nombre de prises : sert aussi de jeton, pour ignorer le résultat d'un worker qui a
    -- perdu son travail (échéance dépassée puis travail repris par un autre).
    tentatives       integer     NOT NULL DEFAULT 0 CHECK (tentatives >= 0),
    max_tentatives   integer     NOT NULL DEFAULT 3 CHECK (max_tentatives >= 1),
    -- Pas avant cet instant (attente après un échec).
    disponible       timestamptz NOT NULL DEFAULT now(),
    -- Fin de la durée limite du travail en cours.
    echeance         timestamptz,
    worker           text,
    derniere_erreur  text,
    resultat         jsonb,
    cree             timestamptz NOT NULL DEFAULT now(),
    pris             timestamptz,
    fini             timestamptz,
    UNIQUE (type, cle),
    CHECK ((etat = 'en_cours') = (echeance IS NOT NULL))
);

-- Travaux à prendre, dans l'ordre de la requête de prise.
CREATE INDEX travaux_a_prendre ON travaux (type, priorite DESC, disponible, id)
    WHERE etat = 'en_attente';
-- Travaux en cours dont l'échéance est dépassée.
CREATE INDEX travaux_en_cours ON travaux (echeance) WHERE etat = 'en_cours';
CREATE INDEX travaux_video ON travaux (video_id);
