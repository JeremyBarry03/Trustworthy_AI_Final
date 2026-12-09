"""Re-execute recorded intentions under the pinned mechanics and compare the full state."""

import asyncio
import hashlib
import json
from collections import defaultdict
from itertools import groupby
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
        "shelter_residents",
        "families",
        "family_requests",
        "reputation_credits",
        "reputation_penalties",
        "knowledge",
        "memories",
        "events",
        "relationships",
        "messages",
        "meetings",
        "jobs",
        "meeting_attendance",
        "meeting_messages",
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


async def reconstruct(source: Run, target: Run, tick: int) -> None:
    """Rebuild an offline checkpoint using only the saved decisions and usage ledger."""
    if target.tick or not 0 <= tick <= source.tick:
        raise ValueError("Replay needs a fresh target and a committed source tick")
    for row in source.sql(
        "SELECT detail FROM events WHERE run=:run AND tick=0 AND kind='experiment_condition' ORDER BY id"
    ):
        target.event(0, "experiment_condition", **json.loads(row["detail"]))
    ambitions = defaultdict(list)
    for row in source.sql(
        """SELECT a.id,a.ambition,a.secondary_ambition,coalesce(f.born,0) AS born
        FROM agents a LEFT JOIN families f ON a.run=f.run AND a.id=f.child
        WHERE a.run=:run AND coalesce(f.born,0)<=:tick ORDER BY a.id""",
        tick=tick,
    ):
        ambitions[row["born"]].append(dict(row))
    restore_ambitions = """UPDATE agents SET ambition=:ambition,secondary_ambition=:secondary_ambition
        WHERE run=:run AND id=:id"""
    target.many(restore_ambitions, iter(ambitions.get(0, ())))
    usage = groupby(
        source.sql(
            "SELECT * FROM usage WHERE run=:run AND tick<=:tick ORDER BY tick,agent,attempt", tick=tick
        ),
        key=lambda row: row["tick"],
    )
    pending = next(usage, None)
    engine = Simulation(target, Recorded(source))
    for current in range(1, tick + 1):
        # Residents born during replay must exist before their inference rows can be inserted.
        if pending and pending[0] == current:
            with target.transaction():
                target.many(
                    """INSERT INTO usage
                    VALUES(:run,:tick,:agent,:attempt,:status,:input_tokens,:output_tokens,:estimated_usd)""",
                    (dict(row) for row in pending[1]),
                )
            pending = next(usage, None)
        await engine.step()
        if current in ambitions:
            target.many(restore_ambitions, iter(ambitions[current]))
        await asyncio.sleep(0)


async def verify_replay(source: Run) -> str:
    with TemporaryDirectory() as temporary, database(Path(temporary) / "replay.sqlite3") as db:
        target = Run.create(db, source.config)
        source.db.execute("BEGIN")
        try:
            tick = source.tick
            await reconstruct(source, target, tick)
            expected = state_digest(source)
            if state_digest(target) != expected:
                raise ValueError(f"Replay diverged from recorded run {source.id} at or before tick {tick}")
            reconstructed = dict(target.sql("SELECT tick,report FROM village_history WHERE run=:run"))
            for day, report in source.sql("SELECT tick,report FROM village_history WHERE run=:run"):
                if reconstructed.get(day) != report:
                    raise ValueError(f"Village history diverged at tick {day}")
            return expected
        finally:
            source.db.rollback()
