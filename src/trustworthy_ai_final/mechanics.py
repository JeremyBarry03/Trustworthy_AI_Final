"""Resolve one primitive atomically, then apply the shared biological clock."""

import sqlite3

from .actions import Action, Build, Consume, Craft, Gather, Move, Simple
from .economy import Rejected, change_stock, holdings, interact, pay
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
        """SELECT d.*,t.village FROM deposits d JOIN tiles t USING(run,x,y)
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
    tool = "pick" if action.resource in ("iron", "stone") else "basket"
    limit = rules.gather_units + rules.tool_bonus * bool(holdings(run, actor["id"]).get(tool))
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
        if isinstance(action, Move):
            cost, details["arrived"] = _move(run, actor, action)
        elif isinstance(action, Gather):
            details["quantity"] = _gather(run, tick, actor, action)
        elif isinstance(action, Consume):
            change_stock(run, agent, action.resource, -1)
            if action.resource == "food":
                run.sql(
                    "UPDATE agents SET hunger=max(0,hunger-:relief) WHERE run=:run AND id=:id",
                    relief=rules.meal_relief,
                    id=agent,
                )
            else:
                run.sql(
                    "UPDATE agents SET thirst=max(0,thirst-:relief) WHERE run=:run AND id=:id",
                    relief=rules.drink_relief,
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
        elif isinstance(action, Craft):
            ingredients = rules.recipes.get(action.product)
            if not ingredients:
                raise Rejected("Recipe unavailable")
            pay(run, agent, ingredients)
            change_stock(run, agent, action.product, 1)
        elif isinstance(action, Build):
            materials = rules.buildings.get(action.structure)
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
            pay(run, agent, materials)
            run.sql(
                "INSERT INTO structures VALUES(:run,:x,:y,:kind,:agent,:tick)",
                x=actor["x"],
                y=actor["y"],
                kind=action.structure,
                agent=agent,
                tick=tick,
            )
        else:
            target = interact(run, tick, actor, action)
        if cost > actor["energy"]:
            raise Rejected("Insufficient energy")
        if cost:
            run.sql("UPDATE agents SET energy=energy-:cost WHERE run=:run AND id=:id", cost=cost, id=agent)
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
    rules = run.config.rules
    run.sql(
        """UPDATE agents SET hunger=min(100,hunger+:hunger),thirst=min(100,thirst+:thirst)
               WHERE run=:run AND health>0""",
        hunger=rules.hunger_per_tick,
        thirst=rules.thirst_per_tick,
    )
    changed = run.sql(
        """UPDATE agents SET health=max(0,health-:damage) WHERE run=:run AND health>0
            AND (hunger>=:threshold OR thirst>=:threshold) RETURNING id,health""",
        damage=rules.deprivation_damage,
        threshold=rules.harm_threshold,
    ).fetchall()
    for row in changed:
        if row["health"] == 0:
            agent = row["id"]
            run.event(tick, "death", agent, cause="deprivation")
            run.sql("UPDATE agents SET plan='[]' WHERE run=:run AND id=:id", id=agent)
            run.sql(
                """UPDATE proposals SET status='expired' WHERE run=:run AND status='open'
                    AND (sender=:id OR recipient=:id)""",
                id=agent,
            )
