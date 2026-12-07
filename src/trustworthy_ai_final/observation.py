"""Detached personal views. Policies receive only observations and public mechanics."""

import json
import re
from collections import defaultdict

from pydantic import BaseModel

from .actions import Action
from .economy import holdings
from .persistence import Run, encode
from .world import available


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
        abs(t.x-:x)+abs(t.y-:y)<=:reach AS reachable,coalesce(r.trust,0) AS trust,coalesce(r.interactions,0) AS interactions
        FROM agents t LEFT JOIN relationships r ON r.run=t.run AND r.source=:agent AND r.target=t.id
        WHERE {near} AND t.id<>:agent AND t.health>0 ORDER BY reachable DESC,t.id""",
            agent=agent,
            **peer_bounds,
        )
    ]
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
    )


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
