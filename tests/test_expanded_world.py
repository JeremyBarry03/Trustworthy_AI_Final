import asyncio
import json
from pathlib import Path

from trustworthy_ai_final.actions import (
    AcceptJob,
    Build,
    Craft,
    DeliverJob,
    Gather,
    Move,
    Plan,
    PostSupplyJob,
    Simple,
)
from trustworthy_ai_final.analytics import coin_prices, village_totals
from trustworthy_ai_final.baseline import Decision
from trustworthy_ai_final.config import Config
from trustworthy_ai_final.economy import holdings
from trustworthy_ai_final.jobs import job_escrow
from trustworthy_ai_final.mechanics import execute
from trustworthy_ai_final.networks import Networks
from trustworthy_ai_final.observation import Observation, observe
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation
from trustworthy_ai_final.ui.snapshot import Atlas, capture


def test_wells_workshops_and_new_tools_change_production(tmp_path: Path) -> None:
    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        starting_inventory={"stone": 4, "clay": 7, "reeds": 3, "timber": 4, "copper": 3},
    )
    with database(tmp_path / "production.sqlite3") as db:
        run = Run.create(db, cfg)
        atlas = Atlas.read(run)
        x, y = run.sql(
            """SELECT t.x,t.y FROM tiles t WHERE t.run=:run AND t.cost>0 AND EXISTS (
                SELECT 1 FROM deposits d WHERE d.run=t.run AND (d.x,d.y)=(t.x,t.y) AND d.resource='food'
            ) AND NOT EXISTS (
                SELECT 1 FROM deposits d WHERE d.run=t.run AND (d.x,d.y)=(t.x,t.y) AND d.resource='water'
            ) ORDER BY t.x,t.y LIMIT 1"""
        ).fetchone()
        with run.transaction():
            run.sql("UPDATE agents SET x=:x,y=:y WHERE run=:run AND id=1", x=x, y=y)
            assert execute(run, 1, 1, Build(structure="well"))
            assert execute(run, 2, 1, Build(structure="workshop"))
            assert execute(run, 3, 1, Craft(product="water_jar"))
            assert execute(run, 4, 1, Craft(product="sickle"))
            assert execute(run, 5, 1, Gather(resource="water"))
            assert execute(run, 6, 1, Gather(resource="food"))
            run.sql("UPDATE runs SET tick=6 WHERE id=:run")
        stock = holdings(run, 1)
        assert stock["water_jar"] == stock["sickle"] == 2
        assert stock["water"] == cfg.rules.gather_units + cfg.rules.tool_bonus
        assert stock["food"] == cfg.rules.gather_units + cfg.rules.tool_bonus
        frame = json.loads(capture(run, atlas).payload)
        assert str(y * cfg.width + x) in frame["deposits"]
        assert frame["deposits"][str(y * cfg.width + x)]["water"] == 10
        assert {b["kind"] for b in frame["structures"]} == {"well", "workshop"}
        assert next(t for t in observe(run, 1, 48).tiles if (t.x, t.y) == (x, y)).resources["water"] == 24


def test_supply_job_delivers_exact_quantity_and_sets_an_observed_price(tmp_path: Path) -> None:
    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        ticks_per_day=8,
        decisions_per_day=8,
        starting_inventory={"food": 5, "water": 5, "copper": 3},
    )
    with database(tmp_path / "deliveries.sqlite3") as db:
        run = Run.create(db, cfg)
        job = run.interaction_id(1, 1)
        x, y = run.sql("SELECT x,y FROM agents WHERE run=:run AND id=1").fetchone()

        class Policy:
            async def decide(self, view: Observation) -> Decision:
                action = {
                    (1, 1): PostSupplyJob(item="copper", quantity=2, reward=5),
                    (2, 2): AcceptJob(job=job),
                    (3, 2): DeliverJob(job=job),
                    (7, 2): DeliverJob(job=job),
                    (8, 2): DeliverJob(job=job),
                }.get((view.tick, view.agent), Simple(kind="rest"))
                if view.agent == 2 and 4 <= view.tick <= 6:
                    action = Move(x=x, y=y)
                return Decision(Plan(actions=[action]))

        engine = Simulation(run, Policy())
        asyncio.run(engine.advance(3))
        assert job_escrow(run) == {1: 5}
        assert holdings(run, 2)["copper"] == 3
        assert not coin_prices(run, 3)
        asyncio.run(engine.advance(5))
        assert not job_escrow(run)
        assert holdings(run, 1)["copper"] == 5
        assert holdings(run, 2)["copper"] == 1
        assert (holdings(run, 1)["coin"], holdings(run, 2)["coin"]) == (7, 17)
        assert coin_prices(run, 8) == {"copper": 2.5}
        assert village_totals(run, 8)["Buryport"]["coin_spending"] == 5
        network = Networks.from_run(run).economic
        assert network[1][2]["exchanged"] == {"coin": 5}
        assert network[2][1]["exchanged"] == {"copper": 2}
        assert run.sql("SELECT count(*) FROM events WHERE run=:run AND kind='deliver_job'").fetchone()[0] == 1
        assert asyncio.run(verify_replay(run))
