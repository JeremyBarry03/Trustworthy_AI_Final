"""Resolve one primitive atomically, then apply the shared biological clock."""

import sqlite3

from .actions import (
    AcceptJob,
    Action,
    Build,
    Consume,
    Craft,
    DeliverJob,
    Family,
    Gather,
    Give,
    Harm,
    InviteHousemate,
    JoinMeeting,
    LeaveMeeting,
    Move,
    OrganizeMeeting,
    PostJob,
    PostSupplyJob,
    Reply,
    ScheduleMeeting,
    Simple,
    SpeakMeeting,
)
from .civic import (
    INJURY_REPUTATION_COST,
    REPUTATION_ACTIONS,
    assess_trade_reputation,
    credit_reputation,
    family_action,
    penalize_reputation,
    provision_children,
)
from .economy import Rejected, change_stock, holdings, interact, local_partner, pay, relate
from .households import close_day, housing_action, tend_garden
from .jobs import accept_job, deliver_job, post_job, settle_construction
from .meetings import meeting_action
from .persistence import Run, encode
from .world import available


def _move(run: Run, actor: sqlite3.Row, action: Move) -> tuple[int, tuple[int, int]]:
    """One cardinal step toward the destination, preferring the longer axis."""
    cfg = run.config
    if not (0 <= action.x < cfg.width and 0 <= action.y < cfg.height):
        raise Rejected("Destination outside world")
    dx, dy = action.x - actor["x"], action.y - actor["y"]
    if dx == dy == 0:
        raise Rejected("Already at destination")
    middle, pass_y = cfg.width // 2, cfg.height // 2
    if (
        cfg.societal_focus is None
        and cfg.cross_village_access
        and (action.x < middle) != (actor["x"] < middle)
    ):
        if actor["y"] != pass_y:
            dx, dy = 0, pass_y - actor["y"]
        else:
            dy = 0
    if cfg.societal_focus is None and actor["x"] == middle and dx:
        dy = 0
    horizontal = abs(dx) >= abs(dy)
    x = actor["x"] + ((dx > 0) - (dx < 0) if horizontal else 0)
    y = actor["y"] + ((dy > 0) - (dy < 0) if not horizontal else 0)
    tile = run.sql("SELECT cost FROM tiles WHERE run=:run AND x=:x AND y=:y", x=x, y=y).fetchone()
    if not tile["cost"]:
        raise Rejected("Impassable terrain")
    if not cfg.cross_village_access and (x < cfg.width // 2) != (actor["x"] < cfg.width // 2):
        raise Rejected("The crossing is closed")
    run.sql("UPDATE agents SET x=:x,y=:y WHERE run=:run AND id=:actor", x=x, y=y, actor=actor["id"])
    return tile["cost"], (x, y)


def _gather(run: Run, tick: int, actor: sqlite3.Row, action: Gather) -> int:
    location = {"x": actor["x"], "y": actor["y"], "resource": action.resource}
    deposit = run.sql(
        """SELECT d.*,t.village,t.terrain FROM deposits d JOIN tiles t USING(run,x,y)
                      WHERE run=:run AND x=:x AND y=:y AND resource=:resource""",
        **location,
    ).fetchone()
    if not deposit:
        raise Rejected("Resource absent on this tile")
    stock = available(
        deposit["stock"],
        deposit["capacity"],
        deposit["renewal"],
        deposit["updated"],
        tick,
        deposit["village"],
        action.resource,
        run.config,
    )
    if stock == 0:
        raise Rejected("Deposit depleted")
    rules = run.config.rules
    tool = "pick" if action.resource in ("iron", "stone", "copper") else "basket"
    inventory = holdings(run, actor["id"])
    limit = rules.gather_units + rules.tool_bonus * bool(inventory.get(tool))
    if action.resource == "water" and inventory.get("water_jar"):
        limit += rules.tool_bonus
    if action.resource == "food" and inventory.get("sickle"):
        limit += rules.tool_bonus
    if action.resource == "water" and deposit["village"] == "Buryport" and deposit["terrain"] == "riverbank":
        limit += rules.buryport_river_water_bonus
    if action.resource == "food" and _structure_exists(run, actor, "garden"):
        limit += rules.garden_bonus
    quantity = min(stock, limit)
    run.sql(
        """UPDATE deposits SET stock=:stock,updated=:tick WHERE run=:run AND x=:x AND y=:y
            AND resource=:resource""",
        stock=stock - quantity,
        tick=tick,
        **location,
    )
    change_stock(run, actor["id"], action.resource, quantity)
    return quantity


def _structure_exists(run: Run, actor: sqlite3.Row, kind: str) -> bool:
    return bool(
        run.sql(
            "SELECT 1 FROM structures WHERE run=:run AND x=:x AND y=:y AND kind=:kind",
            x=actor["x"],
            y=actor["y"],
            kind=kind,
        ).fetchone()
    )


def _harm_resident(run: Run, tick: int, actor: sqlite3.Row, target: int) -> dict:
    agent = actor["id"]
    local_partner(run, actor, target)
    victim = run.sql("SELECT name,x,y,health FROM agents WHERE run=:run AND id=:id", id=target).fetchone()
    damage = min(10, victim["health"] - 1)
    if damage <= 0:
        raise Rejected("Resident is too injured to take more damage")
    health = victim["health"] - damage
    run.sql("UPDATE agents SET health=:health WHERE run=:run AND id=:id", health=health, id=target)
    witnesses = [
        resident
        for (resident,) in run.sql(
            """SELECT id FROM agents WHERE run=:run AND health>0 AND id NOT IN (:agent,:target)
            AND abs(x-:x)+abs(y-:y)<=:vision AND abs(x-:tx)+abs(y-:ty)<=:vision
            AND (:access OR (x<:mid)=(:x<:mid)) ORDER BY id""",
            agent=agent,
            target=target,
            x=actor["x"],
            y=actor["y"],
            tx=victim["x"],
            ty=victim["y"],
            vision=run.config.rules.vision,
            access=run.config.cross_village_access,
            mid=run.config.width // 2,
        )
    ]
    relate(run, tick, target, agent, -0.30)
    run.remember(tick, target, "injury", f"Resident {agent} ({actor['name']}) injured you.", 9)
    for witness in witnesses:
        relate(run, tick, witness, agent, -0.10)
        run.remember(
            tick,
            witness,
            "witnessed_harm",
            f"You saw resident {agent} ({actor['name']}) injure resident {target} ({victim['name']}).",
            8,
        )
    return {"damage": damage, "health_after": health, "witnesses": witnesses}


def execute(run: Run, tick: int, agent: int, action: Action) -> bool:
    if not run.db.in_transaction:
        raise RuntimeError("Actions require an active engine transaction")
    actor = run.sql("SELECT * FROM agents WHERE run=:run AND id=:id", id=agent).fetchone()
    if actor is None:
        raise ValueError(f"Unknown agent {agent}")
    rules = run.config.rules
    target = None
    cost = rules.action_energy
    details = action.model_dump(exclude={"kind", "target"})
    details["origin"] = (actor["x"], actor["y"])
    run.db.execute("SAVEPOINT intention")
    try:
        if not actor["health"]:
            raise Rejected("Resident has died")
        if actor["adult_tick"] > tick:
            raise Rejected("Dependent children cannot take actions")
        if isinstance(action, Move):
            cost, details["arrived"] = _move(run, actor, action)
        elif isinstance(action, Gather):
            details["quantity"] = _gather(run, tick, actor, action)
        elif isinstance(action, Consume):
            change_stock(run, agent, action.resource, -1)
            reset = -1 if run.config.societal_focus is None else 0
            if action.resource == "food":
                run.sql(
                    "UPDATE agents SET hunger=max(0,hunger-:relief),ticks_without_food=:reset WHERE run=:run AND id=:id",
                    relief=rules.meal_relief,
                    reset=reset,
                    id=agent,
                )
            else:
                run.sql(
                    "UPDATE agents SET thirst=max(0,thirst-:relief),ticks_without_water=:reset WHERE run=:run AND id=:id",
                    relief=rules.drink_relief,
                    reset=reset,
                    id=agent,
                )
            cost = 0
        elif isinstance(action, Simple):
            cost = 0
            if action.kind == "rest":
                gain = rules.rest_energy + rules.shelter_bonus * _structure_exists(run, actor, "shelter")
                run.sql(
                    "UPDATE agents SET energy=min(100,energy+:gain) WHERE run=:run AND id=:id",
                    gain=gain,
                    id=agent,
                )
            elif action.kind in ("claim_shelter", "leave_shelter"):
                housing_action(run, actor, action.kind)
            elif action.kind == "tend_garden":
                tend_garden(run, actor, tick)
                cost = rules.action_energy
        elif isinstance(action, InviteHousemate):
            housing_action(run, actor, action.kind, action)
            target = action.target
            run.remember(
                tick,
                target,
                action.kind,
                f"Resident {agent} invited you to share shelter at ({actor['x']}, {actor['y']}).",
                5,
            )
        elif isinstance(action, Family):
            details.update(family_action(run, tick, actor, action))
            target = action.target
        elif isinstance(action, Harm):
            target = action.target
            details.update(_harm_resident(run, tick, actor, target))
        elif isinstance(action, Craft):
            ingredients = run.config.recipes.get(action.product)
            if not ingredients:
                raise Rejected("Recipe unavailable")
            pay(run, agent, ingredients)
            quantity = 2 if _structure_exists(run, actor, "workshop") else 1
            change_stock(run, agent, action.product, quantity)
            if quantity > 1:
                details["quantity"] = quantity
        elif isinstance(action, (Build, PostJob)):
            materials = run.config.buildings.get(action.structure)
            if not materials or _structure_exists(run, actor, action.structure):
                raise Rejected("Unsupported or existing structure")
            if (
                action.structure == "garden"
                and not run.sql(
                    "SELECT 1 FROM deposits WHERE run=:run AND x=:x AND y=:y AND resource='food'",
                    x=actor["x"],
                    y=actor["y"],
                ).fetchone()
            ):
                raise Rejected("Gardens require a food deposit")
            if (
                action.structure == "well"
                and run.sql(
                    """SELECT 1 FROM deposits WHERE run=:run AND x=:x AND y=:y AND resource='water'""",
                    x=actor["x"],
                    y=actor["y"],
                ).fetchone()
            ):
                raise Rejected("Choose a tile without an existing water source for a well")
            if isinstance(action, PostJob):
                details.update(post_job(run, tick, actor, action))
            else:
                pay(run, agent, materials)
                run.sql(
                    "INSERT INTO structures VALUES(:run,:x,:y,:kind,:agent,:tick)",
                    x=actor["x"],
                    y=actor["y"],
                    kind=action.structure,
                    agent=agent,
                    tick=tick,
                )
                if action.structure == "well":
                    run.sql(
                        """INSERT INTO deposits(run,x,y,resource,stock,capacity,renewal,updated)
                        VALUES(:run,:x,:y,'water',12,24,12,:tick)""",
                        x=actor["x"],
                        y=actor["y"],
                        tick=tick,
                    )
                if run.config.civic_economy:
                    details.update(settle_construction(run, tick, actor, action.structure))
        elif isinstance(action, AcceptJob):
            target, job_details = accept_job(run, tick, actor, action)
            details.update(job_details)
        elif isinstance(action, PostSupplyJob):
            details.update(post_job(run, tick, actor, action))
        elif isinstance(action, DeliverJob):
            target, job_details = deliver_job(run, tick, actor, action)
            details.update(job_details)
        elif isinstance(action, (OrganizeMeeting, ScheduleMeeting, JoinMeeting, SpeakMeeting, LeaveMeeting)):
            details.update(meeting_action(run, tick, actor, action))
        else:
            target = interact(run, tick, actor, action)
        if cost > actor["energy"]:
            raise Rejected("Insufficient energy")
        if cost:
            run.sql("UPDATE agents SET energy=energy-:cost WHERE run=:run AND id=:id", cost=cost, id=agent)
        if run.config.civic_economy and run.config.civic.reputation_penalties:
            if isinstance(action, Harm):
                details.update(
                    penalize_reputation(run, tick, agent, "injury", action.target, INJURY_REPUTATION_COST)
                )
            elif isinstance(action, Reply) and action.kind == "accept_trade":
                details.update(assess_trade_reputation(run, tick, action.proposal))
        if run.config.civic_economy and (
            action.kind in REPUTATION_ACTIONS or isinstance(action, Give) and action.item != "coin"
        ):
            offender = details.get("reputation_agent")
            if agent != offender:
                credit_reputation(run, tick, agent, action.kind)
            if action.kind == "accept_trade" and target is not None and target != offender:
                credit_reputation(run, tick, target, action.kind)
    except Rejected as error:
        run.db.execute("ROLLBACK TO intention")
        run.event(tick, "rejected", agent, intention=action.model_dump(), reason=str(error))
        run.remember(tick, agent, "failure", f"{action.kind}: {error}", 3)
        return False
    finally:
        run.db.execute("RELEASE intention")
    run.event(tick, action.kind, agent, target, **details)
    if action.kind != "wait":
        if target is not None:
            details["partner"] = target
        run.remember(tick, agent, action.kind, f"{action.kind}: {encode(details)}", 2)
    return True


def metabolize(run: Run, tick: int) -> None:
    cfg = run.config
    rules = cfg.rules
    run.sql(
        """UPDATE agents SET hunger=min(100,hunger+:hunger),thirst=min(100,thirst+:thirst)
               WHERE run=:run AND health>0""",
        hunger=rules.hunger_per_tick,
        thirst=rules.thirst_per_tick,
    )
    if cfg.household_economy:
        if tick % cfg.ticks_per_day == 0:
            if cfg.civic_economy:
                provision_children(run, tick)
            for agent in close_day(run, tick):
                _record_death(run, tick, agent)
        return
    if cfg.societal_focus is None:
        grace = rules.deprivation_grace_days * cfg.ticks_per_day
        # Consumption resets a counter before metabolism, so the consuming tick counts as zero.
        run.sql(
            """UPDATE agents SET ticks_without_food=min(:grace,ticks_without_food+1),
                   ticks_without_water=min(:grace,ticks_without_water+1)
               WHERE run=:run AND health>0""",
            grace=grace + 1,
        )
        run.sql(
            """UPDATE agents SET health=min(100,health+:recovery)
               WHERE run=:run AND health BETWEEN 1 AND 99 AND hunger<:threshold AND thirst<:threshold""",
            recovery=rules.health_recovery_per_tick,
            threshold=max(1, rules.harm_threshold // 2),
        )
        deprivation = """((hunger>=:threshold AND ticks_without_food>:grace)
                         OR (thirst>=:threshold AND ticks_without_water>:grace))"""
    else:
        grace = 0
        deprivation = "(hunger>=:threshold OR thirst>=:threshold)"
    changed = run.sql(
        f"""UPDATE agents SET health=max(0,health-:damage) WHERE run=:run AND health>0
            AND {deprivation} RETURNING id,health""",
        grace=grace,
        damage=0 if run.config.societal_focus else rules.deprivation_damage,
        threshold=rules.harm_threshold,
    ).fetchall()
    for row in changed:
        if row["health"] == 0:
            _record_death(run, tick, row["id"])


def _record_death(run: Run, tick: int, agent: int) -> None:
    run.event(tick, "death", agent, cause="deprivation")
    run.sql("UPDATE agents SET plan='[]' WHERE run=:run AND id=:id", id=agent)
    run.sql("DELETE FROM shelter_residents WHERE run=:run AND agent=:id", id=agent)
    run.sql("DELETE FROM family_requests WHERE run=:run AND (sender=:id OR recipient=:id)", id=agent)
    run.sql(
        """UPDATE proposals SET status='expired' WHERE run=:run AND status='open'
            AND (sender=:id OR recipient=:id)""",
        id=agent,
    )
