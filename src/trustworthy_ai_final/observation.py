"""Detached personal views. Policies receive only observations and public mechanics."""

import json
import re
import sqlite3
from collections import defaultdict

from pydantic import BaseModel

from .actions import Action
from .civic import family_options
from .economy import holdings
from .households import SHARING_TRUST
from .persistence import Run, encode
from .world import MATERIAL_DEPOSITS, available


class TileView(BaseModel):
    x: int
    y: int
    terrain: str
    cost: int
    region: str
    resources: dict[str, int]
    structures: list[str]


class Peer(BaseModel):
    id: int
    name: str
    home: str
    x: int
    y: int
    reachable: bool
    trust: float
    interactions: int
    urgent_need: str | None = None
    available_goods: dict[str, int] | None = None
    reputation: int | None = None
    dependent: bool | None = None


class Offer(BaseModel):
    id: int
    sender: int
    kind: str
    offer: str | None
    offer_qty: int | None
    want: str | None
    want_qty: int | None
    terms: str | None


class Episode(BaseModel):
    tick: int
    kind: str
    content: str
    importance: int


class Recollection(BaseModel):
    tick: int
    tile: TileView


class SharedGeography(BaseModel):
    villages: dict[str, tuple[int, int]]
    meeting_place: tuple[int, int]
    cross_village_access: bool
    regional_goods: dict[str, list[str]] | None = None


class MeetingView(BaseModel):
    id: int
    organizer: int
    topic: str
    x: int
    y: int
    start_tick: int
    end_tick: int
    joined: bool
    attendees: list[int]
    spoke: bool = False


class Observation(BaseModel):
    tick: int
    agent: int
    name: str
    home: str
    x: int
    y: int
    traits: dict[str, float]
    health: int
    hunger: int
    thirst: int
    energy: int
    inventory: dict[str, int]
    short_goal: str
    long_goal: str
    pending: list[Action]
    tiles: list[TileView]
    neighbors: list[Peer]
    inbox: list[Offer]
    memories: list[Episode]
    known: list[Recollection]
    reflect: bool
    recent_failure: str | None = None
    ambition: str | None = None
    secondary_ambition: str | None = None
    ticks_without_food: int | None = None
    ticks_without_water: int | None = None
    shared_geography: SharedGeography | None = None
    meetings: list[MeetingView] = []
    hosted_recently: bool = False
    jobs: list[dict] = []
    recent_trades: list[dict] = []
    housing: dict | None = None
    ration_deficit: dict[str, int] | None = None
    rations_due: list[str] | None = None
    civic: dict | None = None


def retrieve(episodes: list[Episode], tick: int, query: str, limit: int, day: int) -> list[Episode]:
    words = set(re.findall(r"\w+", query.lower()))

    def score(memory: Episode) -> tuple[float, int]:
        overlap = len(words.intersection(re.findall(r"\w+", memory.content.lower())))
        recency = day / (day + tick - memory.tick)
        return memory.importance + 2 * recency + min(overlap, 4), memory.tick

    return sorted(episodes, key=score, reverse=True)[:limit]


