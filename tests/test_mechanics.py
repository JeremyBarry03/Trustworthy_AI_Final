import pytest
from pydantic import ValidationError

from trustworthy_ai_final.actions import Build, Communicate, Consume, Craft, Gather, Give, Move, Reply, Trade
from trustworthy_ai_final.config import Config, Shock
from trustworthy_ai_final.economy import change_stock, holdings
from trustworthy_ai_final.mechanics import execute, metabolize
from trustworthy_ai_final.persistence import Run
from trustworthy_ai_final.world import available


def test_movement_uses_terrain_cost_and_rejects_cliffs(run: Run) -> None:
    with run.transaction():
        assert execute(run, 1, 1, Move(x=5, y=4))
        run.sql("UPDATE agents SET y=1 WHERE run=:run AND id=1")
        assert not execute(run, 2, 1, Move(x=6, y=1))
        assert not execute(run, 3, 1, Move(x=-1, y=1))
    assert tuple(run.sql("SELECT x,y,energy FROM agents WHERE run=:run AND id=1").fetchone()) == (5, 1, 99)


def test_gather_consume_and_renewal_respect_stock(run: Run) -> None:
    with run.transaction():
        run.sql("UPDATE agents SET x=5,y=4 WHERE run=:run AND id=1")
        assert execute(run, 1, 1, Gather(resource="water"))
        assert execute(run, 2, 1, Consume(resource="water"))
        assert not execute(run, 3, 1, Gather(resource="iron"))
    assert holdings(run, 1)["water"] == 5
    cfg = Config(shock=Shock(start_day=2, percent_remaining=0))
    assert available(0, 10, 4, 0, 48, "Buryport", "food", cfg) == 4
    assert available(0, 10, 4, 0, 48, "Greylock", "food", cfg) == 8
    assert available(9, 10, 4, 0, 48, "Greylock", "food", cfg) == 10


def test_buryport_riverbank_water_bonus_stacks_with_basket(run: Run) -> None:
    with run.transaction():
        run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run AND id=1")
        run.sql("UPDATE agents SET x=8,y=4 WHERE run=:run AND id=2")
        change_stock(run, 1, "basket", 1)
        assert execute(run, 1, 1, Gather(resource="water"))
        assert execute(run, 1, 2, Gather(resource="water"))
    assert holdings(run, 1)["water"] == 11
    assert holdings(run, 2)["water"] == 6


def test_trades_require_recipient_consent_and_conserve_both_legs(run: Run) -> None:
    before = [holdings(run, a) for a in (1, 2)]
    with run.transaction():
        assert execute(run, 1, 1, Trade(target=2, offer="food", offer_qty=2, want="water", want_qty=1))
        offer = run.sql("SELECT id FROM proposals WHERE run=:run").fetchone()[0]
        assert not execute(run, 2, 3, Reply(kind="accept_trade", proposal=offer))
        assert [holdings(run, a) for a in (1, 2)] == before
        assert execute(run, 3, 2, Reply(kind="accept_trade", proposal=offer))
        assert not execute(run, 4, 2, Reply(kind="accept_trade", proposal=offer))
    assert holdings(run, 1) == {"food": 1, "timber": 1, "water": 4}
    assert holdings(run, 2) == {"food": 5, "timber": 1, "water": 2}


def test_failed_second_trade_leg_rolls_back_first_and_leaves_offer_open(run: Run) -> None:
    with run.transaction():
        assert execute(run, 1, 1, Trade(target=2, offer="food", offer_qty=1, want="iron", want_qty=1))
        offer = run.sql("SELECT id FROM proposals WHERE run=:run").fetchone()[0]
        assert not execute(run, 2, 2, Reply(kind="accept_trade", proposal=offer))
        assert holdings(run, 1)["food"] == holdings(run, 2)["food"] == 3
        assert run.sql("SELECT count(*) FROM transfers WHERE run=:run").fetchone()[0] == 0
        assert run.sql("SELECT status FROM proposals WHERE run=:run").fetchone()[0] == "open"
        assert execute(run, 3, 2, Reply(kind="reject_trade", proposal=offer))


def test_tools_and_structures_consume_inputs_and_work(run: Run) -> None:
    with run.transaction():
        change_stock(run, 1, "iron", 2)
        assert execute(run, 1, 1, Craft(product="pick"))
        assert not execute(run, 2, 1, Craft(product="pick"))
        change_stock(run, 1, "timber", 3)
        change_stock(run, 1, "stone", 2)
        assert execute(run, 3, 1, Build(structure="shelter"))
        assert not execute(run, 4, 1, Build(structure="shelter"))
    assert holdings(run, 1) == {"pick": 1, "food": 3, "water": 3}


def test_communication_gifting_and_voluntary_agreements(run: Run) -> None:
    with run.transaction():
        assert execute(run, 1, 1, Communicate(kind="propose_agreement", target=2, text="Meet by the water."))
        proposal = run.sql("SELECT id FROM proposals WHERE run=:run").fetchone()[0]
        assert execute(run, 2, 2, Reply(kind="accept_agreement", proposal=proposal))
        assert execute(run, 3, 2, Give(target=1, item="water", quantity=1))
    assert holdings(run, 1)["water"] == 4
    edges = dict(run.sql("SELECT source,trust FROM relationships WHERE run=:run"))
    assert edges[1] > edges[2]


