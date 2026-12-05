import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from trustworthy_ai_final.actions import Communicate, Give, Plan, Simple
from trustworthy_ai_final.analytics import export_results
from trustworthy_ai_final.baseline import Baseline, Decision
from trustworthy_ai_final.config import Config
from trustworthy_ai_final.mechanics import execute
from trustworthy_ai_final.networks import Networks, network_metrics
from trustworthy_ai_final.observation import Observation, learn, observe
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.replay import state_digest, verify_replay
from trustworthy_ai_final.simulation import Simulation


def test_world_has_complementary_resource_totals_and_matched_cohorts(tmp_path: Path) -> None:
    with database(tmp_path / "world.sqlite3") as db:
        run = Run.create(db, Config())
        assert run.sql("SELECT count(*) FROM tiles WHERE run=:run").fetchone()[0] == 4096
        traits = [
            sorted(r[0] for r in run.sql("SELECT traits FROM agents WHERE run=:run AND home=:v", v=v))
            for v in ("Buryport", "Greylock")
        ]
        assert traits[0] == traits[1] and len(traits[0]) == 15
        totals = {
            (v, r): c
            for v, r, c in run.sql("""SELECT village,resource,sum(capacity) FROM deposits
                  JOIN tiles USING(run,x,y) WHERE run=:run GROUP BY village,resource""")
        }
        for resource in ("food", "water"):
            assert totals["Buryport", resource] > totals["Greylock", resource]
        for resource in ("timber", "stone", "iron"):
            assert totals["Greylock", resource] > totals["Buryport", resource]


def test_memories_information_and_geography_are_private(run: Run) -> None:
    with run.transaction():
        assert execute(run, 37, 1, Communicate(kind="communicate", target=2, text="Water beside the pass"))
        run.remember(37, 3, "reflection", "A private journal entry", 8)
        view = observe(run, 2, 38)
        learn(run, view)
    assert any("Water beside the pass" in m.content for m in view.memories)
    assert all("private journal" not in m.content for m in view.memories)
    assert all(abs(t.x - view.x) + abs(t.y - view.y) <= run.config.rules.vision for t in view.tiles)
    assert view.known == []
    assert run.sql("SELECT DISTINCT agent FROM knowledge WHERE run=:run").fetchone()[0] == 2
    assert not any("Water beside the pass" in m.content for m in observe(run, 4, 38).memories)
    assert [m.tick for m in observe(run, 3, 38).memories] == [37]


def test_networks_reconstruct_from_valid_interactions_only(run: Run) -> None:
    with run.transaction():
        assert execute(run, 1, 1, Give(target=2, item="food", quantity=1))
        assert execute(run, 2, 2, Communicate(kind="communicate", target=3, text="I saw a pine forest."))
        assert not execute(run, 3, 3, Give(target=4, item="iron", quantity=9))
    graphs = Networks.from_run(Run.load(run.db, run.id))
    assert graphs.social[2][1]["trust"] > graphs.social[1][2]["trust"]
    assert list(graphs.economic.edges) == [(1, 2)]
    assert graphs.economic[1][2]["gifted"] == {"food": 1}
    assert list(graphs.information.edges) == [(2, 3)]
    assert len(graphs.information[2][3]["message_ids"]) == 1
    metrics = network_metrics(graphs.information)
    assert metrics["cross_edges"] == 1
    assert set(metrics["pagerank"]) == {1, 2, 3, 4}


def test_closed_crossing_blocks_movement_and_interaction(tmp_path: Path) -> None:
    from trustworthy_ai_final.actions import Move

    with database(tmp_path / "closed.sqlite3") as db:
        run = Run.create(db, Config(width=12, height=8, population_per_village=1, cross_village_access=False))
        with run.transaction():
            run.sql("UPDATE agents SET x=5,y=4 WHERE run=:run AND id=1")
            run.sql("UPDATE agents SET x=6,y=4 WHERE run=:run AND id=2")
            assert not execute(run, 1, 1, Move(x=6, y=4))
            assert not execute(run, 2, 1, Give(target=2, item="water", quantity=1))
            assert not observe(run, 1, 3).neighbors


def test_same_phase_uses_private_snapshot_and_short_plans(run: Run) -> None:
    class Observer:
        async def decide(self, view: Observation) -> Decision:
            assert not any(m.kind == "communicate" for m in view.memories)
            await asyncio.sleep(0)
            first = (
                Communicate(kind="communicate", target=2, text="A message")
                if view.agent == 1
                else Simple(kind="rest")
            )
            return Decision(Plan(actions=[first, Simple(kind="rest")]))

    asyncio.run(Simulation(run, Observer()).advance(2))
    assert run.sql("SELECT count(*) FROM decisions WHERE run=:run").fetchone()[0] == 4
    assert run.sql("SELECT count(*) FROM events WHERE run=:run AND tick=2 AND kind='rest'").fetchone()[0] == 4


def test_resume_replay_reset_and_seeded_baseline_match(tmp_path: Path) -> None:
    path = tmp_path / "research.sqlite3"
    config = Config(width=12, height=8, population_per_village=3, ticks_per_day=8, decisions_per_day=2)
    with database(path) as db:
        first = Run.create(db, config)
        asyncio.run(Simulation(first, Baseline(config)).advance(19))
        expected = state_digest(first)
        second = Run.create(db, config)
        asyncio.run(Simulation(second, Baseline(config)).advance(5))
        run_id = second.id
    with database(path) as db:
        resumed = Run.load(db, run_id)
        asyncio.run(Simulation(resumed, Baseline(resumed.config)).advance(14))
        assert state_digest(resumed) == expected == asyncio.run(verify_replay(resumed))
        fresh = Run.create(db, resumed.config)
        assert fresh.tick == 0 and resumed.tick == 19
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            resumed.sql("DELETE FROM events WHERE run=:run")
        export_results(resumed, tmp_path / "results.json")
        report = json.loads((tmp_path / "results.json").read_text())
        assert len(report["daily_metrics"]) == 2 and report["completed_ticks"] == 19
        assert len(report["decisions"]) == 30 and report["llm_usage"] == []
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
