import asyncio
import csv
import json
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event

import pygame as pg
import pytest

from trustworthy_ai_final.actions import Communicate, Give, Plan, Simple, Trade
from trustworthy_ai_final.actions import Reply as ProposalReply
from trustworthy_ai_final.analytics import daily_history, export_csv
from trustworthy_ai_final.baseline import Baseline, Decision
from trustworthy_ai_final.cli import parser
from trustworthy_ai_final.cognition import Cognition
from trustworthy_ai_final.config import Config
from trustworthy_ai_final.llm import Completion, MeteredInference
from trustworthy_ai_final.observation import Observation
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.recap import export_recap
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation
from trustworthy_ai_final.ui.analytics_view import series
from trustworthy_ai_final.ui.app import Desktop
from trustworthy_ai_final.ui.graph_model import Filters, project
from trustworthy_ai_final.ui.snapshot import Atlas, capture
from trustworthy_ai_final.ui.view import View
from trustworthy_ai_final.ui.worker import Reply, Worker


class Exchanges:
    async def decide(self, view: Observation) -> Decision:
        if view.agent == 1:
            plan = Plan(
                actions=[
                    Give(target=3, item="food", quantity=2),
                    Communicate(kind="communicate", target=3, text="Food is available."),
                ]
            )
        else:
            plan = Plan(actions=[Simple(kind="wait")])
        return Decision(plan)


def test_exhausted_plan_wait_is_identified(run: Run) -> None:
    class OneAction:
        async def decide(self, view: Observation) -> Decision:
            return Decision(Plan(actions=[Simple(kind="rest")]))

    asyncio.run(Simulation(run, OneAction()).advance(2))
    view = View(capture(run, Atlas.read(run)))
    assert view.residents[1]["action"]["wait_reason"] == "plan exhausted before next decision"


def test_graph_views_use_committed_directed_edges_and_windowed_messages(run: Run) -> None:
    atlas = Atlas.read(run)
    initial = View(capture(run, atlas))
    engine = Simulation(run, Exchanges())
    asyncio.run(engine.advance(2))
    v = View(capture(run, atlas))
    assert initial.values["edges"]["economic"] == []
    assert initial.residents[1]["inventory"]["food"] == 3
    assert v.residents[1]["inventory"]["food"] == 1
    for layer in ("social", "economic", "information"):
        graph = project(v, Filters(layer=layer, cross=True), "Spring", None, {})
        assert (1, 3) in graph.graph.edges
        assert graph.metrics["cross_edges"] == graph.graph.number_of_edges()
        assert len(graph.positions) == 4
        if layer == "economic":
            assert graph.graph[1][3]["gifted"] == {"food": 2}
            assert graph.graph[1][3]["weight"] == 2
        filtered = project(v, Filters(layer=layer, villages=("Buryport",)), "Circular", None, {})
        assert set(filtered.graph) == {1, 2} and not filtered.graph.edges
    assert v.values["messages"][0]["text"] == "Food is available."
    assert (
        project(v, Filters(villages=()), "Village clusters", None, {}).metrics["village_assortativity"]
        is None
    )
    asyncio.run(Simulation(run, Baseline(run.config)).advance(run.config.ticks_per_day))
    later = View(capture(run, atlas))
    recent = project(later, Filters(layer="information", recent=True), "Circular", None, {})
    ids = [n for _, _, a in recent.graph.edges(data=True) for n in a["message_ids"]]
    assert sorted(ids) == sorted(r["id"] for r in later.values["recent"])
    assert v.values["messages"][0]["id"] not in ids


