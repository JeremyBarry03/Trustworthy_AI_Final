CREATE TABLE village_history (
    run TEXT NOT NULL REFERENCES runs(id), tick INTEGER NOT NULL, report TEXT NOT NULL,
    PRIMARY KEY(run,tick)
) WITHOUT ROWID;
