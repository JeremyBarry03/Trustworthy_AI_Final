import asyncio
from pathlib import Path

import pygame as pg
import pytest

from trustworthy_ai_final.actions import (
    AcceptJob,
    Build,
    JoinMeeting,
    Move,
    Plan,
    PostJob,
    ScheduleMeeting,
    Simple,
    SpeakMeeting,
    Structure,
    Trade,
)
from trustworthy_ai_final.actions import Reply as TradeReply
from trustworthy_ai_final.analytics import coin_prices, village_totals
from trustworthy_ai_final.baseline import Decision
from trustworthy_ai_final.config import Config
from trustworthy_ai_final.economy import holdings
from trustworthy_ai_final.jobs import close_stale_jobs, job_escrow
from trustworthy_ai_final.mechanics import execute
from trustworthy_ai_final.networks import Networks
from trustworthy_ai_final.observation import Observation, observe
from trustworthy_ai_final.opportunities import opportunities
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation
from trustworthy_ai_final.ui.snapshot import Atlas, capture
from trustworthy_ai_final.ui.theme import Canvas
from trustworthy_ai_final.ui.view import View
from trustworthy_ai_final.ui.world_view import WorldScreen


def test_nearby_barter_satisfies_a_material_need_without_a_delivery_job(tmp_path: Path) -> None:
    cfg = Config(width=12, height=8, population_per_village=2, mode="llm")
    with database(tmp_path / "local_exchange.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run AND id IN (1,3)")
            run.sql("INSERT INTO inventory VALUES(:run,1,'stone',2)")
            run.sql("UPDATE inventory SET quantity=3 WHERE run=:run AND agent=3 AND item='timber'")
            run.sql("UPDATE inventory SET quantity=0 WHERE run=:run AND agent=3 AND item='food'")
            trade = Trade(target=3, offer="food", offer_qty=1, want="timber", want_qty=1)
            options = opportunities(cfg, observe(run, 1, 1))
            assert trade.model_dump() in options
            assert not any(option["kind"] == "post_supply_job" for option in options)
            assert execute(run, 1, 1, trade)
            accept = TradeReply(kind="accept_trade", proposal=run.interaction_id(1, 1))
            assert accept.model_dump() in opportunities(cfg, observe(run, 3, 2))
            assert execute(run, 2, 3, accept)
        assert holdings(run, 1)["timber"] == 2
        assert holdings(run, 3)["food"] == 1
        assert not run.sql("SELECT 1 FROM jobs WHERE run=:run").fetchone()


