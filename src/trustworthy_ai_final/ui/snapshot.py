"""Read models for a committed tick. Only immutable values cross the worker boundary."""

import json
from collections import defaultdict
from dataclasses import dataclass

from ..analytics import coin_prices, daily_history, market_wealth, village_totals
from ..jobs import job_escrow
from ..networks import Networks
from ..persistence import Run
from ..world import available


@dataclass(frozen=True)
class Tile:
    terrain: str
    village: str
    cost: int
    deposits: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Atlas:
    width: int
    height: int
    tiles: tuple[Tile, ...]
    centers: tuple[tuple[str, int, int], ...]
    access: bool
    capacities: tuple[tuple[str, int], ...]
    meeting_place: tuple[int, int] | None

    @classmethod
    def read(cls, run: Run) -> "Atlas":
        stock: dict[tuple[int, int], list[tuple[str, int]]] = defaultdict(list)
        for x, y, item, capacity in run.sql("SELECT x,y,resource,capacity FROM deposits WHERE run=:run"):
            stock[x, y].append((item, capacity))
        tiles = tuple(
            Tile(terrain, village, cost, tuple(stock.get((x, y), ())))
            for x, y, terrain, village, cost in run.sql(
                "SELECT x,y,terrain,village,cost FROM tiles WHERE run=:run ORDER BY y,x"
            )
        )
        centers = tuple(
            (r[0], r[1], r[2]) for r in run.sql("SELECT name,x,y FROM villages WHERE run=:run ORDER BY name")
        )
        capacities = tuple(
            (r[0], r[1])
            for r in run.sql("""SELECT t.village,sum(d.capacity)
                    FROM tiles t JOIN deposits d USING(run,x,y) WHERE t.run=:run GROUP BY t.village""")
        )
        return cls(
            run.config.width,
            run.config.height,
            tiles,
            centers,
            run.config.cross_village_access,
            capacities,
            (run.config.width // 2, run.config.height // 2) if run.config.shared_geography else None,
        )


@dataclass(frozen=True)
class Snapshot:
    run_id: str
    tick: int
    atlas: Atlas
    payload: bytes
    live_tick: int
    history: bytes


def chart_history(run: Run) -> bytes:
    reports = []
    for day in daily_history(run):
        summary = {
            k: day[k]
            for k in (
                "day",
                "population",
                "production_by_region",
                "cross_village_interactions",
                "llm",
                "villages",
            )
        }
        summary["networks"] = {
            layer: {
                key: metrics[key]
                for key in ("density", "cross_edges", "communities", "village_assortativity")
            }
            for layer, metrics in day["networks"].items()
        }
        reports.append(summary)
    return json.dumps(reports, separators=(",", ":")).encode()


def capture(run: Run, atlas: Atlas, *, source: Run | None = None, history: bytes | None = None) -> Snapshot:
    tick = run.tick

    def rows(query: str, **params: object) -> list[dict]:
        return [dict(r) for r in run.sql(query, **params)]

    agents = rows("""SELECT id,name,home,x,y,health,hunger,thirst,energy,short_goal,long_goal,traits,plan,ambition,secondary_ambition,
                     food_deficit,water_deficit,adult_tick,reputation
                     FROM agents WHERE run=:run ORDER BY id""")
    for agent in agents:
        for field in ("traits", "plan"):
            agent[field] = json.loads(agent[field])
        agent["inventory"] = {}
    by_id = {a["id"]: a for a in agents}
    for home in rows("SELECT agent,x,y FROM shelter_residents WHERE run=:run"):
        by_id[home["agent"]]["shelter"] = [home["x"], home["y"]]
    for resident, item, count in run.sql(
        "SELECT agent,item,quantity FROM inventory WHERE run=:run AND quantity>0"
    ):
        by_id[resident]["inventory"][item] = count
    market_prices = coin_prices(run, tick) if run.config.civic_economy else {}
    if run.config.civic_economy:
        escrow = job_escrow(run)
        for agent in agents:
            agent["job_escrow"] = escrow.get(agent["id"], 0)
            agent["market_wealth"] = market_wealth(agent["inventory"], market_prices) + agent["job_escrow"]
        for family in rows(
            "SELECT child,guardian_a,guardian_b,born FROM families WHERE run=:run ORDER BY born,child"
        ):
            child = family["child"]
            parents = [family["guardian_a"], family["guardian_b"]]
            by_id[child]["parents"] = parents
            by_id[child]["born"] = family["born"]
            for parent in parents:
                by_id[parent].setdefault("children", []).append(child)
    for r in run.sql(
        """SELECT actor,kind,detail,tick FROM events WHERE run=:run AND tick=:tick
                        AND actor IS NOT NULL AND kind!='shared_shelter'
                        AND (kind!='consume' OR coalesce(json_extract(detail,'$.automatic'),0)=0) ORDER BY id""",
        tick=tick,
    ):
        by_id[r["actor"]]["action"] = {"kind": r["kind"], **json.loads(r["detail"])}

    for decision in run.sql(
        """SELECT agent,tick,status,plan FROM (
        SELECT agent,tick,status,plan,row_number() OVER (PARTITION BY agent ORDER BY tick DESC) AS rn
        FROM decisions WHERE run=:run AND tick<=:tick) WHERE rn=1""",
        tick=tick,
    ):
        agent = by_id[decision["agent"]]
        plan = json.loads(decision["plan"])
        if agent.get("action", {}).get("kind") == "wait":
            if decision["status"] != "ok":
                agent["action"]["wait_reason"] = "decision failed: " + decision["status"]
            elif tick - decision["tick"] >= len(plan["actions"]):
                agent["action"]["wait_reason"] = "plan exhausted before next decision"

    def personal(table: str, columns: str, order: str, partition: str, limit: int) -> list[dict]:
        return rows(
            f"""SELECT {columns} FROM (SELECT *,row_number() OVER
                    (PARTITION BY {partition} ORDER BY {order}) AS rn FROM {table} WHERE run=:run)
                    WHERE rn<=:limit ORDER BY tick DESC""",
            limit=limit,
        )

    memories = personal(
        "memories",
        "agent,tick,kind,content",
        "tick DESC,id DESC",
        "agent,kind='reflection'",
        24,
    )
    prices = rows("""SELECT agent,content FROM (
        SELECT agent,content,tick,id,row_number() OVER (PARTITION BY agent ORDER BY tick DESC,id DESC) AS rn
        FROM memories WHERE run=:run AND kind='trade_price') WHERE rn<=5 ORDER BY tick DESC,id DESC""")
    for record in prices:
        by_id[record["agent"]].setdefault("trade_prices", []).append(json.loads(record["content"]))
    knowledge = personal("knowledge", "agent,x,y,tick,observation", "tick DESC,x,y", "agent", 24)
    for record in knowledge:
        record["observation"] = json.loads(record["observation"])
    messages = personal(
        "messages", "id,tick,sender,recipient,text", "tick DESC,id DESC", "sender,recipient", 32
    )
    group_messages = rows("""SELECT meeting,tick,sender,recipient,text FROM (
        SELECT *,row_number() OVER (PARTITION BY sender,recipient ORDER BY tick DESC,meeting DESC) AS rn
        FROM meeting_messages WHERE run=:run) WHERE rn<=32 ORDER BY tick DESC""")
    for message in group_messages:
        message["id"] = (
            f"meeting/{message['meeting']}/{message['tick']}/{message['sender']}/{message['recipient']}"
        )
    messages.extend(group_messages)
    messages.sort(key=lambda item: item["tick"], reverse=True)
    transfers = personal(
        "transfers",
        "tick,sender,recipient,item,quantity,proposal",
        "tick DESC, rowid DESC",
        "sender,recipient",
        32,
    )
    interactions = rows("""SELECT tick,actor,target,kind,detail FROM (
            SELECT *,row_number() OVER (PARTITION BY actor,target ORDER BY tick DESC,id DESC) AS rn
            FROM events WHERE run=:run AND target IS NOT NULL) WHERE rn<=24 ORDER BY tick DESC,id DESC""")
    feed = rows(
        "SELECT tick,actor,target,kind,detail FROM events WHERE run=:run ORDER BY tick DESC,id DESC LIMIT 600"
    )
    incidents = rows(
        """SELECT tick,actor,target,kind,detail FROM events WHERE run=:run AND kind='harm'
        ORDER BY tick DESC,id DESC LIMIT 200"""
    )
    for record in feed + interactions + incidents:
        record["detail"] = json.loads(record["detail"])
    changed: dict[int, dict[str, int]] = defaultdict(dict)
    remaining = dict(atlas.capacities)
    for x, y, item, stock, cap, rate, updated in run.sql(
        """SELECT d.x,d.y,d.resource,d.stock,d.capacity,d.renewal,d.updated FROM deposits d
        WHERE d.run=:run AND (d.stock<d.capacity OR (d.resource='water' AND EXISTS (
            SELECT 1 FROM structures s WHERE s.run=d.run AND s.x=d.x AND s.y=d.y AND s.kind='well'
        )))"""
    ):
        index = y * atlas.width + x
        tile = atlas.tiles[index]
        changed[index][item] = available(stock, cap, rate, updated, tick, tile.village, item, run.config)
        original = dict(tile.deposits).get(item, 0)
        remaining[tile.village] = remaining.get(tile.village, 0) + changed[index][item] - original
    edges = {name: list(graph.edges(data=True)) for name, graph in vars(Networks.from_run(run)).items()}
    recent = rows(
        """SELECT id,tick,sender,recipient FROM messages WHERE run=:run AND tick>:start ORDER BY tick,id""",
        start=tick - run.config.ticks_per_day,
    )
    for message in rows(
        """SELECT meeting,tick,sender,recipient FROM meeting_messages
            WHERE run=:run AND tick>:start ORDER BY tick""",
        start=tick - run.config.ticks_per_day,
    ):
        message["id"] = (
            f"meeting/{message['meeting']}/{message['tick']}/{message['sender']}/{message['recipient']}"
        )
        recent.append(message)
    cfg = run.config
    status = dict(
        run.sql(
            """SELECT status,count(*) FROM decisions WHERE run=:run AND tick=:tick
                           GROUP BY status""",
            tick=tick,
        )
    )
    payload = {
        "agents": agents,
        "edges": edges,
        "messages": messages,
        "recent": recent,
        "transfers": transfers,
        "interactions": interactions,
        "memories": memories,
        "knowledge": knowledge,
        "feed": feed,
        "incidents": incidents,
        "incident_count": run.sql("SELECT count(*) FROM events WHERE run=:run AND kind='harm'").fetchone()[0],
        "deposits": changed,
        "remaining": remaining,
        "structures": rows("SELECT x,y,kind FROM structures WHERE run=:run"),
        "jobs": rows(
            """SELECT id,sponsor,worker,structure,item,quantity,x,y,reward,expires_tick,status FROM jobs
            WHERE run=:run AND status IN ('open','accepted') ORDER BY expires_tick,id"""
        ),
        "completed_jobs": run.sql(
            "SELECT count(*) FROM jobs WHERE run=:run AND status='completed'"
        ).fetchone()[0],
        "meetings": rows(
            """SELECT id,organizer,topic,x,y,start_tick,end_tick FROM meetings
            WHERE run=:run AND end_tick>:tick ORDER BY start_tick,id""",
            tick=tick,
        ),
        "villages": village_totals(run, tick, market_prices),
        "cost": run.sql("SELECT coalesce(sum(estimated_usd),0) FROM usage WHERE run=:run").fetchone()[0],
        "mode": cfg.mode,
        "provider": cfg.llm.provider,
        "model": cfg.llm.model,
        "budget": cfg.llm.budget_usd,
        "seed": cfg.seed,
        "ticks_per_day": cfg.ticks_per_day,
        "days": cfg.days,
        "decisions": status,
    }
    return Snapshot(
        (source or run).id,
        tick,
        atlas,
        json.dumps(payload, separators=(",", ":")).encode(),
        (source or run).tick,
        chart_history(run) if history is None else history,
    )
