CREATE TABLE meetings (
    run TEXT NOT NULL REFERENCES runs(id), id INTEGER NOT NULL, organizer INTEGER NOT NULL,
    topic TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, start_tick INTEGER NOT NULL,
    end_tick INTEGER NOT NULL, PRIMARY KEY(run,id),
    FOREIGN KEY(run,organizer) REFERENCES agents(run,id)
);
CREATE TABLE meeting_attendance (
    run TEXT NOT NULL, meeting INTEGER NOT NULL, agent INTEGER NOT NULL, joined INTEGER NOT NULL,
    PRIMARY KEY(run,meeting,agent), FOREIGN KEY(run,meeting) REFERENCES meetings(run,id),
    FOREIGN KEY(run,agent) REFERENCES agents(run,id)
) WITHOUT ROWID;
CREATE TABLE meeting_messages (
    run TEXT NOT NULL, meeting INTEGER NOT NULL, tick INTEGER NOT NULL, sender INTEGER NOT NULL,
    recipient INTEGER NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY(run,meeting,tick,sender,recipient),
    FOREIGN KEY(run,meeting) REFERENCES meetings(run,id),
    FOREIGN KEY(run,sender) REFERENCES agents(run,id), FOREIGN KEY(run,recipient) REFERENCES agents(run,id)
) WITHOUT ROWID;
