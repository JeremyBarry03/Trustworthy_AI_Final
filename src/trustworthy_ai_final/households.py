"""Shelter agreements, tended gardens, and the daily ration cycle."""

import sqlite3

from .actions import InviteHousemate
from .economy import Rejected, change_stock, local_partner, relate
from .persistence import Run
from .world import available

SHARING_TRUST = 0.05
OVERNIGHT_ENERGY = 24
SHELTER_HEALING = 4
GARDEN_RENEWAL = 4


def housing_action(run: Run, actor: sqlite3.Row, kind: str, invite: InviteHousemate | None = None) -> None:
    if not run.config.household_economy:
        raise Rejected("Shelter residency is unavailable in this run")
    agent, x, y = actor["id"], actor["x"], actor["y"]
    if kind == "leave_shelter":
        if not run.sql("DELETE FROM shelter_residents WHERE run=:run AND agent=:agent", agent=agent).rowcount:
            raise Rejected("Resident has no shelter")
        return
    if not run.sql(
        "SELECT 1 FROM structures WHERE run=:run AND x=:x AND y=:y AND kind='shelter'", x=x, y=y
    ).fetchone():
        raise Rejected("Stand on a shelter tile")
    occupants = list(
        run.sql(
            """SELECT s.agent,s.invitee FROM shelter_residents s
        JOIN agents a ON a.run=s.run AND a.id=s.agent
        WHERE s.run=:run AND s.x=:x AND s.y=:y AND a.health>0 ORDER BY s.agent""",
            x=x,
            y=y,
        )
    )
    if invite:
        local_partner(run, actor, invite.target)
        if len(occupants) != 1 or occupants[0]["agent"] != agent:
            raise Rejected("Only the sole resident can invite a housemate")
        mutual = run.sql(
            """SELECT count(*) FROM relationships WHERE run=:run AND trust>=:trust AND
            ((source=:agent AND target=:guest) OR (source=:guest AND target=:agent))""",
            agent=agent,
            guest=invite.target,
            trust=SHARING_TRUST,
        ).fetchone()[0]
        if mutual != 2:
            raise Rejected("Sharing requires mutual trust of at least 0.05")
        run.sql(
            "UPDATE shelter_residents SET invitee=:guest WHERE run=:run AND agent=:agent",
            guest=invite.target,
            agent=agent,
        )
        return
    if any(row["agent"] == agent for row in occupants):
        raise Rejected("Resident already lives here")
    if len(occupants) >= 2 or (occupants and occupants[0]["invitee"] != agent):
        raise Rejected("Shelter is full or requires an invitation")
    run.sql(
        """INSERT INTO shelter_residents VALUES(:run,:agent,:x,:y,NULL)
        ON CONFLICT(run,agent) DO UPDATE SET x=excluded.x,y=excluded.y,invitee=NULL""",
        agent=agent,
        x=x,
        y=y,
    )
    if occupants:
        run.sql(
            "UPDATE shelter_residents SET invitee=NULL WHERE run=:run AND agent=:host",
            host=occupants[0]["agent"],
        )


def tend_garden(run: Run, actor: sqlite3.Row, tick: int) -> None:
    if not run.config.household_economy:
        raise Rejected("Garden tending is unavailable in this run")
    x, y = actor["x"], actor["y"]
    if not run.sql(
        "SELECT 1 FROM structures WHERE run=:run AND x=:x AND y=:y AND kind='garden'", x=x, y=y
    ).fetchone():
        raise Rejected("Stand on a garden tile")
    start, _ = run.config.day_window(tick)
    if run.sql(
        """SELECT 1 FROM events WHERE run=:run AND kind='tend_garden' AND tick>=:start
        AND json_extract(detail,'$.origin[0]')=:x AND json_extract(detail,'$.origin[1]')=:y""",
        start=start,
        x=x,
        y=y,
    ).fetchone():
        raise Rejected("This garden has already been tended today")


