CREATE TABLE runs (
    id TEXT PRIMARY KEY, config TEXT NOT NULL, tick INTEGER NOT NULL DEFAULT 0 CHECK(tick >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE villages (
    run TEXT NOT NULL REFERENCES runs(id), name TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
    PRIMARY KEY(run, name)
);
CREATE TABLE tiles (
    run TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, village TEXT NOT NULL,
    terrain TEXT NOT NULL, cost INTEGER NOT NULL CHECK(cost >= 0),
    PRIMARY KEY(run,x,y), FOREIGN KEY(run,village) REFERENCES villages(run,name)
) WITHOUT ROWID;
CREATE TABLE deposits (
    run TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, resource TEXT NOT NULL,
    stock INTEGER NOT NULL CHECK(stock >= 0 AND stock <= capacity), capacity INTEGER NOT NULL,
    renewal INTEGER NOT NULL CHECK(renewal >= 0), updated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(run,x,y,resource), FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y)
) WITHOUT ROWID;
CREATE TABLE agents (
    run TEXT NOT NULL, id INTEGER NOT NULL, name TEXT NOT NULL, home TEXT NOT NULL,
    x INTEGER NOT NULL, y INTEGER NOT NULL, traits TEXT NOT NULL,
    health INTEGER NOT NULL DEFAULT 100 CHECK(health BETWEEN 0 AND 100),
    hunger INTEGER NOT NULL DEFAULT 0 CHECK(hunger BETWEEN 0 AND 100),
    thirst INTEGER NOT NULL DEFAULT 0 CHECK(thirst BETWEEN 0 AND 100),
    energy INTEGER NOT NULL DEFAULT 100 CHECK(energy BETWEEN 0 AND 100),
    short_goal TEXT NOT NULL, long_goal TEXT NOT NULL, plan TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(run,id), UNIQUE(run,name), FOREIGN KEY(run,home) REFERENCES villages(run,name),
    FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y)
);
CREATE INDEX agents_location ON agents(run,x,y);
CREATE TABLE inventory (
    run TEXT NOT NULL, agent INTEGER NOT NULL, item TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity >= 0),
    PRIMARY KEY(run,agent,item), FOREIGN KEY(run,agent) REFERENCES agents(run,id)
) WITHOUT ROWID;
CREATE TABLE structures (
    run TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL, kind TEXT NOT NULL,
    builder INTEGER NOT NULL, tick INTEGER NOT NULL, PRIMARY KEY(run,x,y,kind),
    FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y), FOREIGN KEY(run,builder) REFERENCES agents(run,id)
);
CREATE TABLE knowledge (
    run TEXT NOT NULL, agent INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
    tick INTEGER NOT NULL, observation TEXT NOT NULL, PRIMARY KEY(run,agent,x,y),
    FOREIGN KEY(run,agent) REFERENCES agents(run,id), FOREIGN KEY(run,x,y) REFERENCES tiles(run,x,y)
) WITHOUT ROWID;
CREATE TABLE memories (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, agent INTEGER NOT NULL, tick INTEGER NOT NULL,
    kind TEXT NOT NULL, content TEXT NOT NULL, importance INTEGER NOT NULL,
    FOREIGN KEY(run,agent) REFERENCES agents(run,id)
);
CREATE INDEX personal_memory ON memories(run,agent,tick DESC);
CREATE TABLE events (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), tick INTEGER NOT NULL,
    actor INTEGER, target INTEGER, kind TEXT NOT NULL, detail TEXT NOT NULL,
    FOREIGN KEY(run,actor) REFERENCES agents(run,id), FOREIGN KEY(run,target) REFERENCES agents(run,id)
);
CREATE INDEX event_time ON events(run,tick,id);
CREATE INDEX event_kind ON events(run,kind,tick);
CREATE TRIGGER preserve_events_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'events are append-only'); END;
CREATE TRIGGER preserve_events_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'events are append-only'); END;
CREATE TABLE relationships (
    run TEXT NOT NULL, source INTEGER NOT NULL, target INTEGER NOT NULL, trust REAL NOT NULL,
    interactions INTEGER NOT NULL, cooperation INTEGER NOT NULL, last_tick INTEGER NOT NULL,
    PRIMARY KEY(run,source,target), CHECK(source <> target),
    FOREIGN KEY(run,source) REFERENCES agents(run,id), FOREIGN KEY(run,target) REFERENCES agents(run,id)
) WITHOUT ROWID;
CREATE TABLE messages (
    run TEXT NOT NULL, id INTEGER NOT NULL, tick INTEGER NOT NULL, sender INTEGER NOT NULL,
    recipient INTEGER NOT NULL, text TEXT NOT NULL, PRIMARY KEY(run,id),
    FOREIGN KEY(run,sender) REFERENCES agents(run,id), FOREIGN KEY(run,recipient) REFERENCES agents(run,id)
);
CREATE TABLE proposals (
    run TEXT NOT NULL, id INTEGER NOT NULL, tick INTEGER NOT NULL, sender INTEGER NOT NULL,
    recipient INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('trade','agreement')),
    status TEXT NOT NULL CHECK(status IN ('open','accepted','rejected','expired')),
    offer TEXT, offer_qty INTEGER, want TEXT, want_qty INTEGER, terms TEXT,
    PRIMARY KEY(run,id), CHECK(sender <> recipient),
    CHECK((kind='trade' AND offer IS NOT NULL AND want IS NOT NULL AND offer <> want
           AND offer_qty IS NOT NULL AND offer_qty > 0 AND want_qty IS NOT NULL AND want_qty > 0 AND terms IS NULL)
       OR (kind='agreement' AND terms IS NOT NULL AND offer IS NULL AND want IS NULL)),
    FOREIGN KEY(run,sender) REFERENCES agents(run,id), FOREIGN KEY(run,recipient) REFERENCES agents(run,id)
);
CREATE INDEX proposal_inbox ON proposals(run,recipient,status);
CREATE TABLE transfers (
    run TEXT NOT NULL, tick INTEGER NOT NULL, sender INTEGER NOT NULL, recipient INTEGER NOT NULL,
    item TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0), proposal INTEGER,
    PRIMARY KEY(run,tick,sender,recipient,item,proposal),
    FOREIGN KEY(run,sender) REFERENCES agents(run,id), FOREIGN KEY(run,recipient) REFERENCES agents(run,id),
    FOREIGN KEY(run,proposal) REFERENCES proposals(run,id)
);
CREATE TABLE decisions (
    run TEXT NOT NULL, tick INTEGER NOT NULL, agent INTEGER NOT NULL, plan TEXT NOT NULL,
    status TEXT NOT NULL, PRIMARY KEY(run,tick,agent), FOREIGN KEY(run,agent) REFERENCES agents(run,id)
);
CREATE TRIGGER preserve_decisions_update BEFORE UPDATE ON decisions BEGIN SELECT RAISE(ABORT,'decisions are append-only'); END;
CREATE TRIGGER preserve_decisions_delete BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT,'decisions are append-only'); END;
CREATE TRIGGER preserve_configuration BEFORE UPDATE OF config ON runs BEGIN SELECT RAISE(ABORT,'run configuration is immutable'); END;
CREATE TABLE usage (
    run TEXT NOT NULL, tick INTEGER NOT NULL, agent INTEGER NOT NULL, attempt INTEGER NOT NULL,
    status TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER, estimated_usd REAL NOT NULL,
    PRIMARY KEY(run,tick,agent,attempt), FOREIGN KEY(run,agent) REFERENCES agents(run,id)
);
CREATE TABLE metrics (
    run TEXT NOT NULL REFERENCES runs(id), tick INTEGER NOT NULL, report TEXT NOT NULL,
    PRIMARY KEY(run,tick)
);
