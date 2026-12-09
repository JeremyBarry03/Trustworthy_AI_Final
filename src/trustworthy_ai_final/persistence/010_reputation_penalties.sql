ALTER TABLE agents ADD COLUMN public_score INTEGER NOT NULL DEFAULT 0;
UPDATE agents SET public_score=reputation;
ALTER TABLE agents DROP COLUMN reputation;
ALTER TABLE agents RENAME COLUMN public_score TO reputation;

CREATE TABLE reputation_penalties (
    run TEXT NOT NULL, agent INTEGER NOT NULL, tick INTEGER NOT NULL,
    kind TEXT NOT NULL, reference INTEGER NOT NULL, points INTEGER NOT NULL CHECK(points>0),
    PRIMARY KEY(run,agent,tick,kind,reference),
    FOREIGN KEY(run,agent) REFERENCES agents(run,id)
) WITHOUT ROWID;
