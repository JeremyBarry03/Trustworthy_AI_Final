import asyncio
import json
from pathlib import Path

import pygame as pg

from trustworthy_ai_final.actions import Build, Family, Give, Plan, Reply, Simple, Trade
from trustworthy_ai_final.ambitions import resident_ambitions
from trustworthy_ai_final.analytics import coin_prices, export_results, summarize, village_totals
from trustworthy_ai_final.baseline import Decision
from trustworthy_ai_final.cli import parser
from trustworthy_ai_final.config import CivicRules, Config
from trustworthy_ai_final.economy import holdings
from trustworthy_ai_final.mechanics import execute
from trustworthy_ai_final.observation import Observation
from trustworthy_ai_final.opportunities import opportunities
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation
from trustworthy_ai_final.ui.agents_view import AgentsScreen
from trustworthy_ai_final.ui.analytics_view import series
from trustworthy_ai_final.ui.app import Desktop
from trustworthy_ai_final.ui.snapshot import Atlas, capture
from trustworthy_ai_final.ui.theme import Canvas
from trustworthy_ai_final.ui.view import View
from trustworthy_ai_final.ui.worker import Reply as WorkerReply


def test_coin_trades_conserve_money_and_value_only_completed_sales(tmp_path: Path) -> None:
    with database(tmp_path / "market.sqlite3") as db:
        run = Run.create(db, Config(width=12, height=8, population_per_village=2))
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run")
            assert execute(run, 1, 1, Trade(target=3, offer="food", offer_qty=2, want="coin", want_qty=4))
            assert not coin_prices(run, 1)
            offer = run.interaction_id(1, 1)
            assert not execute(run, 2, 2, Reply(kind="accept_trade", proposal=offer))
            assert execute(run, 2, 3, Reply(kind="accept_trade", proposal=offer))
            assert execute(run, 3, 1, Trade(target=3, offer="food", offer_qty=1, want="coin", want_qty=50))
            assert not execute(run, 4, 3, Reply(kind="accept_trade", proposal=run.interaction_id(3, 1)))
            assert execute(run, 4, 3, Give(target=1, item="coin", quantity=1))
            assert execute(run, 5, 2, Give(target=1, item="water", quantity=1))
            assert execute(run, 6, 2, Give(target=1, item="water", quantity=1))
            run.sql("UPDATE runs SET tick=6 WHERE id=:run")
        assert sum(holdings(run, agent)["coin"] for agent in range(1, 5)) == 48
        prices = coin_prices(run, 6)
        assert prices == {"food": 2}
        stats = village_totals(run, 6)
        assert stats["Buryport"]["cash"] == 29
        assert stats["Buryport"]["market_wealth"] == 37
        assert stats["Greylock"]["coin_spending"] == 4
        assert stats["Buryport"]["volume"] == 2 and stats["Greylock"]["volume"] == 0
        assert dict(run.sql("SELECT id,reputation FROM agents WHERE run=:run")) == {1: 1, 2: 1, 3: 1, 4: 0}
        assert not coin_prices(run, 2 + 7 * run.config.ticks_per_day)
        payload = json.loads(capture(run, Atlas.read(run)).payload)
        assert payload["agents"][0]["market_wealth"] == 19


