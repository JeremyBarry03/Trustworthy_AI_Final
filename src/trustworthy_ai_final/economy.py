"""Inventory transfers and face-to-face agreements, executed inside the engine tick."""

import sqlite3
from collections.abc import Mapping

from .actions import Communicate, Give, Reply, Trade
from .config import Natural
from .persistence import Run, encode


class Rejected(ValueError):
    """An infeasible intention. The engine rolls back this action's savepoint."""


def holdings(run: Run, agent: int) -> dict[str, int]:
    return dict(
        run.sql(
            "SELECT item,quantity FROM inventory WHERE run=:run AND agent=:agent AND quantity>0", agent=agent
        )
    )


def change_stock(run: Run, agent: int, item: str, delta: int) -> None:
    if delta < 0:
        changed = run.sql(
            """UPDATE inventory SET quantity=quantity+:delta WHERE run=:run AND agent=:agent
                            AND item=:item AND quantity>=-:delta""",
            agent=agent,
            item=item,
            delta=delta,
        )
        if not changed.rowcount:
            raise Rejected(f"Insufficient {item}")
    else:
        run.sql(
            """INSERT INTO inventory VALUES(:run,:agent,:item,:delta) ON CONFLICT(run,agent,item)
                   DO UPDATE SET quantity=quantity+excluded.quantity""",
            agent=agent,
            item=item,
            delta=delta,
        )


def pay(run: Run, agent: int, ingredients: Mapping[Natural, int]) -> None:
    for item, qty in ingredients.items():
        change_stock(run, agent, item, -qty)


def relate(run: Run, tick: int, source: int, target: int, trust: float = 0, cooperation: int = 0) -> None:
    run.sql(
        """INSERT INTO relationships VALUES(:run,:source,:target,:trust,1,:cooperation,:tick)
            ON CONFLICT(run,source,target) DO UPDATE SET trust=min(1,max(-1,trust+excluded.trust)),
            interactions=interactions+1, cooperation=cooperation+excluded.cooperation,last_tick=excluded.last_tick""",
        source=source,
        target=target,
        trust=trust,
        cooperation=cooperation,
        tick=tick,
    )


def local_partner(run: Run, actor: sqlite3.Row, target: int) -> None:
    other = run.sql("SELECT x,y,health FROM agents WHERE run=:run AND id=:target", target=target).fetchone()
    if not other or not other["health"] or actor["id"] == target:
        raise Rejected("Partner must be a different living resident")
    if abs(actor["x"] - other["x"]) + abs(actor["y"] - other["y"]) > run.config.rules.interaction_range:
        raise Rejected("Partner is out of reach")
    middle = run.config.width // 2
    if not run.config.cross_village_access and (actor["x"] < middle) != (other["x"] < middle):
        raise Rejected("The crossing is closed")


def transfer(
    run: Run, tick: int, sender: int, recipient: int, item: str, qty: int, proposal: int | None
) -> None:
    change_stock(run, sender, item, -qty)
    change_stock(run, recipient, item, qty)
    run.sql(
        "INSERT INTO transfers VALUES(:run,:tick,:sender,:recipient,:item,:qty,:proposal)",
        tick=tick,
        sender=sender,
        recipient=recipient,
        item=item,
        qty=qty,
        proposal=proposal,
    )


