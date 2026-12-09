ALTER TABLE agents ADD COLUMN secondary_ambition TEXT;
ALTER TABLE reputation_credits ADD COLUMN points INTEGER NOT NULL DEFAULT 1 CHECK(points>0);

DROP INDEX jobs_open_site;
ALTER TABLE jobs RENAME TO construction_jobs;
CREATE TABLE jobs (
    run TEXT NOT NULL REFERENCES runs(id), id INTEGER NOT NULL,
    sponsor INTEGER NOT NULL, worker INTEGER, structure TEXT,
    item TEXT, quantity INTEGER,
    x INTEGER NOT NULL, y INTEGER NOT NULL, reward INTEGER NOT NULL CHECK(reward>0),
    posted_tick INTEGER NOT NULL, expires_tick INTEGER NOT NULL CHECK(expires_tick>posted_tick),
    status TEXT NOT NULL CHECK(status IN ('open','accepted','completed','expired','cancelled')),
    closed_tick INTEGER, PRIMARY KEY(run,id),
    CHECK(
        (structure IS NOT NULL AND structure IN ('shelter','garden','well','workshop')
            AND item IS NULL AND quantity IS NULL)
        OR (structure IS NULL AND item IS NOT NULL AND item<>'coin' AND quantity IS NOT NULL AND quantity>0)
    ),
    FOREIGN KEY(run,sponsor) REFERENCES agents(run,id),
    FOREIGN KEY(run,worker) REFERENCES agents(run,id),
    FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y)
) WITHOUT ROWID;
INSERT INTO jobs(run,id,sponsor,worker,structure,x,y,reward,posted_tick,expires_tick,status,closed_tick)
SELECT run,id,sponsor,worker,structure,x,y,reward,posted_tick,expires_tick,status,closed_tick
FROM construction_jobs;
DROP TABLE construction_jobs;
CREATE UNIQUE INDEX jobs_open_site ON jobs(run,x,y,structure)
WHERE structure IS NOT NULL AND status IN ('open','accepted');
