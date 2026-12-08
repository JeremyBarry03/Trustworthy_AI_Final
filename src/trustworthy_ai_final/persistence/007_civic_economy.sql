ALTER TABLE agents ADD COLUMN adult_tick INTEGER NOT NULL DEFAULT 0 CHECK(adult_tick >= 0);
ALTER TABLE agents ADD COLUMN reputation INTEGER NOT NULL DEFAULT 0 CHECK(reputation >= 0);

CREATE TABLE families (
    run TEXT NOT NULL, child INTEGER NOT NULL, guardian_a INTEGER NOT NULL, guardian_b INTEGER NOT NULL, born INTEGER NOT NULL,
    PRIMARY KEY(run,child), CHECK(guardian_a<guardian_b),
    FOREIGN KEY(run,child) REFERENCES agents(run,id), FOREIGN KEY(run,guardian_a) REFERENCES agents(run,id),
    FOREIGN KEY(run,guardian_b) REFERENCES agents(run,id)
) WITHOUT ROWID;
CREATE INDEX family_guardian_a ON families(run,guardian_a);
CREATE INDEX family_guardian_b ON families(run,guardian_b);

CREATE TABLE family_requests (
    run TEXT NOT NULL, sender INTEGER NOT NULL, recipient INTEGER NOT NULL, tick INTEGER NOT NULL,
    PRIMARY KEY(run,sender), CHECK(sender<>recipient), FOREIGN KEY(run,sender) REFERENCES agents(run,id),
    FOREIGN KEY(run,recipient) REFERENCES agents(run,id)
) WITHOUT ROWID;
CREATE INDEX family_requests_inbox ON family_requests(run,recipient,tick);

CREATE TABLE reputation_credits (
    run TEXT NOT NULL, agent INTEGER NOT NULL, day INTEGER NOT NULL, kind TEXT NOT NULL, tick INTEGER NOT NULL,
    PRIMARY KEY(run,agent,day,kind), FOREIGN KEY(run,agent) REFERENCES agents(run,id)
) WITHOUT ROWID;
