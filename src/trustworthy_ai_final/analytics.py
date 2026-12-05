"""Daily flows, end-of-day stocks and cumulative network measures."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from .config import VILLAGES
from .networks import Networks, network_metrics
from .persistence import Run


def gini(values: list[int]) -> float:
    total = sum(values)
    if not total:
        return 0.0
    n = len(values)
    return sum((2 * i - n - 1) * v for i, v in enumerate(sorted(values), 1)) / (n * total)


def summarize(run: Run, tick: int) -> dict:
    start = tick - run.config.ticks_per_day
    population = dict(run.sql("SELECT home,sum(health>0) FROM agents WHERE run=:run GROUP BY home"))
    production: Counter[str] = Counter()
    regional_harvest: dict[str, Counter[str]] = {v: Counter() for v in VILLAGES}
    consumption: Counter[str] = Counter()
    activity: Counter[str] = Counter()
    per_agent: dict[int, Counter[str]] = defaultdict(Counter)
    cross_interactions = 0
    for e in run.sql(
        """SELECT e.actor,e.kind,e.detail,a.home<>b.home AS cross_village FROM events e
        LEFT JOIN agents a ON a.run=e.run AND a.id=e.actor LEFT JOIN agents b ON b.run=e.run AND b.id=e.target
        WHERE e.run=:run AND e.tick>:start AND e.tick<=:tick ORDER BY e.id""",
        start=start,
        tick=tick,
    ):
        kind = e["kind"]
        activity[kind] += 1
        cross_interactions += int(e["cross_village"] or 0)
        if kind == "gather":
            detail = json.loads(e["detail"])
            production[detail["resource"]] += detail["quantity"]
            region = VILLAGES[int(detail["origin"][0] >= run.config.width // 2)]
            regional_harvest[region][detail["resource"]] += detail["quantity"]
            per_agent[e["actor"]][detail["resource"]] += detail["quantity"]
        elif kind == "consume":
            consumption[json.loads(e["detail"])["resource"]] += 1
    specialization = {
        str(a): sum((q / sum(volumes.values())) ** 2 for q in volumes.values())
        for a, volumes in per_agent.items()
    }
    trade = run.sql(
        """SELECT count(DISTINCT t.proposal),coalesce(sum(t.quantity),0),
              count(DISTINCT CASE WHEN a.home<>b.home THEN t.proposal END) FROM transfers t
              JOIN agents a ON a.run=t.run AND a.id=t.sender JOIN agents b ON b.run=t.run AND b.id=t.recipient
              WHERE t.run=:run AND t.proposal IS NOT NULL AND t.tick>:start AND t.tick<=:tick""",
        start=start,
        tick=tick,
    ).fetchone()
    wealth = [
        r[0]
        for r in run.sql("""SELECT coalesce(sum(i.quantity),0) FROM agents a LEFT JOIN inventory i
             ON a.run=i.run AND a.id=i.agent WHERE a.run=:run AND a.health>0 GROUP BY a.id""")
    ]
    usage = run.sql(
        """SELECT count(*),coalesce(sum(input_tokens),0),coalesce(sum(output_tokens),0),
        coalesce(sum(estimated_usd),0),count(CASE WHEN input_tokens IS NULL THEN 1 END)
        FROM usage WHERE run=:run AND tick<=:tick""",
        tick=tick,
    ).fetchone()
    graphs = Networks.from_run(run)
    return {
        "day": tick // run.config.ticks_per_day,
        "tick": tick,
        "population": population,
        "survival_rate": sum(population.values()) / (2 * run.config.population_per_village),
        "deaths": activity["death"],
        "production": dict(production),
        "production_by_region": {v: dict(counts) for v, counts in regional_harvest.items()},
        "consumption": dict(consumption),
        "inventory_gini": gini(wealth),
        "specialization_hhi": specialization,
        "activities": dict(activity),
        "decision_status": dict(
            run.sql(
                """SELECT status,count(*) FROM decisions WHERE run=:run AND tick>:start
                                          AND tick<=:tick GROUP BY status""",
                start=start,
                tick=tick,
            )
        ),
        "trades": trade[0],
        "trade_volume": trade[1],
        "cross_village_trades": trade[2],
        "cross_village_interactions": cross_interactions,
        "gifts": activity["give"],
        "cooperative_events": activity["give"] + activity["accept_trade"] + activity["accept_agreement"],
        "networks": {name: network_metrics(graph) for name, graph in vars(graphs).items()},
        "llm": {
            "calls": usage[0],
            "input_tokens": usage[1],
            "output_tokens": usage[2],
            "estimated_usd": usage[3],
            "unmetered_attempts": usage[4],
        },
    }


def export_results(run: Run, path: Path) -> None:
    """Stream JSON arrays so long runs do not need to fit in memory."""
    from tempfile import NamedTemporaryFile

    path.parent.mkdir(parents=True, exist_ok=True)
    queries = {
        "agents": "SELECT id,name,home,x,y,traits,health,hunger,thirst,energy,short_goal,long_goal FROM agents WHERE run=:run ORDER BY id",
        "inventory": "SELECT agent,item,quantity FROM inventory WHERE run=:run AND quantity>0 ORDER BY agent,item",
        "proposals": "SELECT id,tick,sender,recipient,kind,status,offer,offer_qty,want,want_qty,terms FROM proposals WHERE run=:run ORDER BY id",
        "transfers": "SELECT tick,sender,recipient,item,quantity,proposal FROM transfers WHERE run=:run ORDER BY tick,sender,recipient",
        "messages": "SELECT id,tick,sender,recipient,text FROM messages WHERE run=:run ORDER BY id",
        "relationships": "SELECT source,target,trust,interactions,cooperation,last_tick FROM relationships WHERE run=:run ORDER BY source,target",
        "structures": "SELECT x,y,kind,builder,tick FROM structures WHERE run=:run ORDER BY x,y,kind",
        "daily_metrics": "SELECT tick,report FROM metrics WHERE run=:run ORDER BY tick",
        "events": "SELECT tick,actor,target,kind,detail FROM events WHERE run=:run ORDER BY id",
        "decisions": "SELECT tick,agent,status,plan FROM decisions WHERE run=:run ORDER BY tick,agent",
        "llm_usage": "SELECT tick,agent,attempt,status,input_tokens,output_tokens,estimated_usd FROM usage WHERE run=:run ORDER BY tick,agent,attempt",
    }
    temporary: Path | None = None
    try:
        with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as output:
            temporary = Path(output.name)
            header = {
                "run_id": run.id,
                "completed_ticks": run.tick,
                "config": run.config.model_dump(mode="json"),
            }
            output.write(json.dumps(header)[:-1])
            for name, sql in queries.items():
                output.write(f',"{name}":[')
                for index, row in enumerate(run.sql(sql)):
                    record = dict(row)
                    for key in ("detail", "plan", "report", "traits"):
                        if key in record:
                            record[key] = json.loads(record[key])
                    if index:
                        output.write(",")
                    json.dump(record, output, allow_nan=False)
                output.write("]")
            output.write("}\n")
        temporary.replace(path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