def test_construction_pay_and_scheduled_meeting_replay(tmp_path: Path) -> None:
    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        ticks_per_day=8,
        decisions_per_day=8,
        starting_inventory={"food": 8, "water": 8, "timber": 3, "stone": 2},
    )
    with database(tmp_path / "world.sqlite3") as db:
        run = Run.create(db, cfg)
        job = run.interaction_id(1, 1)
        meeting = run.interaction_id(2, 1)
        site = tuple(run.sql("SELECT x,y FROM agents WHERE run=:run AND id=1").fetchone())

        class Policy:
            async def decide(self, view: Observation) -> Decision:
                action = {
                    (1, 1): PostJob(structure="shelter", reward=4),
                    (2, 1): ScheduleMeeting(topic="Local supplies", starts_in=5, duration=4),
                    (2, 2): AcceptJob(job=job),
                    (3, 1): JoinMeeting(meeting=meeting),
                    (6, 2): Build(structure="shelter"),
                    (7, 2): JoinMeeting(meeting=meeting),
                    (8, 1): SpeakMeeting(meeting=meeting, text="Our new shelter is ready."),
                }.get((view.tick, view.agent), Simple(kind="rest"))
                if view.agent == 2 and 3 <= view.tick <= 5:
                    action = Move(x=site[0], y=site[1])
                return Decision(Plan(actions=[action]))

        engine = Simulation(run, Policy())
        asyncio.run(engine.advance(1))
        assert holdings(run, 1)["coin"] == 8
        assert job_escrow(run) == {1: 4}
        village = village_totals(run, 1)["Buryport"]
        assert (village["cash"], village["market_wealth"]) == (20, 24)
        assert observe(run, 2, 2).jobs[0]["id"] == job
        assert {"kind": "accept_job", "job": job} in opportunities(cfg, observe(run, 2, 2))
        assert not observe(run, 3, 2).jobs

        asyncio.run(engine.advance(1))
        notice = observe(run, 2, 3).meetings[0]
        assert (notice.id, notice.start_tick, notice.end_tick, notice.attendees) == (meeting, 7, 11, [])
        assert not any(option["kind"] == "join_meeting" for option in opportunities(cfg, observe(run, 2, 3)))
        assert not observe(run, 3, 3).meetings
        view = View(capture(run, Atlas.read(run)))
        pg.font.init()
        screen = WorldScreen()
        for board in ("jobs", "meetings"):
            screen.action(f"board/{board}", view)
            surface = pg.Surface((1200, 800))
            canvas = Canvas(surface, (0, 0))
            screen.draw(canvas, surface.get_rect(), view)
            site_key = f"site/{site[0]}/{site[1]}"
            assert any(key == site_key and screen.feed_rect.contains(box) for box, key in canvas.hits)
            screen.action(site_key, view)
            assert screen.center == (site[0] + 0.5, site[1] + 0.5)
        assert view.residents[1]["market_wealth"] == 12

        asyncio.run(engine.advance(4))
        assert {"kind": "join_meeting", "meeting": meeting} in opportunities(cfg, observe(run, 2, 7))
        asyncio.run(engine.advance(1))
        assert {"kind": "speak_meeting", "meeting": meeting} in opportunities(cfg, observe(run, 1, 8))
        asyncio.run(engine.advance(1))
        assert not any(option["kind"] == "speak_meeting" for option in opportunities(cfg, observe(run, 1, 9)))
        assert not job_escrow(run)
        assert (holdings(run, 1)["coin"], holdings(run, 2)["coin"]) == (8, 16)
        assert tuple(run.sql("SELECT status,worker,closed_tick FROM jobs WHERE run=:run").fetchone()) == (
            "completed",
            2,
            6,
        )
        assert Networks.from_run(run).economic[1][2]["jobs"] == 1
        assert not coin_prices(run, 8)
        assert tuple(run.sql("SELECT sender,recipient FROM meeting_messages WHERE run=:run").fetchone()) == (
            1,
            2,
        )
        assert run.sql("SELECT 1 FROM events WHERE run=:run AND tick=3 AND kind='rejected'").fetchone()
        assert asyncio.run(verify_replay(run))


@pytest.mark.parametrize("structure", ["shelter", "garden"])
def test_failed_work_keeps_escrow_until_deadline(tmp_path: Path, structure: Structure) -> None:
    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        starting_inventory={"timber": 3, "stone": 2, "iron": 1},
    )
    with database(tmp_path / "expiry.sqlite3") as db:
        run = Run.create(db, cfg)
        job = run.interaction_id(1, 1)
        with run.transaction():
            tile = run.sql(
                "SELECT x,y FROM deposits WHERE run=:run AND resource='food' ORDER BY x,y"
            ).fetchone()
            run.sql("UPDATE agents SET x=:x,y=:y WHERE run=:run", x=tile["x"], y=tile["y"])
            assert execute(run, 1, 1, PostJob(structure=structure, reward=4))
            assert not execute(run, 2, 1, PostJob(structure=structure, reward=3))
            assert not execute(run, 2, 1, AcceptJob(job=job))
            assert execute(run, 2, 2, AcceptJob(job=job))
            assert not execute(run, 2, 3, AcceptJob(job=job))
            run.sql("UPDATE agents SET energy=0 WHERE run=:run AND id=2")
            assert not execute(run, 3, 2, Build(structure=structure))
            assert not run.sql("SELECT 1 FROM structures WHERE run=:run").fetchone()
            assert holdings(run, 2)["stone"] == 2
            assert job_escrow(run) == {1: 4}
            close_stale_jobs(run, 1 + 2 * cfg.ticks_per_day)
            close_stale_jobs(run, 2 + 2 * cfg.ticks_per_day)
        assert not job_escrow(run)
        assert holdings(run, 1)["coin"] == holdings(run, 2)["coin"] == 12
        assert run.sql("SELECT status FROM jobs WHERE run=:run").fetchone()[0] == "expired"
        assert (
            run.sql("SELECT count(*) FROM events WHERE run=:run AND kind='job_refunded'").fetchone()[0] == 1
        )