def test_conversation_builds_recipient_trust_only_after_delivery(run: Run) -> None:
    with run.transaction():
        assert execute(run, 1, 1, Communicate(kind="communicate", target=2, text="A funny story"))
        assert run.sql("SELECT trust FROM relationships WHERE run=:run AND source=2 AND target=1").fetchone()[
            0
        ] == pytest.approx(0.02)
        assert (
            run.sql("SELECT trust FROM relationships WHERE run=:run AND source=1 AND target=2").fetchone()[0]
            == 0
        )
        run.sql("UPDATE agents SET x=10,y=7 WHERE run=:run AND id=2")
        assert not execute(run, 2, 1, Communicate(kind="communicate", target=2, text="Too far"))
        assert run.sql("SELECT trust FROM relationships WHERE run=:run AND source=2 AND target=1").fetchone()[
            0
        ] == pytest.approx(0.02)


def test_interaction_range_includes_three_steps_and_rejects_four(run: Run) -> None:
    from trustworthy_ai_final.observation import observe

    with run.transaction():
        run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run AND id=1")
        run.sql("UPDATE agents SET x=7,y=4 WHERE run=:run AND id=2")
        assert any(peer.id == 2 and peer.reachable for peer in observe(run, 1, 1).neighbors)
        assert execute(run, 1, 1, Give(target=2, item="food", quantity=1))
        run.sql("UPDATE agents SET x=8 WHERE run=:run AND id=2")
        assert not execute(run, 2, 1, Give(target=2, item="food", quantity=1))


def test_dead_and_exhausted_agents_cannot_transfer_resources(run: Run) -> None:
    with run.transaction():
        run.sql("UPDATE agents SET energy=0,health=1,thirst=99 WHERE run=:run AND id=1")
        assert not execute(run, 1, 1, Give(target=2, item="water", quantity=1))
        metabolize(run, 1)
        assert not execute(run, 2, 1, Consume(resource="water"))
    assert holdings(run, 2)["water"] == 3
    with pytest.raises(ValidationError):
        Give(target=2, item="water", quantity=-1)


def test_societal_focus_preserves_residents_during_deprivation(tmp_path) -> None:
    from trustworthy_ai_final.config import Config
    from trustworthy_ai_final.persistence import Run, database

    with database(tmp_path / "society.sqlite3") as db:
        run = Run.create(
            db,
            Config(
                width=12, height=8, population_per_village=1, societal_focus=True, household_economy=False
            ),
        )
        with run.transaction():
            run.sql("UPDATE agents SET health=1,hunger=100,thirst=100 WHERE run=:run AND id=1")
            metabolize(run, 1)
        assert tuple(
            run.sql("SELECT health,hunger,thirst FROM agents WHERE run=:run AND id=1").fetchone()
        ) == (1, 100, 100)
        assert run.sql("SELECT count(*) FROM events WHERE run=:run AND kind='death'").fetchone()[0] == 0


def test_grace_period_recovery_and_crossing(tmp_path) -> None:
    from trustworthy_ai_final.persistence import database

    config = Config(width=12, height=8, population_per_village=1, household_economy=False)
    with database(tmp_path / "new-rules.sqlite3") as db:
        run = Run.create(db, config)
        grace = 7 * config.ticks_per_day
        with run.transaction():
            run.sql("UPDATE agents SET x=5,y=1 WHERE run=:run AND id=1")
            run.sql("UPDATE agents SET x=9,y=1 WHERE run=:run AND id=2")
            change_stock(run, 2, "iron", 1)
            for tick in range(1, 11):
                assert execute(run, tick, 1, Move(x=9, y=1))
            assert tuple(run.sql("SELECT x,y FROM agents WHERE run=:run AND id=1").fetchone()) == (9, 1)
            assert execute(run, 11, 1, Trade(target=2, offer="food", offer_qty=1, want="iron", want_qty=1))
            offer = run.sql("SELECT id FROM proposals WHERE run=:run").fetchone()[0]
            assert execute(run, 12, 2, Reply(kind="accept_trade", proposal=offer))
            assert holdings(run, 1)["iron"] == 1 and holdings(run, 2)["food"] == 4
            for tick in range(1, grace + 1):
                metabolize(run, tick)
            assert run.sql("SELECT health FROM agents WHERE run=:run AND id=1").fetchone()[0] == 100
            metabolize(run, grace + 1)
            assert run.sql("SELECT health FROM agents WHERE run=:run AND id=1").fetchone()[0] == 96
            run.sql("UPDATE agents SET hunger=0,thirst=0 WHERE run=:run AND id=1")
            assert execute(run, grace + 2, 1, Consume(resource="water"))
            metabolize(run, grace + 2)
            assert tuple(
                run.sql("SELECT health,ticks_without_water FROM agents WHERE run=:run AND id=1").fetchone()
            ) == (98, 0)
