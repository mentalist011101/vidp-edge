-- Bascule 360p/480p (S0-3, option A ; S3-3) : segments de la liste 480p publiés avec le
-- segment 360p, parce que leur 480p était en retard. Une liste HLS de type EVENT ne fait que
-- grandir (RFC 8216, 6.2.1) : une entrée publiée ne change plus, même quand le 480p arrive
-- ensuite. Cette table garde ce qui a été publié ; on n'y supprime rien.

CREATE TABLE substitutions (
    video_id  bigint      NOT NULL REFERENCES videos (id),
    numero    integer     NOT NULL CHECK (numero >= 0),
    publie    timestamptz NOT NULL,
    PRIMARY KEY (video_id, numero)
);
