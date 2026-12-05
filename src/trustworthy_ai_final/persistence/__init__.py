"""Run-scoped SQLite access and atomic checkpoints."""

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ..config import Config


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
        if version == 0:
            script = Path(__file__).with_name("001_initial.sql").read_text(encoding="utf-8")
            # executescript commits an open transaction; execute complete statements under our lock.
            statement = ""
            for line in script.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            db.execute("PRAGMA user_version=1")
        elif version != 1:
            raise ValueError(f"Unsupported SQLite schema version {version}")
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
        row = db.execute("SELECT config FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown simulation run {run_id!r}")
        return cls(db, run_id, Config.model_validate_json(row["config"]))

    @classmethod
    def create(cls, db: sqlite3.Connection, config: Config) -> "Run":
        from ..world import populate

        run = cls(db, uuid4().hex, config)
        with run.transaction():
            run.sql("INSERT INTO runs(id,config) VALUES(:run,:config)", config=config.model_dump_json())
            populate(run)
        return run

    def sql(self, statement: str, **values: object) -> sqlite3.Cursor:
        return self.db.execute(statement, {**values, "run": self.id})

    def many(self, statement: str, records: Iterator[Mapping[str, object]]) -> None:
        self.db.executemany(statement, ({**row, "run": self.id} for row in records))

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