def test_completed_self_favoring_extreme_prices_cost_reputation(tmp_path: Path) -> None:
    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        starting_inventory={"food": 20},
        civic=CivicRules(starting_coins=50),
    )
    with database(tmp_path / "prices.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run")
            for tick in (1, 3, 5):
                assert execute(
                    run, tick, 1, Trade(target=2, offer="food", offer_qty=1, want="coin", want_qty=2)
                )
                assert execute(
                    run, tick + 1, 2, Reply(kind="accept_trade", proposal=run.interaction_id(tick, 1))
                )
            assert dict(run.sql("SELECT id,reputation FROM agents WHERE run=:run")) == {
                1: 1,
                2: 1,
                3: 0,
                4: 0,
            }
            assert execute(run, 7, 1, Trade(target=3, offer="food", offer_qty=1, want="coin", want_qty=6))
            assert not run.sql("SELECT 1 FROM reputation_penalties WHERE run=:run").fetchone()
            assert execute(run, 8, 3, Reply(kind="accept_trade", proposal=run.interaction_id(7, 1)))
            assert execute(run, 9, 2, Trade(target=1, offer="coin", offer_qty=1, want="food", want_qty=2))
            assert execute(run, 10, 1, Reply(kind="accept_trade", proposal=run.interaction_id(9, 2)))
            # A seller choosing to offer a steep discount does not penalize the buyer who accepts it.
            assert execute(run, 11, 1, Trade(target=3, offer="food", offer_qty=2, want="coin", want_qty=1))
            assert execute(run, 12, 3, Reply(kind="accept_trade", proposal=run.interaction_id(11, 1)))
        penalties = run.sql("SELECT agent,kind,points FROM reputation_penalties WHERE run=:run ORDER BY tick")
        assert [tuple(row) for row in penalties] == [(1, "unfair_trade", 2), (2, "unfair_trade", 2)]
        assert dict(run.sql("SELECT id,reputation FROM agents WHERE run=:run")) == {1: -1, 2: -1, 3: 1, 4: 0}


def test_resident_rankings_sort_both_metrics_and_open_profiles(tmp_path: Path) -> None:
    pg.font.init()
    app = Desktop(parser().parse_args(["--gui"]))
    surface = pg.Surface((1200, 800))
    try:
        with database(tmp_path / "rankings.sqlite3") as db:
            run = Run.create(db, Config(width=12, height=8, population_per_village=2))
            with run.transaction():
                run.sql("UPDATE agents SET health=0 WHERE run=:run AND id=4")
                run.sql("UPDATE agents SET name='Ivy' WHERE run=:run AND id=1")
                run.sql("UPDATE agents SET name='Aster',reputation=3 WHERE run=:run AND id=2")
                run.sql("UPDATE agents SET name='Zinnia' WHERE run=:run AND id=3")
                run.sql("UPDATE inventory SET quantity=25 WHERE run=:run AND item='coin' AND agent=1")
            app.receive(WorkerReply("state", snapshot=capture(run, Atlas.read(run))))

        def click(action: str, *, ranked: bool = False) -> None:
            app.draw(surface, (0, 0))
            assert app.canvas
            pos = next(
                box.center
                for box, key in app.canvas.hits
                if key == action and (not ranked or app.agents.detail.contains(box))
            )
            for kind in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP):
                app.event(pg.event.Event(kind, button=1, pos=pos), pos)

        def ranked_rows() -> list[str]:
            app.draw(surface, (0, 0))
            assert app.canvas
            return [
                key
                for box, key in app.canvas.hits
                if app.agents.detail.contains(box) and key.startswith("select/")
            ]

        click("tab/Agents")
        click("rankings")
        assert ranked_rows() == ["select/1", "select/2", "select/3"]
        click("rank/reputation")
        assert ranked_rows() == ["select/2", "select/1", "select/3"]
        click("select/2", ranked=True)
        assert app.view and app.view.selected == 2
        assert not app.agents.ranking
    finally:
        app.worker.close()
        app.graph.close()


