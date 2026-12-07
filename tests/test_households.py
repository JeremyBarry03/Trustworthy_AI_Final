import json
from pathlib import Path

import pytest

from trustworthy_ai_final.actions import InviteHousemate, Reply, Simple, Trade
from trustworthy_ai_final.config import Config
from trustworthy_ai_final.economy import holdings, relate
from trustworthy_ai_final.mechanics import execute, metabolize
from trustworthy_ai_final.observation import observe
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.ui.snapshot import Atlas, capture


def test_two_voluntary_housemates_recover_and_build_trust(tmp_path: Path) -> None:
    cfg = Config(width=12, height=8, population_per_village=2)
    with database(tmp_path / "homes.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4,health=80,energy=50 WHERE run=:run")
            run.sql("INSERT INTO structures VALUES(:run,4,4,'shelter',1,0)")
            assert execute(run, 1, 1, Simple(kind="claim_shelter"))
            assert not execute(run, 2, 1, InviteHousemate(target=2))
            assert not execute(run, 2, 2, Simple(kind="claim_shelter"))
            relate(run, 2, 1, 2, 0.05)
            relate(run, 2, 2, 1, 0.05)
            assert observe(run, 1, 3).housing["eligible_guests"] == [2]
            assert execute(run, 3, 1, InviteHousemate(target=2))
            assert observe(run, 2, 4).housing["invitations"] == [[4, 4]]
            assert execute(run, 4, 2, Simple(kind="claim_shelter"))
            assert not execute(run, 5, 3, Simple(kind="claim_shelter"))
            metabolize(run, cfg.ticks_per_day)
        occupants = list(
            run.sql("SELECT id,health,energy FROM agents WHERE run=:run AND id IN (1,2) ORDER BY id")
        )
        assert [tuple(row) for row in occupants] == [(1, 86, 73), (2, 86, 74)]
        assert holdings(run, 1)["food"] == 2 and holdings(run, 1)["water"] == 2
        assert run.sql("SELECT trust FROM relationships WHERE run=:run AND source=1 AND target=2").fetchone()[
            0
        ] == pytest.approx(0.07)


def test_tended_garden_and_witnessed_trade(tmp_path: Path) -> None:
    cfg = Config(width=12, height=8, population_per_village=2)
    with database(tmp_path / "garden.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run AND id IN (1,2,3)")
            run.sql("UPDATE agents SET x=10,y=7 WHERE run=:run AND id=4")
            run.sql("INSERT INTO structures VALUES(:run,4,4,'garden',1,0)")
            run.sql("UPDATE deposits SET stock=0 WHERE run=:run AND x=4 AND y=4 AND resource='food'")
            assert execute(run, 1, 1, Simple(kind="tend_garden"))
            assert not execute(run, 2, 2, Simple(kind="tend_garden"))
            assert execute(run, 2, 1, Trade(target=2, offer="food", offer_qty=2, want="water", want_qty=1))
            proposal = run.sql("SELECT id FROM proposals WHERE run=:run").fetchone()[0]
            assert observe(run, 3, 3).recent_trades == []
            assert execute(run, 3, 2, Reply(kind="accept_trade", proposal=proposal))
            metabolize(run, cfg.ticks_per_day)
        stock = run.sql(
            "SELECT stock FROM deposits WHERE run=:run AND x=4 AND y=4 AND resource='food'"
        ).fetchone()[0]
        assert stock == 12
        for agent in (1, 2, 3):
            price = observe(run, agent, 25).recent_trades[0]
            assert price["offered"] == [2, "food"] and price["received"] == [1, "water"]
        assert observe(run, 4, 25).recent_trades == []
        snapshot = capture(run, Atlas.read(run), history=b"[]")
        residents = {a["id"]: a for a in json.loads(snapshot.payload)["agents"]}
        assert residents[3]["trade_prices"] == observe(run, 3, 25).recent_trades
        assert "trade_prices" not in residents[4]


def test_daily_shortage_is_not_cleared_by_one_meal(tmp_path: Path) -> None:
    cfg = Config(width=12, height=8, population_per_village=1, starting_inventory={})
    with database(tmp_path / "rations.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            for day in range(1, 9):
                metabolize(run, day * cfg.ticks_per_day)
            assert tuple(
                run.sql(
                    "SELECT health,food_deficit,water_deficit FROM agents WHERE run=:run AND id=1"
                ).fetchone()
            ) == (96, 8, 8)
            run.sql("INSERT INTO inventory VALUES(:run,1,'food',1),(:run,1,'water',1)")
            metabolize(run, 9 * cfg.ticks_per_day)
        assert tuple(
            run.sql("SELECT health,food_deficit,water_deficit FROM agents WHERE run=:run AND id=1").fetchone()
        ) == (98, 7, 7)
