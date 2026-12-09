"""Voluntary families and reputation earned through recorded contributions."""

import json
import random
import sqlite3

from .actions import Family
from .ambitions import resident_ambitions, secondary_ambition
from .analytics import coin_prices
from .config import RESIDENT_ID_LIMIT, TRAITS
from .economy import Rejected, change_stock, holdings, local_partner
from .persistence import Run, encode
from .world import resident_name

REPUTATION_ACTIONS = {"accept_trade", "build", "tend_garden", "deliver_job"}
INJURY_REPUTATION_COST = 3
UNFAIR_TRADE_REPUTATION_COST = 2
UNFAIR_PRICE_FACTOR = 2
PRICE_MINIMUM_OBSERVATIONS = 3


def credit_reputation(run: Run, tick: int, agent: int, kind: str, *, points: int = 1) -> None:
    day = (tick - 1) // run.config.ticks_per_day + 1
    if run.sql(
        """INSERT OR IGNORE INTO reputation_credits(run,agent,day,kind,tick,points)
        VALUES(:run,:agent,:day,:kind,:tick,:points)""",
        agent=agent,
        day=day,
        kind=kind,
        tick=tick,
        points=points,
    ).rowcount:
        run.sql(
            "UPDATE agents SET reputation=reputation+:points WHERE run=:run AND id=:agent",
            agent=agent,
            points=points,
        )


def penalize_reputation(run: Run, tick: int, agent: int, kind: str, reference: int, points: int) -> dict:
    if not run.sql(
        """INSERT OR IGNORE INTO reputation_penalties(run,agent,tick,kind,reference,points)
        VALUES(:run,:agent,:tick,:kind,:reference,:points)""",
        agent=agent,
        tick=tick,
        kind=kind,
        reference=reference,
        points=points,
    ).rowcount:
        return {}
    run.sql(
        "UPDATE agents SET reputation=reputation-:points WHERE run=:run AND id=:agent",
        agent=agent,
        points=points,
    )
    run.remember(
        tick,
        agent,
        "reputation_penalty",
        f"Your public reputation dropped by {points} for {kind.replace('_', ' ')}.",
        6,
    )
    return {"reputation_agent": agent, "reputation_change": -points}


def assess_trade_reputation(run: Run, tick: int, proposal: int) -> dict:
    sender, recipient, offer, offer_qty, want, want_qty = run.sql(
        """SELECT sender,recipient,offer,offer_qty,want,want_qty
        FROM proposals WHERE run=:run AND id=:id""",
        id=proposal,
    ).fetchone()
    if offer == "coin":
        buyer, seller, item, unit_price = sender, recipient, want, offer_qty / want_qty
    elif want == "coin":
        buyer, seller, item, unit_price = recipient, sender, offer, want_qty / offer_qty
    else:
        return {}
    prior = coin_prices(run, tick - 1, minimum_observations=PRICE_MINIMUM_OBSERVATIONS).get(item)
    if prior is None:
        return {}
    if unit_price > prior * UNFAIR_PRICE_FACTOR:
        beneficiary = seller
    elif unit_price < prior / UNFAIR_PRICE_FACTOR:
        beneficiary = buyer
    else:
        return {}
    if beneficiary != sender:
        return {}
    penalty = penalize_reputation(
        run, tick, beneficiary, "unfair_trade", proposal, UNFAIR_TRADE_REPUTATION_COST
    )
    return {**penalty, "priced_item": item, "unit_price": unit_price, "market_price": prior}


def _home_tile(run: Run, resident: sqlite3.Row) -> tuple[int, int] | None:
    x, y = resident["x"], resident["y"]
    shelter = run.sql(
        """SELECT 1 FROM structures s JOIN tiles t USING(run,x,y)
        WHERE s.run=:run AND s.x=:x AND s.y=:y AND s.kind='shelter' AND t.village=:home""",
        x=x,
        y=y,
        home=resident["home"],
    ).fetchone()
    return (x, y) if shelter else None