def close_day(run: Run, tick: int) -> list[int]:
    """Settle rations, recovery, and garden growth once per simulated day."""
    cfg = run.config
    rules = cfg.rules
    start, _ = cfg.day_window(tick)
    daily = {
        (row[0], row[1])
        for row in run.sql(
            """SELECT actor,json_extract(detail,'$.resource') FROM events
            WHERE run=:run AND kind='consume' AND tick BETWEEN :start AND :tick""",
            start=start,
            tick=tick,
        )
    }
    home_rows = list(
        run.sql("""SELECT s.agent,s.x,s.y FROM shelter_residents s
        JOIN agents a ON a.run=s.run AND a.id=s.agent AND a.x=s.x AND a.y=s.y
        WHERE s.run=:run AND a.health>0 ORDER BY s.agent""")
    )
    sheltered = {row["agent"] for row in home_rows}
    dead = []
    for a in run.sql(
        """SELECT a.* FROM agents a LEFT JOIN families f ON f.run=a.run AND f.child=a.id
        WHERE a.run=:run AND a.health>0 AND (f.born IS NULL OR f.born<:tick) ORDER BY a.id""",
        tick=tick,
    ).fetchall():
        agent = a["id"]
        deficits = {}
        met = []
        for resource, need, gain, relief in (
            ("food", "hunger", rules.hunger_per_tick, rules.meal_relief),
            ("water", "thirst", rules.thirst_per_tick, rules.drink_relief),
        ):
            fed = not gain or (agent, resource) in daily
            if (
                not fed
                and run.sql(
                    """SELECT 1 FROM inventory WHERE run=:run AND agent=:agent
                AND item=:item AND quantity>0""",
                    agent=agent,
                    item=resource,
                ).fetchone()
            ):
                change_stock(run, agent, resource, -1)
                run.sql(
                    f"UPDATE agents SET {need}=max(0,{need}-:relief) WHERE run=:run AND id=:agent",
                    relief=gain * cfg.ticks_per_day + relief,
                    agent=agent,
                )
                run.event(tick, "consume", agent, resource=resource, automatic=True)
                fed = True
            prior = a[f"{resource}_deficit"]
            deficits[resource] = max(0, prior - 1) if fed else prior + 1
            met.append(fed)
        health = a["health"]
        if any(
            not fed and deficit > rules.deprivation_grace_days
            for fed, deficit in zip(met, deficits.values(), strict=True)
        ):
            health = max(0, health - rules.deprivation_damage)
        elif all(met):
            health = min(
                100, health + rules.health_recovery_per_tick + SHELTER_HEALING * (agent in sheltered)
            )
        run.sql(
            """UPDATE agents SET food_deficit=:food,water_deficit=:water,health=:health,
            energy=min(100,energy+:energy) WHERE run=:run AND id=:agent""",
            **deficits,
            health=health,
            energy=OVERNIGHT_ENERGY * (agent in sheltered),
            agent=agent,
        )
        if not health:
            dead.append(agent)
    housemates: dict[tuple[int, int], int] = {}
    for agent, x, y in home_rows:
        if agent in dead:
            continue
        other = housemates.get((x, y))
        if other is None:
            housemates[x, y] = agent
            continue
        for source, target in ((agent, other), (other, agent)):
            relate(run, tick, source, target, cfg.social.conversation_trust)
        run.event(tick, "shared_shelter", agent, other, x=x, y=y)
    for d in run.sql(
        """SELECT d.*,t.village FROM events e JOIN deposits d ON d.run=e.run
        AND d.x=json_extract(e.detail,'$.origin[0]') AND d.y=json_extract(e.detail,'$.origin[1]')
        JOIN tiles t USING(run,x,y) WHERE e.run=:run AND e.kind='tend_garden' AND d.resource='food'
        AND e.tick BETWEEN :start AND :tick ORDER BY e.id""",
        start=start,
        tick=tick,
    ).fetchall():
        stock = available(
            d["stock"], d["capacity"], d["renewal"], d["updated"], tick, d["village"], "food", cfg
        )
        stock = available(stock, d["capacity"], GARDEN_RENEWAL, start - 1, tick, d["village"], "food", cfg)
        run.sql(
            """UPDATE deposits SET stock=:stock,updated=:tick WHERE run=:run AND x=:x AND y=:y
            AND resource='food'""",
            stock=stock,
            tick=tick,
            x=d["x"],
            y=d["y"],
        )
    return dead
