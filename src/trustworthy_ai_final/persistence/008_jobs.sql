CREATE TABLE jobs (
    run TEXT NOT NULL REFERENCES runs(id), id INTEGER NOT NULL,
    sponsor INTEGER NOT NULL, worker INTEGER, structure TEXT NOT NULL CHECK(structure IN ('shelter','garden')),
    x INTEGER NOT NULL, y INTEGER NOT NULL, reward INTEGER NOT NULL CHECK(reward > 0),
    posted_tick INTEGER NOT NULL, expires_tick INTEGER NOT NULL CHECK(expires_tick > posted_tick),
    status TEXT NOT NULL CHECK(status IN ('open','accepted','completed','expired','cancelled')),
    closed_tick INTEGER, PRIMARY KEY(run,id),
    FOREIGN KEY(run,sponsor) REFERENCES agents(run,id),
    FOREIGN KEY(run,worker) REFERENCES agents(run,id),
    FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y)
) WITHOUT ROWID;

CREATE UNIQUE INDEX jobs_open_site ON jobs(run,x,y,structure) WHERE status IN ('open','accepted');