def _guardian_ready(run: Run, resident: sqlite3.Row, tick: int) -> bool:
    if not resident["health"] or resident["adult_tick"] > tick:
        return False
    if resident["food_deficit"] or resident["water_deficit"]:
        return False
    stock = holdings(run, resident["id"])
    if min(stock.get("food", 0), stock.get("water", 0)) <= run.config.civic.family_rations_per_guardian:
        return False
    return not run.sql(
        """SELECT 1 FROM families f JOIN agents a ON a.run=f.run AND a.id=f.child
        WHERE f.run=:run AND (f.guardian_a=:agent OR f.guardian_b=:agent) AND a.health>0 AND a.adult_tick>:tick""",
        agent=resident["id"],
        tick=tick,
    ).fetchone()


def _family_site(run: Run, actor: sqlite3.Row, partner: sqlite3.Row, tick: int) -> tuple[int, int]:
    local_partner(run, actor, partner["id"])
    if actor["home"] != partner["home"]:
        raise Rejected("Guardians must belong to the same village")
    if not all(_guardian_ready(run, resident, tick) for resident in (actor, partner)):
        raise Rejected("Both adult guardians need spare rations, no shortage, and no dependent child")
    if (
        run.sql(
            """SELECT count(*) FROM relationships WHERE run=:run AND trust>=:trust AND
        ((source=:a AND target=:b) OR (source=:b AND target=:a))""",
            a=actor["id"],
            b=partner["id"],
            trust=run.config.civic.family_trust,
        ).fetchone()[0]
        != 2
    ):
        raise Rejected("Guardians need mutual trust")
    site = _home_tile(run, actor) or _home_tile(run, partner)
    if site is None:
        raise Rejected("One guardian must be at a shelter in their home village")
    return site


def family_options(run: Run, actor: sqlite3.Row, tick: int, reachable: list[int]) -> dict:
    if not reachable:
        return {"eligible": [], "invitations": []}
    applicants = {
        row[0]
        for row in run.sql(
            """SELECT sender FROM family_requests WHERE run=:run AND recipient=:agent
            AND tick<:now AND tick>:old""",
            agent=actor["id"],
            now=tick,
            old=tick - run.config.rules.proposal_lifetime,
        )
    }
    eligible = []
    if _guardian_ready(run, actor, tick):
        for peer in reachable:
            partner = run.sql("SELECT * FROM agents WHERE run=:run AND id=:id", id=peer).fetchone()
            if not partner or actor["home"] != partner["home"]:
                continue
            try:
                _family_site(run, actor, partner, tick)
            except Rejected:
                continue
            eligible.append(peer)
    request = run.sql(
        "SELECT recipient FROM family_requests WHERE run=:run AND sender=:agent AND tick>:old",
        agent=actor["id"],
        old=tick - run.config.rules.proposal_lifetime,
    ).fetchone()
    return {
        "eligible": eligible[:5],
        "invitations": [n for n in eligible if n in applicants][:5],
        "sent_to": request[0] if request else None,
    }


