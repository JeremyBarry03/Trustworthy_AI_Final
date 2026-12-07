ALTER TABLE agents ADD COLUMN food_deficit INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agents ADD COLUMN water_deficit INTEGER NOT NULL DEFAULT 0;
CREATE TABLE shelter_residents (
    run TEXT NOT NULL, agent INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, invitee INTEGER,
    PRIMARY KEY(run,agent), FOREIGN KEY(run,agent) REFERENCES agents(run,id),
    FOREIGN KEY(run,invitee) REFERENCES agents(run,id), FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y)
) WITHOUT ROWID;
CREATE INDEX shelter_residents_location ON shelter_residents(run,x,y);
