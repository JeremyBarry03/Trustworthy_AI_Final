ALTER TABLE runs ADD COLUMN budget_limit_removed INTEGER NOT NULL DEFAULT 0 CHECK(budget_limit_removed IN (0, 1));