def family_action(run: Run, tick: int, actor: sqlite3.Row, action: Family) -> dict:
    if not run.config.civic_economy or not run.config.household_economy:
        raise Rejected("Families are unavailable in this run")
    partner = run.sql("SELECT * FROM agents WHERE run=:run AND id=:id", id=action.target).fetchone()
    if partner is None:
        raise Rejected("Unknown guardian")
    site = _family_site(run, actor, partner, tick)
    if action.kind == "invite_family":
        run.sql(
            """INSERT INTO family_requests VALUES(:run,:agent,:partner,:tick)
            ON CONFLICT(run,sender) DO UPDATE SET recipient=excluded.recipient,tick=excluded.tick""",
            agent=actor["id"],
            partner=action.target,
            tick=tick,
        )
        return {}
    if not run.sql(
        """SELECT 1 FROM family_requests WHERE run=:run AND sender=:partner AND recipient=:agent
        AND tick<:now AND tick>:old""",
        partner=action.target,
        agent=actor["id"],
        now=tick,
        old=tick - run.config.rules.proposal_lifetime,
    ).fetchone():
        raise Rejected("No valid family invitation from this resident")

    child = run.sql("SELECT max(id)+1 FROM agents WHERE run=:run").fetchone()[0]
    if child > RESIDENT_ID_LIMIT:
        raise Rejected("Resident limit reached")
    cfg = run.config
    rng = random.Random(f"{cfg.seed}:child:{child}")
    traits = {
        name: round(min(1, max(0, rng.gauss(cfg.personality_mean, cfg.personality_sd))), 3) for name in TRAITS
    }
    mature = tick + cfg.civic.childhood_days * cfg.ticks_per_day
    primary = rng.choice(resident_ambitions(cfg))
    run.sql(
        """INSERT INTO agents(run,id,name,home,x,y,traits,short_goal,long_goal,ambition,secondary_ambition,adult_tick)
        VALUES(:run,:id,:name,:home,:x,:y,:traits,'Grow up safely','Contribute to my village',
               :ambition,:secondary,:adult)""",
        id=child,
        name=resident_name(cfg, child, newborn=True),
        home=actor["home"],
        x=site[0],
        y=site[1],
        traits=encode(traits),
        ambition=primary,
        secondary=secondary_ambition(cfg, primary, rng),
        adult=mature,
    )
    a, b = sorted((actor["id"], action.target))
    run.sql("INSERT INTO families VALUES(:run,:child,:a,:b,:tick)", child=child, a=a, b=b, tick=tick)
    for guardian in (a, b):
        for item in ("food", "water"):
            amount = cfg.civic.family_rations_per_guardian
            change_stock(run, guardian, item, -amount)
            change_stock(run, child, item, amount)
    run.sql(
        "DELETE FROM family_requests WHERE run=:run AND (sender IN (:a,:b) OR recipient IN (:a,:b))", a=a, b=b
    )
    run.event(tick, "birth", child, guardians=[a, b], adulthood_tick=mature)
    if cfg.civic.birth_reputation:
        credit_reputation(run, tick, a, "birth", points=cfg.civic.birth_reputation_points)
        credit_reputation(run, tick, b, "birth", points=cfg.civic.birth_reputation_points)
    return {"child": child}


def provision_children(run: Run, tick: int) -> None:
    """Guardians share spare supplies with dependent children at the daily ration check."""
    start, _ = run.config.day_window(tick)
    children = run.sql(
        """SELECT f.* FROM families f JOIN agents a ON a.run=f.run AND a.id=f.child
        WHERE f.run=:run AND a.health>0 AND a.adult_tick>:tick AND f.born<:tick ORDER BY f.child""",
        tick=tick,
    ).fetchall()
    for family in children:
        child = family["child"]
        stock = holdings(run, child)
        already_fed = {
            json.loads(row[0])["resource"]
            for row in run.sql(
                """SELECT detail FROM events WHERE run=:run AND actor=:child AND kind='consume'
                AND tick BETWEEN :start AND :tick""",
                child=child,
                start=start,
                tick=tick,
            )
        }
        for item in ("food", "water"):
            if stock.get(item) or item in already_fed:
                continue
            guardian = run.sql(
                """SELECT a.id FROM agents a JOIN inventory i ON i.run=a.run AND i.agent=a.id
                JOIN agents c ON c.run=a.run AND c.id=:child
                WHERE a.run=:run AND a.id IN (:a,:b) AND a.health>0 AND i.item=:item AND i.quantity>1
                AND abs(a.x-c.x)+abs(a.y-c.y)<=:reach ORDER BY i.quantity DESC,a.id LIMIT 1""",
                child=child,
                a=family["guardian_a"],
                b=family["guardian_b"],
                item=item,
                reach=run.config.rules.interaction_range,
            ).fetchone()
            if guardian:
                change_stock(run, guardian[0], item, -1)
                change_stock(run, child, item, 1)
                run.event(tick, "care", guardian[0], child, resource=item)
                credit_reputation(run, tick, guardian[0], "care")
