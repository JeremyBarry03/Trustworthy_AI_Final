import asyncio
import json
from pathlib import Path

import pygame as pg
import pytest

from trustworthy_ai_final.actions import Harm, Plan, Simple
from trustworthy_ai_final.baseline import Decision
from trustworthy_ai_final.cli import parser
from trustworthy_ai_final.config import Config
from trustworthy_ai_final.mechanics import execute
from trustworthy_ai_final.observation import Observation, observe
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.recap import export_recap
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation
from trustworthy_ai_final.ui.app import Desktop
from trustworthy_ai_final.ui.snapshot import Atlas, capture
from trustworthy_ai_final.ui.worker import Reply


def test_harm_lowers_health_and_only_informs_victim_and_witnesses(run: Run) -> None:
    with run.transaction():
        run.sql("UPDATE agents SET x=0,y=0 WHERE run=:run AND id=4")
        run.sql("UPDATE agents SET energy=0 WHERE run=:run AND id=1")
        assert not execute(run, 1, 1, Harm(target=2))
        assert run.sql("SELECT health FROM agents WHERE run=:run AND id=2").fetchone()[0] == 100
        assert not run.sql("SELECT 1 FROM relationships WHERE run=:run").fetchone()
        assert not run.sql(
            "SELECT 1 FROM memories WHERE run=:run AND kind IN ('injury','witnessed_harm')"
        ).fetchone()
        run.sql("UPDATE agents SET energy=100 WHERE run=:run AND id=1")
        assert execute(run, 2, 1, Harm(target=2))
        detail = json.loads(run.sql("SELECT detail FROM events WHERE run=:run AND kind='harm'").fetchone()[0])
        assert detail == {"damage": 10, "health_after": 90, "origin": [4, 4], "witnesses": [3]}
        assert run.sql("SELECT health FROM agents WHERE run=:run AND id=2").fetchone()[0] == 90
        assert dict(
            run.sql("SELECT source,trust FROM relationships WHERE run=:run AND target=1")
        ) == pytest.approx({2: -0.30, 3: -0.10})
        assert any(e.kind == "injury" for e in observe(run, 2, 3).memories)
        assert any(e.kind == "witnessed_harm" for e in observe(run, 3, 3).memories)
        assert not observe(run, 4, 3).memories
        assert not execute(run, 3, 1, Harm(target=1))
        assert not execute(run, 3, 1, Harm(target=4))
        run.sql("UPDATE agents SET health=4 WHERE run=:run AND id=2")
        assert execute(run, 4, 1, Harm(target=2))
        assert not execute(run, 5, 1, Harm(target=2))
        assert run.sql("SELECT health FROM agents WHERE run=:run AND id=2").fetchone()[0] == 1
        assert run.sql("SELECT count(*) FROM events WHERE run=:run AND kind='harm'").fetchone()[0] == 2


def test_unwitnessed_incident_replays_and_has_a_persistent_desktop_alert(tmp_path: Path) -> None:
    class Policy:
        async def decide(self, view: Observation) -> Decision:
            action = Harm(target=2) if view.agent == 1 else Simple(kind="rest")
            return Decision(Plan(actions=[action]))

    with database(tmp_path / "incidents.sqlite3") as db:
        run = Run.create(db, Config(width=12, height=8, population_per_village=2))
        asyncio.run(Simulation(run, Policy()).advance(1))
        assert asyncio.run(verify_replay(run))
        assert run.sql("SELECT reputation FROM agents WHERE run=:run AND id=1").fetchone()[0] == -3
        assert tuple(
            run.sql("SELECT agent,kind,points FROM reputation_penalties WHERE run=:run").fetchone()
        ) == (1, "injury", 3)
        recap = tmp_path / "recap.txt"
        export_recap(run, recap)
        text = recap.read_text(encoding="utf-8")
        assert "Ada injured Alice" in text and "Ada lost 3 reputation points" in text
        with run.transaction():
            for _ in range(601):
                run.event(1, "wait", 3)
        snapshot = capture(run, Atlas.read(run))
    pg.font.init()
    app = Desktop(parser().parse_args(["--gui"]))
    try:
        app.receive(Reply("state", snapshot=snapshot))
        assert app.view
        assert not any(e["kind"] == "harm" for e in app.view.values["feed"])
        assert app.view.values["incident_count"] == 1
        assert app.view.values["incidents"][0]["detail"]["witnesses"] == []
        assert app.view.residents[2]["health"] == 90
        app.act("tab/Agents")
        surface = pg.Surface((1200, 800))
        app.draw(surface, (0, 0))
        assert app.canvas and any(key == "show_incidents" for _, key in app.canvas.hits)
        app.act("show_incidents")
        app.draw(surface, (0, 0))
        assert app.view.tab == "World" and app.world.board == "incidents"
        assert any(key == "site/3/3" and app.world.feed_rect.contains(box) for box, key in app.canvas.hits)
    finally:
        app.worker.close()
        app.graph.close()