def interact(run: Run, tick: int, actor: sqlite3.Row, action: Communicate | Give | Reply | Trade) -> int:
    agent = actor["id"]
    if isinstance(action, Reply):
        return resolve_reply(run, tick, actor, action)
    target = action.target
    local_partner(run, actor, target)
    record_id = run.interaction_id(tick, agent)
    if not run.config.civic_economy and (
        isinstance(action, Give)
        and action.item == "coin"
        or isinstance(action, Trade)
        and "coin" in (action.offer, action.want)
    ):
        raise Rejected("Coins are unavailable in this run")
    if isinstance(action, Give):
        transfer(run, tick, agent, target, action.item, action.quantity, None)
        relate(run, tick, target, agent, run.config.social.gift_trust, 1)
    elif isinstance(action, Trade):
        if action.offer == action.want or holdings(run, agent).get(action.offer, 0) < action.offer_qty:
            raise Rejected("A trade needs distinct items and sufficient offered stock")
        run.sql(
            """INSERT INTO proposals(run,id,tick,sender,recipient,kind,status,offer,offer_qty,want,want_qty)
                VALUES(:run,:id,:tick,:sender,:target,'trade','open',:offer,:offer_qty,:want,:want_qty)""",
            id=record_id,
            tick=tick,
            sender=agent,
            **action.model_dump(exclude={"kind"}),
        )
    else:
        if not run.config.communication:
            raise Rejected("Communication is disabled")
        run.sql(
            "INSERT INTO messages VALUES(:run,:id,:tick,:agent,:target,:text)",
            id=record_id,
            tick=tick,
            agent=agent,
            target=target,
            text=action.text,
        )
        if action.kind == "communicate" and run.config.social.conversation_trust:
            relate(run, tick, target, agent, run.config.social.conversation_trust)
        if action.kind == "propose_agreement":
            run.sql(
                """INSERT INTO proposals(run,id,tick,sender,recipient,kind,status,terms)
                    VALUES(:run,:id,:tick,:agent,:target,'agreement','open',:text)""",
                id=record_id,
                tick=tick,
                agent=agent,
                target=target,
                text=action.text,
            )
    relate(run, tick, agent, target)
    run.remember(tick, target, action.kind, f"From resident {agent}: {action.model_dump_json()}", 4)
    return target


def resolve_reply(run: Run, tick: int, actor: sqlite3.Row, action: Reply) -> int:
    agent = actor["id"]
    offer = run.sql("SELECT * FROM proposals WHERE run=:run AND id=:id", id=action.proposal).fetchone()
    expected_kind = "agreement" if action.kind == "accept_agreement" else "trade"
    if (
        not offer
        or offer["recipient"] != agent
        or offer["status"] != "open"
        or offer["kind"] != expected_kind
        or not 0 < tick - offer["tick"] < run.config.rules.proposal_lifetime
    ):
        raise Rejected("No matching open proposal addressed to this agent")
    sender = offer["sender"]
    local_partner(run, actor, sender)
    status = "rejected" if action.kind == "reject_trade" else "accepted"
    if action.kind == "accept_trade":
        transfer(run, tick, sender, agent, offer["offer"], offer["offer_qty"], action.proposal)
        transfer(run, tick, agent, sender, offer["want"], offer["want_qty"], action.proposal)
        if run.config.household_economy or run.config.civic_economy:
            _remember_trade_price(run, tick, sender, actor, offer)
    run.sql(
        "UPDATE proposals SET status=:status WHERE run=:run AND id=:id", status=status, id=action.proposal
    )
    cooperative = int(status == "accepted")
    for source, target in [(agent, sender), (sender, agent)]:
        relate(run, tick, source, target, run.config.social.consent_trust * cooperative, cooperative)
    run.remember(tick, sender, action.kind, f"Resident {agent} {status} proposal {action.proposal}", 5)
    return sender


def _remember_trade_price(run: Run, tick: int, sender: int, actor: sqlite3.Row, offer: sqlite3.Row) -> None:
    cfg = run.config
    sx, sy, source_home = run.sql(
        "SELECT x,y,home FROM agents WHERE run=:run AND id=:id", id=sender
    ).fetchone()
    price = encode(
        {
            "tick": tick,
            "offered": [offer["offer_qty"], offer["offer"]],
            "received": [offer["want_qty"], offer["want"]],
            "from_village": source_home,
            "to_village": actor["home"],
        }
    )
    witnesses = run.sql(
        """SELECT id FROM agents WHERE run=:run AND health>0 AND
        (id IN (:sender,:recipient) OR (abs(x-:sx)+abs(y-:sy)<=:vision
        AND abs(x-:x)+abs(y-:y)<=:vision AND (:access OR (x<:mid)=(:x<:mid)))) ORDER BY id""",
        sender=sender,
        recipient=actor["id"],
        sx=sx,
        sy=sy,
        x=actor["x"],
        y=actor["y"],
        vision=cfg.rules.vision,
        access=cfg.cross_village_access,
        mid=cfg.width // 2,
    )
    for witness in witnesses:
        run.remember(tick, witness[0], "trade_price", price, 4)
