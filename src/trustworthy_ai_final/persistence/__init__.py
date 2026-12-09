"""Run-scoped SQLite access and atomic checkpoints."""

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ..config import RESIDENT_ID_LIMIT, Config


def encode(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)


@contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        migrations = (
            "001_initial.sql",
            "002_village_history.sql",
            "003_meetings.sql",
            "004_resident_state.sql",
            "005_households.sql",
            "006_budget_override.sql",
            "007_civic_economy.sql",
            "008_jobs.sql",
            "009_world_expansion.sql",
            "010_reputation_penalties.sql",
        )
        if version > len(migrations):
            raise ValueError(f"Unsupported SQLite schema version {version}")
        for number, filename in enumerate(migrations[version:], start=version + 1):
            script = Path(__file__).with_name(filename).read_text(encoding="utf-8")
            # executescript commits an open transaction; execute complete statements under our lock.
            statement = ""
            for line in script.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            db.execute(f"PRAGMA user_version={number}")
        db.commit()
        yield db
    finally:
        db.close()


@dataclass(frozen=True)
class Run:
    db: sqlite3.Connection
    id: str
    config: Config

    @classmethod
    def load(cls, db: sqlite3.Connection, run_id: str) -> "Run":
        row = db.execute("SELECT config,budget_limit_removed FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown simulation run {run_id!r}")
        fields = json.loads(row["config"])
        fields.setdefault("named_agents", False)
        fields.setdefault("shared_geography", False)
        fields.setdefault("household_economy", False)
        fields.setdefault("civic_economy", False)
        fields.setdefault("expanded_world", False)
        civic = fields.setdefault("civic", {})
        civic.setdefault("distinct_child_names", False)
        civic.setdefault("distinct_ambitions", False)
        civic.setdefault("expanded_ambitions", False)
        civic.setdefault("birth_reputation", False)
        civic.setdefault("birth_reputation_points", 1)
        civic.setdefault("reputation_penalties", False)
        fields.setdefault("societal_focus", False)
        fields.setdefault("rules", {}).setdefault("interaction_range", 1)
        fields["rules"].setdefault("buryport_river_water_bonus", 0)
        fields.setdefault("social", {}).setdefault("conversation_trust", 0)
        llm = fields.setdefault("llm", {})
        llm.setdefault("adaptive_planning", False)
        llm.setdefault("survival_fallback", False)
        if row["budget_limit_removed"]:
            llm["budget_usd"] = None
        return cls(db, run_id, Config.model_validate(fields))

    @classmethod
    def create(cls, db: sqlite3.Connection, config: Config, *, condition: str = "configured") -> "Run":
        from ..world import populate

        config = config.with_condition(condition)
        run = cls(db, uuid4().hex, config)
        with run.transaction():
            run.sql("INSERT INTO runs(id,config) VALUES(:run,:config)", config=config.model_dump_json())
            populate(run)
            if condition != "configured":
                run.event(
                    0,
                    "experiment_condition",
                    condition=condition,
                    cross_village_access=config.cross_village_access,
                    buryport_food_capacity=config.buryport.food,
                    greylock_food_capacity=config.greylock.food,
                    shock=config.shock.model_dump() if config.shock else None,
                )
        return run

    def sql(self, statement: str, **values: object) -> sqlite3.Cursor:
        return self.db.execute(statement, {**values, "run": self.id})

    def many(self, statement: str, records: Iterator[Mapping[str, object]]) -> None:
        self.db.executemany(statement, ({**row, "run": self.id} for row in records))

    def interaction_id(self, tick: int, agent: int) -> int:
        stride = RESIDENT_ID_LIMIT if self.config.civic_economy else 2 * self.config.population_per_village
        return tick * stride + agent

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    @property
    def tick(self) -> int:
        return self.sql("SELECT tick FROM runs WHERE id=:run").fetchone()[0]

    def event(
        self, tick: int, kind: str, actor: int | None = None, target: int | None = None, **detail: object
    ) -> None:
        self.sql(
            "INSERT INTO events(run,tick,actor,target,kind,detail) VALUES(:run,:tick,:actor,:target,:kind,:detail)",
            tick=tick,
            actor=actor,
            target=target,
            kind=kind,
            detail=encode(detail),
        )

    def remember(self, tick: int, agent: int, kind: str, content: str, importance: int) -> None:
        self.sql(
            "INSERT INTO memories(run,agent,tick,kind,content,importance) VALUES(:run,:agent,:tick,:kind,:content,:importance)",
            tick=tick,
            agent=agent,
            kind=kind,
            content=content,
            importance=importance,
        )