def test_voluntary_family_birth_adulthood_and_replay(tmp_path: Path) -> None:
    class Cooperative:
        async def decide(self, view: Observation) -> Decision:
            action = {
                (1, 1): Build(structure="shelter"),
                (1, 2): Give(target=1, item="water", quantity=1),
                (2, 1): Give(target=2, item="food", quantity=1),
                (2, 2): Family(kind="accept_family", target=1),
                (3, 1): Family(kind="invite_family", target=2),
                (4, 2): Family(kind="accept_family", target=1),
            }.get((view.tick, view.agent), Simple(kind="rest"))
            if view.tick == 3 and view.agent == 1:
                assert action.model_dump() in opportunities(cfg, view)
            if view.tick == 4 and view.agent == 2:
                assert view.civic["family"]["invitations"] == [1]
                assert action.model_dump() in opportunities(cfg, view)
            if view.tick == 4 and view.agent == 1:
                assert not any(option["kind"] == "invite_family" for option in opportunities(cfg, view))
            if view.tick == 7 and view.agent == 5:
                run.sql("INSERT INTO usage VALUES(:run,7,5,0,'ok',100,20,0.00002)")
            return Decision(Plan(actions=[action]))

    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        ticks_per_day=3,
        decisions_per_day=3,
        starting_inventory={"food": 8, "water": 8, "timber": 3, "stone": 2},
        civic=CivicRules(childhood_days=1),
    )
    with database(tmp_path / "families.sqlite3") as db:
        run = Run.create(db, cfg)
        engine = Simulation(run, Cooperative())
        asyncio.run(engine.advance(3))
        assert run.sql("SELECT count(*) FROM families WHERE run=:run").fetchone()[0] == 0
        prior = dict(run.sql("SELECT id,reputation FROM agents WHERE run=:run"))
        asyncio.run(engine.advance(3))
        family = run.sql("SELECT child,guardian_a,guardian_b,born FROM families WHERE run=:run").fetchone()
        assert tuple(family) == (5, 1, 2, 4)
        family_view = View(capture(run, Atlas.read(run)), selected=5)
        assert family_view.residents[1]["reputation"] == prior[1] + 3
        assert family_view.residents[2]["reputation"] == prior[2] + 3
        assert family_view.residents[5]["reputation"] == 0
        assert family_view.residents[5]["ambition"] in resident_ambitions(cfg)
        assert family_view.residents[5]["secondary_ambition"] in resident_ambitions(cfg)
        assert family_view.residents[5]["secondary_ambition"] != family_view.residents[5]["ambition"]
        assert dict(
            run.sql("SELECT agent,points FROM reputation_credits WHERE run=:run AND kind='birth'")
        ) == {
            1: 3,
            2: 3,
        }
        assert family_view.name(5) == "Juniper (child)"
        assert (
            family_view.residents[5]["home"]
            == family_view.residents[1]["home"]
            == family_view.residents[2]["home"]
        )
        assert (
            run.sql(
                "SELECT t.village FROM agents a JOIN tiles t USING(run,x,y) WHERE a.run=:run AND a.id=5"
            ).fetchone()[0]
            == "Buryport"
        )
        assert family_view.residents[5]["parents"] == [1, 2]
        assert family_view.residents[1]["children"] == family_view.residents[2]["children"] == [5]
        pg.font.init()
        screen = AgentsScreen()
        screen.action("section/Family", family_view)
        canvas = Canvas(pg.Surface((1000, 570)), (0, 0))
        screen.draw(canvas, canvas.s.get_rect(), family_view)
        assert {key for hit, key in canvas.hits if screen.detail.contains(hit)} == {"select/1", "select/2"}
        screen.action("select/1", family_view)
        canvas.hits.clear()
        screen.draw(canvas, canvas.s.get_rect(), family_view)
        assert family_view.selected == 1
        assert {key for hit, key in canvas.hits if screen.detail.contains(hit)} == {"select/5"}
        screen.action("select/5", family_view)
        assert family_view.selected == 5
        assert not run.sql("SELECT 1 FROM decisions WHERE run=:run AND agent=5").fetchone()
        assert holdings(run, 5) == {"food": 3, "water": 3}
        assert summarize(run, 6)["survival_rate"] == 1
        stats = village_totals(run, 6)["Buryport"]
        assert (stats["population"], stats["children"], stats["births"]) == (3, 1, 1)
        view = json.loads(capture(run, Atlas.read(run)).history)
        assert series("Births", view)[1][0].values == [0, 1]
        asyncio.run(engine.advance(3))
        adult_view = View(capture(run, Atlas.read(run)))
        assert adult_view.name(5) == "Juniper"
        assert adult_view.residents[5]["parents"] == [1, 2]
        assert run.sql("SELECT min(tick) FROM decisions WHERE run=:run AND agent=5").fetchone()[0] == 7
        assert run.interaction_id(9, 5) != run.interaction_id(10, 1)
        assert asyncio.run(verify_replay(run))
        path = tmp_path / "family.json"
        export_results(run, path)
        result = json.loads(path.read_text(encoding="utf-8"))
        assert result["families"][0]["child"] == 5
        assert result["reputation_credits"]