def observe(run: Run, agent: int, tick: int) -> Observation:
    cfg = run.config
    row = run.sql("SELECT * FROM agents WHERE run=:run AND id=:agent", agent=agent).fetchone()
    x, y = row["x"], row["y"]
    bounds = {"x": x, "y": y, "r": cfg.rules.vision}
    region_filter = "" if cfg.cross_village_access else " AND (t.x < :mid) = (:x < :mid)"
    near = (
        """t.run=:run AND t.x BETWEEN :x-:r AND :x+:r AND t.y BETWEEN :y-:r AND :y+:r
              AND abs(t.x-:x)+abs(t.y-:y)<=:r"""
        + region_filter
    )
    bounds["mid"] = cfg.width // 2
    structures = defaultdict(list)
    for building in run.sql(f"SELECT x,y,kind FROM structures t WHERE {near} ORDER BY kind", **bounds):
        structures[(building["x"], building["y"])].append(building["kind"])
    tiles: dict[tuple[int, int], TileView] = {}
    for cell in run.sql(
        f"""SELECT t.*,d.resource,d.stock,d.capacity,d.renewal,d.updated FROM tiles t
                          LEFT JOIN deposits d USING(run,x,y) WHERE {near} ORDER BY t.x,t.y,d.resource""",
        **bounds,
    ):
        point = cell["x"], cell["y"]
        if point not in tiles:
            tiles[point] = TileView(
                x=point[0],
                y=point[1],
                terrain=cell["terrain"],
                cost=cell["cost"],
                region=cell["village"],
                resources={},
                structures=structures[point],
            )
        if cell["resource"]:
            tiles[point].resources[cell["resource"]] = available(
                cell["stock"],
                cell["capacity"],
                cell["renewal"],
                cell["updated"],
                tick,
                cell["village"],
                cell["resource"],
                cfg,
            )
    peer_bounds = {
        **bounds,
        "r": max(cfg.rules.vision, cfg.rules.interaction_range),
        "reach": cfg.rules.interaction_range,
    }
    neighbors = [
        Peer.model_validate(dict(peer))
        for peer in run.sql(
            f"""SELECT t.id,t.name,t.home,t.x,t.y,
        abs(t.x-:x)+abs(t.y-:y)<=:reach AS reachable,coalesce(r.trust,0) AS trust,coalesce(r.interactions,0) AS interactions,
        CASE WHEN :civic THEN t.reputation END AS reputation,CASE WHEN :civic THEN t.adult_tick>:tick END AS dependent
        FROM agents t LEFT JOIN relationships r ON r.run=t.run AND r.source=:agent AND r.target=t.id
        WHERE {near} AND t.id<>:agent AND t.health>0 ORDER BY reachable DESC,t.id""",
            agent=agent,
            civic=cfg.civic_economy,
            tick=tick,
            **peer_bounds,
        )
    ]
    recent_failure = None
    if cfg.mode == "llm":
        visible = {peer.id: peer for peer in neighbors if peer.reachable}
        for peer in visible.values():
            peer.available_goods = {}
        if visible:
            for resident, hunger, thirst, item, quantity in run.sql(
                f"""SELECT t.id,t.hunger,t.thirst,i.item,i.quantity FROM agents t
                LEFT JOIN inventory i ON i.run=t.run AND i.agent=t.id AND i.quantity>0
                WHERE {near} AND t.health>0""",
                **peer_bounds,
            ):
                neighbor = visible.get(resident)
                if neighbor is None:
                    continue
                if item and neighbor.available_goods is not None:
                    neighbor.available_goods[item] = quantity
                if max(hunger, thirst) >= min(cfg.rules.harm_threshold, 70):
                    neighbor.urgent_need = "water" if thirst >= hunger else "food"
        failure = run.sql(
            """SELECT content FROM memories WHERE run=:run AND agent=:agent AND kind='failure'
            AND tick >= coalesce((SELECT max(tick) FROM decisions WHERE run=:run AND agent=:agent AND tick<:now),0)
            ORDER BY tick DESC,id DESC LIMIT 1""",
            agent=agent,
            now=tick,
        ).fetchone()
        if failure:
            recent_failure = failure[0]
    offers = [
        Offer.model_validate(dict(offer))
        for offer in run.sql(
            """SELECT * FROM proposals
        WHERE run=:run AND recipient=:agent AND status='open' AND tick>:old ORDER BY tick DESC,id""",
            agent=agent,
            old=tick - cfg.rules.proposal_lifetime,
        )
    ]
    # Include enduring important episodes as well as recent experiences in the candidate pool.
    candidates = run.sql(
        """SELECT tick,kind,content,importance FROM memories WHERE id IN (
        SELECT id FROM (SELECT id FROM memories WHERE run=:run AND agent=:agent ORDER BY tick DESC,id DESC LIMIT :limit)
        UNION SELECT id FROM (SELECT id FROM memories WHERE run=:run AND agent=:agent
        ORDER BY importance DESC,tick DESC,id DESC LIMIT :limit)) ORDER BY tick DESC,id DESC""",
        agent=agent,
        limit=cfg.memory_limit * 4,
    )
    episodes = [Episode.model_validate(dict(e)) for e in candidates]
    needs = ("food " if row["hunger"] >= 30 else "") + ("water " if row["thirst"] >= 30 else "")
    query = f"{needs} {row['short_goal']} {row['long_goal']}"
    previous = run.sql(
        """SELECT tick,observation FROM knowledge WHERE run=:run AND agent=:agent
        AND abs(x-:x)+abs(y-:y)>:r ORDER BY tick DESC,x,y LIMIT :limit""",
        agent=agent,
        limit=cfg.memory_limit,
        **bounds,
    )
    known = [
        Recollection(tick=k["tick"], tile=TileView.model_validate_json(k["observation"])) for k in previous
    ]
    since = tick - max(1, cfg.ticks_per_day // cfg.decisions_per_day)
    reflect = (tick - 1) % (cfg.reflection_days * cfg.ticks_per_day) == 0 or any(
        e.tick >= since and e.kind != "reflection" and e.importance >= 5 for e in episodes
    )
    geography = None
    if cfg.shared_geography:
        centers = {
            name: (vx, vy)
            for name, vx, vy in run.sql("SELECT name,x,y FROM villages WHERE run=:run ORDER BY name")
        }
        geography = SharedGeography(
            villages=centers,
            meeting_place=(cfg.width // 2, cfg.height // 2),
            cross_village_access=cfg.cross_village_access,
            regional_goods={
                "Buryport": [
                    good
                    for good, capacity in cfg.buryport.model_dump().items()
                    if capacity > getattr(cfg.greylock, good)
                ],
                "Greylock": [
                    good
                    for good, capacity in cfg.greylock.model_dump().items()
                    if capacity > getattr(cfg.buryport, good)
                ],
            }
            if cfg.societal_focus is None
            else None,
        )
        if geography.regional_goods and cfg.expanded_world:
            for village in geography.regional_goods:
                known_materials = {
                    item
                    for (home, _), deposits in MATERIAL_DEPOSITS.items()
                    if home == village
                    for item, _, _ in deposits
                }
                geography.regional_goods[village].extend(sorted(known_materials))
    meetings = []
    if cfg.communication:
        for meeting in run.sql(
            """SELECT m.id,m.organizer,m.topic,m.x,m.y,m.start_tick,m.end_tick,
            EXISTS(SELECT 1 FROM meeting_messages s WHERE s.run=m.run AND s.meeting=m.id
                   AND s.sender=:agent) AS spoke
            FROM meetings m JOIN tiles t USING(run,x,y) WHERE m.run=:run AND m.end_tick>:tick
            AND ((m.start_tick<=:tick AND abs(m.x-:x)+abs(m.y-:y)<=:reach)
                 OR (m.start_tick>:tick AND t.village=:region))
            AND (:access OR (m.x<:mid)=(:x<:mid)) ORDER BY m.start_tick,m.id LIMIT 12""",
            tick=tick,
            x=x,
            y=y,
            reach=cfg.rules.interaction_range,
            access=cfg.cross_village_access,
            mid=cfg.width // 2,
            region=tiles[x, y].region,
            agent=agent,
        ):
            attendees = [
                r[0]
                for r in run.sql(
                    "SELECT agent FROM meeting_attendance WHERE run=:run AND meeting=:meeting ORDER BY agent",
                    meeting=meeting["id"],
                )
            ]
            active_attendees = attendees if meeting["start_tick"] <= tick else []
            meetings.append(
                MeetingView(**dict(meeting), joined=agent in active_attendees, attendees=active_attendees)
            )
    jobs = []
    if cfg.civic_economy:
        jobs = [
            dict(job)
            for job in run.sql(
                """SELECT j.id,j.sponsor,j.worker,j.structure,j.item,j.quantity,j.x,j.y,j.reward,j.expires_tick
                FROM jobs j JOIN tiles t USING(run,x,y)
                JOIN agents s ON s.run=j.run AND s.id=j.sponsor
                WHERE j.run=:run AND j.expires_tick>:tick AND s.health>0
                AND ((j.status='open' AND (t.village=:region OR j.sponsor=:agent)) OR
                     (j.status='accepted' AND :agent IN (j.sponsor,j.worker)))
                ORDER BY j.worker IS NOT :agent,j.sponsor IS NOT :agent,j.expires_tick,j.id LIMIT 8""",
                tick=tick,
                region=tiles[x, y].region,
                agent=agent,
            )
        ]
    rations_due = None
    if cfg.mode == "llm" and cfg.household_economy:
        start, _ = cfg.day_window(tick)
        consumed = {
            item
            for (item,) in run.sql(
                """SELECT json_extract(detail,'$.resource') FROM events WHERE run=:run AND kind='consume'
                AND actor=:agent AND tick>=:start AND tick<:tick""",
                agent=agent,
                start=start,
                tick=tick,
            )
        }
        rations_due = [
            item
            for item, needed in (("food", cfg.rules.hunger_per_tick), ("water", cfg.rules.thirst_per_tick))
            if needed and item not in consumed
        ]
    return Observation(
        tick=tick,
        agent=agent,
        name=row["name"],
        home=row["home"],
        x=x,
        y=y,
        traits=json.loads(row["traits"]),
        health=row["health"],
        hunger=row["hunger"],
        thirst=row["thirst"],
        energy=row["energy"],
        inventory=holdings(run, agent),
        short_goal=row["short_goal"],
        long_goal=row["long_goal"],
        pending=json.loads(row["plan"]),
        tiles=list(tiles.values()),
        neighbors=neighbors,
        inbox=offers,
        memories=retrieve(episodes, tick, query, cfg.memory_limit, cfg.ticks_per_day),
        known=known,
        reflect=reflect,
        recent_failure=recent_failure,
        recent_trades=[
            json.loads(r[0])
            for r in run.sql(
                """SELECT content FROM memories
                WHERE run=:run AND agent=:agent AND kind='trade_price' AND tick<:tick
                ORDER BY tick DESC,id DESC LIMIT 5""",
                agent=agent,
                tick=tick,
            )
        ]
        if cfg.household_economy or cfg.civic_economy
        else [],
        housing=_housing_view(run, agent, x, y, neighbors) if cfg.household_economy else None,
        ration_deficit={"food": row["food_deficit"], "water": row["water_deficit"]}
        if cfg.household_economy
        else None,
        rations_due=rations_due,
        ambition=row["ambition"],
        secondary_ambition=row["secondary_ambition"],
        ticks_without_food=row["ticks_without_food"]
        if cfg.societal_focus is None and not cfg.household_economy
        else None,
        ticks_without_water=row["ticks_without_water"]
        if cfg.societal_focus is None and not cfg.household_economy
        else None,
        shared_geography=geography,
        meetings=meetings,
        hosted_recently=bool(
            run.sql(
                """SELECT 1 FROM meetings WHERE run=:run AND organizer=:agent
                AND start_tick>:cutoff LIMIT 1""",
                agent=agent,
                cutoff=tick - cfg.ticks_per_day,
            ).fetchone()
        )
        if cfg.mode == "llm" and cfg.communication
        else False,
        jobs=jobs,
        civic=_civic_view(run, row, tick, neighbors) if cfg.civic_economy else None,
    )


def _civic_view(run: Run, agent: sqlite3.Row, tick: int, neighbors: list[Peer]) -> dict:
    cfg = run.config
    eligible = [
        p.id for p in neighbors if p.reachable and not p.dependent and p.trust >= cfg.civic.family_trust
    ]
    standing = run.sql(
        """SELECT tick,json_extract(report,:village) FROM village_history
        WHERE run=:run AND tick<:tick ORDER BY tick DESC LIMIT 1""",
        tick=tick,
        village=f"$.{agent['home']}",
    ).fetchone()
    census = None
    if standing and standing[1]:
        recorded = json.loads(standing[1])
        census = {
            key: recorded[key] for key in ("population", "children", "founder_survival", "market_wealth")
        }
        census["tick"] = standing[0]
    return {
        "reputation": agent["reputation"],
        "village_census": census,
        "family": family_options(run, agent, tick, eligible) if cfg.household_economy else None,
        "dependents": [
            row[0]
            for row in run.sql(
                """SELECT child FROM families f JOIN agents a ON a.run=f.run AND a.id=f.child
                WHERE f.run=:run AND (f.guardian_a=:agent OR f.guardian_b=:agent)
                AND a.health>0 AND a.adult_tick>:tick ORDER BY child""",
                agent=agent["id"],
                tick=tick,
            )
        ],
    }


def _housing_view(run: Run, agent: int, x: int, y: int, neighbors: list[Peer]) -> dict:
    home = run.sql(
        "SELECT x,y FROM shelter_residents WHERE run=:run AND agent=:agent", agent=agent
    ).fetchone()
    occupants = [
        r[0]
        for r in run.sql(
            "SELECT agent FROM shelter_residents WHERE run=:run AND x=:x AND y=:y ORDER BY agent", x=x, y=y
        )
    ]
    invites = [
        list(r)
        for r in run.sql(
            "SELECT x,y FROM shelter_residents WHERE run=:run AND invitee=:agent ORDER BY x,y LIMIT 4",
            agent=agent,
        )
    ]
    housing: dict = {
        "home": list(home) if home else None,
        "occupants_here": occupants,
        "invitations": invites,
    }
    if occupants == [agent]:
        trusts_host = {
            row[0]
            for row in run.sql(
                "SELECT source FROM relationships WHERE run=:run AND target=:agent AND trust>=:trust",
                agent=agent,
                trust=SHARING_TRUST,
            )
        }
        housing["eligible_guests"] = [
            peer.id
            for peer in neighbors
            if peer.reachable and peer.trust >= SHARING_TRUST and peer.id in trusts_host
        ][:4]
    return housing


def learn(run: Run, view: Observation) -> None:
    run.many(
        """INSERT INTO knowledge VALUES(:run,:agent,:x,:y,:tick,:observation)
             ON CONFLICT(run,agent,x,y) DO UPDATE SET tick=excluded.tick,observation=excluded.observation""",
        (
            {
                "agent": view.agent,
                "x": t.x,
                "y": t.y,
                "tick": view.tick,
                "observation": encode(t.model_dump()),
            }
            for t in view.tiles
        ),
    )