def test_schema_upgrade_retains_old_reports_and_exports_measured_regional_history(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    # Open a real version-one schema through the new migration.
    schema = Path(__file__).parents[1] / "src/trustworthy_ai_final/persistence/001_initial.sql"
    with sqlite3.connect(path) as db:
        db.executescript(schema.read_text(encoding="utf-8") + "\nPRAGMA user_version=1;")
    cfg = Config(width=12, height=8, population_per_village=2, ticks_per_day=2, decisions_per_day=1)
    with database(path) as db:
        run = Run.create(db, cfg, condition="closed")
        assert not run.config.cross_village_access
        assert (
            run.sql("SELECT count(*) FROM events WHERE run=:run AND kind='experiment_condition'").fetchone()[
                0
            ]
            == 1
        )
        asyncio.run(Simulation(run, Baseline(cfg)).advance(4))
        run.sql("DELETE FROM village_history WHERE run=:run AND tick=2")
        history = list(daily_history(run))
        food = series("Food stores", history)[1][0].values
        assert food[0] is None
        assert (
            food[1]
            == run.sql("""SELECT sum(i.quantity) FROM inventory i JOIN agents a
                 ON i.run=a.run AND i.agent=a.id WHERE i.run=:run AND a.health>0
                 AND a.home='Buryport' AND i.item='food'""").fetchone()[0]
        )
        destination = tmp_path / "daily.csv"
        export_csv(run, destination)
        with destination.open(encoding="utf-8") as source:
            rows = list(csv.DictReader(source))
        assert any(row["metric"] == "villages.Buryport.inventory.food" and row["tick"] == "4" for row in rows)
        assert asyncio.run(verify_replay(run))


def test_worker_preserves_live_checkpoint_when_inspecting_history_and_replacing_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "setup.json"
    cfg.write_text('{"width":12,"height":8,"population_per_village":2}', encoding="utf-8")
    args = parser().parse_args(["--gui", "--db", "test.sqlite3", "--config", str(cfg)])
    w = Worker(args)
    w.start()

    def send(command: str, value: str = "") -> Reply:
        w.send(command, value)
        result = w.replies.get(timeout=10)
        assert result.kind not in ("fatal", "error"), result.message
        return result

    try:
        first = send("initial").snapshot
        assert first and first.tick == 0
        assert send("step").snapshot.tick == 1
        historical = send("history", "0").snapshot
        assert historical and historical.tick == 0 and historical.live_tick == 1
        assert send("live").snapshot.tick == 1
        assert send("json").kind == "notice"
        assert send("json").kind == "overwrite_json"
        assert send("json", "replace").kind == "notice"
        exported = json.loads(next((tmp_path / "results").glob("*.json")).read_text(encoding="utf-8"))
        assert exported["completed_ticks"] == 1
        assert send("recap").kind == "notice"
        recap = tmp_path / "results" / f"{first.run_id}-t1-recap.txt"
        assert "Day 1 (in progress)" in recap.read_text(encoding="utf-8")
        assert send("recap").kind == "overwrite_recap"
        assert send("recap", "replace").kind == "notice"
        other = send("new", "baseline/abundance").snapshot
        assert other and first.run_id != other.run_id
        assert send("list").runs[0][0] == other.run_id
        resumed = send("resume", first.run_id).snapshot
        assert resumed and resumed.tick == 1
    finally:
        w.close()


@pytest.mark.parametrize("provider", ["gemini", "anthropic"])
def test_hosted_tick_allows_navigation_pause_and_shutdown_with_durable_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(f"{provider.upper()}_API_KEY", "local-test-value")
    path = tmp_path / "llm.sqlite3"
    cfg = tmp_path / "setup.json"
    cfg.write_text('{"population_per_village":1,"width":12,"height":8}', encoding="utf-8")
    app = Desktop(
        parser().parse_args(["--gui", "--provider", provider, "--db", str(path), "--config", str(cfg)])
    )
    entered = Event()

    class DelayedProvider:
        async def complete(self, prompt: str) -> Completion:
            entered.set()
            await asyncio.sleep(60)
            raise AssertionError("The pending request should have been cancelled")

    @asynccontextmanager
    async def delayed_engine(run: Run):
        yield Simulation(run, Cognition(run.config, MeteredInference(run, DelayedProvider())))

    monkeypatch.setattr("trustworthy_ai_final.ui.worker.open_simulation", delayed_engine)
    pg.font.init()
    app.worker.start()
    try:
        app.submit("initial")
        app.receive(app.worker.replies.get(timeout=10))
        assert app.modal == "confirm" and app.view is None
        app.act("confirm")
        app.receive(app.worker.replies.get(timeout=10))
        assert app.view and app.view.values["provider"] == provider
        app.act("play")
        app.pump()
        assert entered.wait(10)
        app.event(pg.event.Event(pg.KEYDOWN, key=pg.K_2), (0, 0))
        app.draw(pg.Surface((1024, 740)), (30, 30))
        app.act("play")
        assert app.view.tab == "Networks" and not app.playing and app.view.frame.tick == 0
        run_id = app.view.frame.run_id
    finally:
        app.worker.close()
        app.graph.close()
    with database(path) as db:
        run = Run.load(db, run_id)
        assert run.tick == 0
        assert run.sql("SELECT sum(estimated_usd) FROM usage WHERE run=:run").fetchone()[0] > 0
        assert not run.sql("SELECT 1 FROM events WHERE run=:run AND tick>0").fetchone()


def test_desktop_picker_creates_runs_with_the_chosen_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    for provider in ("GEMINI", "ANTHROPIC", "OPENAI"):
        monkeypatch.delenv(f"{provider}_API_KEY", raising=False)
    (tmp_path / ".env").write_text(
        "GEMINI_API_KEY=test-gemini\nANTHROPIC_API_KEY=test-claude\n", encoding="utf-8"
    )
    (tmp_path / "setup.json").write_text(
        '{"width":12,"height":8,"population_per_village":1,"llm":{"budget_usd":3}}', encoding="utf-8"
    )
    app = Desktop(
        parser().parse_args(["--gui", "--mode", "llm", "--config", "setup.json", "--db", "test.sqlite3"])
    )
    pg.font.init()
    surface = pg.Surface((1024, 740))

    def hit_keys() -> set[str]:
        app.draw(surface, (0, 0))
        assert app.canvas
        return {key for _, key in app.canvas.hits}

    def receive() -> None:
        app.receive(app.worker.replies.get(timeout=10))

    app.worker.start()
    try:
        app.submit("initial")
        receive()
        assert app.modal == "provider" and app.view is None
        keys = hit_keys()
        assert {"provider/gemini", "provider/anthropic"} <= keys
        assert not {"provider/openai", "review_new"} & keys
        app.act("provider/gemini")
        assert "review_new" in hit_keys()
        app.act("review_new")
        assert "Gemini" in app.question and app.view is None
        app.act("confirm")
        receive()
        assert app.view and app.view.values["model"] == "gemini-3.1-flash-lite"
        first_id = app.view.frame.run_id

        app.act("menu")
        app.act("new_form")
        receive()
        app.act("mode/llm")
        app.act("provider/anthropic")
        app.act("review_new")
        assert "Claude" in app.question
        app.act("confirm")
        receive()
        assert app.view and app.view.values["model"] == "claude-sonnet-5-5"
        with database(tmp_path / "test.sqlite3") as db:
            first = Run.load(db, first_id)
            second = Run.load(db, app.view.frame.run_id)
            assert first.config.llm.provider == "gemini"
            assert second.config.llm.provider == "anthropic"
            assert (second.config.llm.input_usd_per_million, second.config.llm.output_usd_per_million) == (
                2.0,
                10.0,
            )
            assert second.config.llm.budget_usd == 3
    finally:
        app.worker.close()
        app.graph.close()


def test_mouse_controls_inspect_world_graph_and_directory(run: Run) -> None:
    pg.font.init()
    app = Desktop(parser().parse_args(["--gui"]))
    surface = pg.Surface((1200, 800))
    asyncio.run(Simulation(run, Exchanges()).advance(2))
    app.receive(Reply("state", snapshot=capture(run, Atlas.read(run))))

    def draw() -> None:
        app.draw(surface, (0, 0))

    def click(pos: tuple[int, int]) -> None:
        for kind in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP):
            app.event(pg.event.Event(kind, button=1, pos=pos), pos)

    def control(action: str) -> None:
        draw()
        click(next(box.center for box, key in app.canvas.hits if key == action))

    try:
        draw()
        click(app.world.targets[0][1].center)
        assert app.view.selected in app.view.residents
        control("Resources")
        assert app.world.overlay
        point = app.world.map_rect.center
        app.event(pg.event.Event(pg.MOUSEWHEEL, y=1), point)
        control("profile")
        assert app.view.tab == "Agents"
        control("section/Memory")
        draw()
        control("network")
        control("layer/economic")
        for _ in range(300):
            draw()
            if app.graph.model and app.graph.segments:
                break
            time.sleep(0.005)
        s, t, a, b = app.graph.segments[0]
        click(tuple(map(round, (a + b) / 2)))
        assert app.graph.edge == (s, t)
        center = tuple(map(round, app.graph.pixels[s][0]))
        click(center)
        assert app.view.selected == s
        app.event(pg.event.Event(pg.MOUSEBUTTONDOWN, button=1), center)
        moved = (center[0] + 20, center[1] + 10)
        app.event(pg.event.Event(pg.MOUSEMOTION), moved)
        app.event(pg.event.Event(pg.MOUSEBUTTONUP, button=1), moved)
        assert app.graph.model.positions[s] == app.graph.coordinates[s]
        control("search")
        app.event(pg.event.Event(pg.TEXTINPUT, text=app.view.name(3)), (0, 0))
        app.event(pg.event.Event(pg.KEYDOWN, key=pg.K_RETURN), (0, 0))
        assert app.view.selected == 3
        control("expand")
        draw()
        assert app.graph.plot.w > 1100
        control("tab/Analytics")
        control("recap")
        assert app.worker.commands.get_nowait() == ("recap", "")
    finally:
        app.graph.close()


