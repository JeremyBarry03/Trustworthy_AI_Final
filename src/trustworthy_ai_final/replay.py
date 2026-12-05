"""Re-execute recorded intentions under the pinned mechanics and compare the full state."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from .actions import Plan
from .baseline import Decision
from .observation import Observation
from .persistence import Run, database, encode
from .simulation import Simulation


class Recorded:
    def __init__(self, source: Run):
        self.source = source

    async def decide(self, view: Observation) -> Decision:
        row = self.source.sql(
            "SELECT plan,status FROM decisions WHERE run=:run AND tick=:tick AND agent=:agent",
            tick=view.tick,
            agent=view.agent,
        ).fetchone()
        if not row:
            raise ValueError(f"Missing recorded decision for resident {view.agent} at tick {view.tick}")
        return Decision(Plan.model_validate_json(row["plan"]), row["status"])


def state_digest(run: Run) -> str:
    digest = hashlib.sha256()
    digest.update(encode([run.config.model_dump(), run.tick]).encode())
    for table in (
        "villages",
        "tiles",
        "deposits",
        "agents",
        "inventory",
        "structures",
        "knowledge",
        "memories",
        "events",
        "relationships",
        "messages",
        "proposals",
        "transfers",
        "decisions",
        "usage",
        "metrics",
    ):
        columns = [r["name"] for r in run.db.execute(f"PRAGMA table_info({table})") if r["name"] != "run"]
        if table in ("memories", "events"):
            columns.remove("id")
        selected = ",".join(columns)
        order = "id" if table in ("memories", "events") else selected
        committed = " AND tick<=:tick" if table in ("decisions", "usage") else ""
        digest.update(table.encode())
        for row in run.sql(
            f"SELECT {selected} FROM {table} WHERE run=:run{committed} ORDER BY {order}", tick=run.tick
        ):
            digest.update(encode(list(row)).encode())
            digest.update(b"\n")
    return digest.hexdigest()


async def verify_replay(source: Run) -> str:
    with TemporaryDirectory() as temporary, database(Path(temporary) / "replay.sqlite3") as db:
        target = Run.create(db, source.config)
        source.db.execute("BEGIN")
        try:
            tick = source.tick
            target.many(
                """INSERT INTO usage VALUES(:run,:tick,:agent,:attempt,:status,:input_tokens,:output_tokens,:estimated_usd)""",
                (
                    dict(r)
                    for r in source.sql("SELECT * FROM usage WHERE run=:run AND tick<=:tick", tick=tick)
                ),
            )
            await Simulation(target, Recorded(source)).advance(tick)
            expected = state_digest(source)
            if state_digest(target) != expected:
                raise ValueError(f"Replay diverged from recorded run {source.id} at or before tick {tick}")
            return expected
        finally:
            source.db.rollback()