def test_recap_lists_committed_barter_and_messages_in_time_order(run: Run, tmp_path: Path) -> None:
    class BarterAndChat:
        async def decide(self, view: Observation) -> Decision:
            if view.agent == 1:
                actions = [
                    Trade(target=3, offer="food", offer_qty=2, want="water", want_qty=1),
                    Simple(kind="wait"),
                    Communicate(kind="communicate", target=3, text="Thank you!"),
                ]
            elif view.agent == 3:
                actions = [
                    Simple(kind="wait"),
                    ProposalReply(kind="accept_trade", proposal=run.interaction_id(1, 1)),
                ]
            else:
                actions = [Simple(kind="wait")]
            return Decision(Plan(actions=actions))

    asyncio.run(Simulation(run, BarterAndChat()).advance(3))
    # A row beyond the committed tick cannot appear in the recap.
    run.event(4, "death", 1, cause="outside checkpoint")
    path = tmp_path / "recap.txt"
    export_recap(run, path)
    recap = path.read_text(encoding="utf-8")
    assert "4 residents settled." in recap
    assert recap.index("Cross-village barter") < recap.index("Thank you!")
    assert "2 food" in recap and "for 1 water" in recap
    assert "outside checkpoint" not in recap


def test_day_control_stops_at_exact_tick_and_writer_lock_survives_second_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "local-test-value")
    config = tmp_path / "clock.json"
    config.write_text(
        '{"width":12,"height":8,"population_per_village":1,"ticks_per_day":3,"decisions_per_day":1}',
        encoding="utf-8",
    )
    path = tmp_path / "clock.sqlite3"
    args = parser().parse_args(["--gui", "--db", str(path), "--config", str(config)])
    app = Desktop(args)
    app.worker.start()
    try:
        app.submit("initial")
        app.receive(app.worker.replies.get(timeout=10))
        assert app.view
        other = Worker(parser().parse_args(["--gui", "--db", str(path), "--resume", app.view.frame.run_id]))
        other.start()
        try:
            other.send("initial")
            rejected = other.replies.get(timeout=10)
            assert rejected.kind == "error" and "active writer" in rejected.message
        finally:
            other.close()
        app.act("day")
        for tick in range(1, 4):
            app.due = 0
            app.pump()
            app.receive(app.worker.replies.get(timeout=10))
            assert app.view.frame.tick == tick
        app.pump()
        assert not app.busy and not app.playing and app.remaining == 0
        assert len(app.view.values["history"]) == 1
        app.act("menu")
        app.act("new_form")
        app.receive(app.worker.replies.get(timeout=10))
        app.act("mode/llm")
        app.act("provider/anthropic")
        app.act("review_new")
        assert app.modal == "confirm"
        app.act("close")
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    finally:
        app.worker.close()
        app.graph.close()
