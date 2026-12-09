"""Daily flows, end-of-day stocks and cumulative network measures."""

import csv
import json
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

import networkx as nx

from .config import VILLAGES
from .jobs import job_escrow
from .networks import Networks, network_metrics
from .persistence import Run


def gini(values: Sequence[float]) -> float:
    total = sum(values)
    if not total:
        return 0.0
    n = len(values)
    return sum((2 * i - n - 1) * v for i, v in enumerate(sorted(values), 1)) / (n * total)


def coin_prices(run: Run, tick: int, *, minimum_observations: int = 1) -> dict[str, float]:
    """Trailing seven-day median unit prices from completed purchases only."""
    prices: dict[str, list[float]] = defaultdict(list)
    for offer, offer_qty, want, want_qty in run.sql(
        """SELECT p.offer,p.offer_qty,p.want,p.want_qty FROM transfers t
        JOIN proposals p ON p.run=t.run AND p.id=t.proposal
        WHERE t.run=:run AND t.item='coin' AND t.tick>:start AND t.tick<=:tick""",
        start=tick - 7 * run.config.ticks_per_day,
        tick=tick,
    ):
        item, price = (want, offer_qty / want_qty) if offer == "coin" else (offer, want_qty / offer_qty)
        prices[item].append(price)
    for item, quantity, reward in run.sql(
        """SELECT item,quantity,reward FROM jobs WHERE run=:run AND status='completed'
        AND item IS NOT NULL AND closed_tick>:start AND closed_tick<=:tick""",
        start=tick - 7 * run.config.ticks_per_day,
        tick=tick,
    ):
        prices[item].append(reward / quantity)
    return {item: median(samples) for item, samples in prices.items() if len(samples) >= minimum_observations}


def market_wealth(inventory: dict[str, int], prices: dict[str, float]) -> float:
    return inventory.get("coin", 0) + sum(inventory.get(item, 0) * price for item, price in prices.items())


def village_totals(run: Run, tick: int, prices: dict[str, float] | None = None) -> dict:
    """Current living inventories and flows over the trailing simulated day."""
    totals: dict[str, dict] = {
        v: {
            "population": 0,
            "inventory": {},
            "production": 0,
            "consumption": 0,
            "trades": 0,
            "volume": 0,
            "cross_volume": 0,
            "gifts": 0,
            "cooperation": 0,
        }
        for v in VILLAGES
    }
    wealth: dict[str, dict[int, int]] = {v: {} for v in VILLAGES}
    for row in run.sql("""SELECT a.id,a.home,i.item,i.quantity FROM agents a LEFT JOIN inventory i
            ON i.run=a.run AND i.agent=a.id WHERE a.run=:run AND a.health>0"""):
        village = row["home"]
        wealth[village][row["id"]] = wealth[village].get(row["id"], 0) + (
            (row["quantity"] or 0) if row["item"] != "coin" else 0
        )
        if row["item"]:
            stock = totals[village]["inventory"]
            stock[row["item"]] = stock.get(row["item"], 0) + row["quantity"]
    for village, residents in wealth.items():
        totals[village]["population"] = len(residents)
        totals[village]["gini"] = gini(list(residents.values())) if residents else None
    window = {"start": tick - run.config.ticks_per_day, "end": tick}
    for row in run.sql(
        """SELECT a.home,e.kind,e.detail FROM events e JOIN agents a
            ON e.run=a.run AND e.actor=a.id WHERE e.run=:run AND e.tick>:start AND e.tick<=:end
            AND e.kind IN ('gather','consume','give','accept_trade','accept_agreement')""",
        **window,
    ):
        group = totals[row["home"]]
        kind = row["kind"]
        if kind == "gather":
            detail = json.loads(row["detail"])
            region = VILLAGES[int(detail["origin"][0] >= run.config.width // 2)]
            totals[region]["production"] += detail["quantity"]
        elif kind == "consume":
            group["consumption"] += 1
        else:
            group["cooperation"] += 1
            group["gifts"] += kind == "give"
    for r in run.sql(
        """SELECT a.home,count(DISTINCT t.proposal),sum(CASE WHEN t.item!='coin' THEN t.quantity ELSE 0 END),
            sum(CASE WHEN a.home != b.home AND t.item!='coin' THEN t.quantity ELSE 0 END)
            FROM transfers t JOIN agents a ON t.run=a.run AND t.sender=a.id
            JOIN agents b ON t.run=b.run AND t.recipient=b.id WHERE t.run=:run
            AND t.proposal IS NOT NULL AND t.tick>:start AND t.tick<=:end GROUP BY a.home""",
        **window,
    ):
        totals[r[0]].update(trades=r[1], volume=r[2], cross_volume=r[3])
    if run.config.civic_economy:
        _civic_totals(run, tick, totals, coin_prices(run, tick) if prices is None else prices)
    return totals


def _civic_totals(run: Run, tick: int, totals: dict, prices: dict[str, float]) -> None:
    founding = run.config.population_per_village
    escrow = job_escrow(run)
    escrow_by_village: Counter[str] = Counter()
    if escrow:
        for agent, home in run.sql("SELECT id,home FROM agents WHERE run=:run AND health>0"):
            escrow_by_village[home] += escrow.get(agent, 0)
    demography = {
        home: (children, births, founders, reputation)
        for home, children, births, founders, reputation in run.sql(
            """SELECT a.home,sum(a.health>0 AND a.adult_tick>:tick),
            sum(coalesce(f.born>:start AND f.born<=:tick,0)),sum(a.health>0 AND f.child IS NULL),
            avg(CASE WHEN a.health>0 THEN a.reputation END)
            FROM agents a LEFT JOIN families f ON f.run=a.run AND f.child=a.id
            WHERE a.run=:run GROUP BY a.home""",
            tick=tick,
            start=tick - run.config.ticks_per_day,
        )
    }
    balances: dict[str, list[int]] = defaultdict(list)
    for home, cash in run.sql(
        """SELECT a.home,coalesce(i.quantity,0) FROM agents a LEFT JOIN inventory i
        ON i.run=a.run AND i.agent=a.id AND i.item='coin' WHERE a.run=:run AND a.health>0"""
    ):
        balances[home].append(cash)
    sales = dict(
        run.sql(
            """SELECT a.home,sum(p.coins) FROM (
                SELECT sender,quantity AS coins FROM transfers WHERE run=:run AND item='coin'
                AND proposal IS NOT NULL AND tick>:start AND tick<=:tick
                UNION ALL
                SELECT sponsor,reward FROM jobs WHERE run=:run AND status='completed' AND item IS NOT NULL
                AND closed_tick>:start AND closed_tick<=:tick
            ) p JOIN agents a ON a.run=:run AND a.id=p.sender GROUP BY a.home""",
            tick=tick,
            start=tick - run.config.ticks_per_day,
        )
    )
    for home, stats in totals.items():
        children, births, founders, reputation = demography.get(home, (0, 0, 0, None))
        inventory = stats["inventory"]
        stats.update(
            children=children,
            births=births,
            population_change=stats["population"] - founding,
            founder_survival=founders / founding,
            cash=inventory.get("coin", 0),
            market_wealth=market_wealth(inventory, prices) + escrow_by_village[home],
            unpriced_goods=sum(
                qty for item, qty in inventory.items() if item != "coin" and item not in prices
            ),
            cash_gini=gini(balances[home]) if balances[home] else None,
            coin_spending=sales.get(home, 0),
            reputation=reputation,
        )


def village_day(run: Run, tick: int, graphs: Networks, report: dict) -> dict:
    totals = village_totals(run, tick)
    usage = run.sql(
        """SELECT a.home,count(u.agent),coalesce(sum(u.input_tokens),0),
                 coalesce(sum(u.output_tokens),0),coalesce(sum(u.estimated_usd),0)
                 FROM agents a LEFT JOIN usage u ON a.run=u.run AND a.id=u.agent AND u.tick<=:tick
                 WHERE a.run=:run GROUP BY a.home""",
        tick=tick,
    )
    for home, calls, inputs, outputs, usd in usage:
        totals[home]["llm"] = {
            "calls": calls,
            "input_tokens": inputs,
            "output_tokens": outputs,
            "estimated_usd": usd,
        }
    for village, stats in totals.items():
        stats["networks"] = {}
        for layer, graph in vars(graphs).items():
            residents = {i for i, attrs in graph.nodes(data=True) if attrs["village"] == village}
            stats["networks"][layer] = {
                "density": nx.density(graph.subgraph(residents)),
                "cross_edges": sum(s in residents and t not in residents for s, t in graph.edges),
                "communities": sum(
                    not residents.isdisjoint(group) for group in report["networks"][layer]["communities"]
                ),
            }
    return totals


def summarize(run: Run, tick: int, graphs: Networks | None = None) -> dict:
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
        """SELECT count(DISTINCT t.proposal),coalesce(sum(CASE WHEN t.item!='coin' THEN t.quantity ELSE 0 END),0),
              count(DISTINCT CASE WHEN a.home<>b.home THEN t.proposal END) FROM transfers t
              JOIN agents a ON a.run=t.run AND a.id=t.sender JOIN agents b ON b.run=t.run AND b.id=t.recipient
              WHERE t.run=:run AND t.proposal IS NOT NULL AND t.tick>:start AND t.tick<=:tick""",
        start=start,
        tick=tick,
    ).fetchone()
    wealth = [
        r[0]
        for r in run.sql("""SELECT coalesce(sum(i.quantity),0) FROM agents a LEFT JOIN inventory i
             ON a.run=i.run AND a.id=i.agent AND i.item!='coin' WHERE a.run=:run AND a.health>0 GROUP BY a.id""")
    ]
    usage = run.sql(
        """SELECT count(*),coalesce(sum(input_tokens),0),coalesce(sum(output_tokens),0),
        coalesce(sum(estimated_usd),0),count(CASE WHEN input_tokens IS NULL THEN 1 END)
        FROM usage WHERE run=:run AND tick<=:tick""",
        tick=tick,
    ).fetchone()
    graphs = graphs or Networks.from_run(run)
    surviving_founders = run.sql(
        "SELECT count(*) FROM agents WHERE run=:run AND health>0 AND adult_tick=0"
    ).fetchone()[0]
    return {
        "day": tick // run.config.ticks_per_day,
        "tick": tick,
        "population": population,
        "survival_rate": surviving_founders / (2 * run.config.population_per_village),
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
    path.parent.mkdir(parents=True, exist_ok=True)
    queries = {
        "agents": """SELECT id,name,home,x,y,traits,health,hunger,thirst,energy,short_goal,long_goal,
            ambition,secondary_ambition,ticks_without_food,ticks_without_water,adult_tick,reputation
            FROM agents WHERE run=:run ORDER BY id""",
        "inventory": "SELECT agent,item,quantity FROM inventory WHERE run=:run AND quantity>0 ORDER BY agent,item",
        "proposals": "SELECT id,tick,sender,recipient,kind,status,offer,offer_qty,want,want_qty,terms FROM proposals WHERE run=:run ORDER BY id",
        "transfers": "SELECT tick,sender,recipient,item,quantity,proposal FROM transfers WHERE run=:run ORDER BY tick,sender,recipient",
        "messages": "SELECT id,tick,sender,recipient,text FROM messages WHERE run=:run ORDER BY id",
        "meetings": "SELECT id,organizer,topic,x,y,start_tick,end_tick FROM meetings WHERE run=:run ORDER BY start_tick,id",
        "meeting_attendance": "SELECT meeting,agent,joined FROM meeting_attendance WHERE run=:run ORDER BY meeting,agent",
        "jobs": """SELECT id,sponsor,worker,structure,item,quantity,x,y,reward,posted_tick,expires_tick,status,closed_tick
            FROM jobs WHERE run=:run ORDER BY id""",
        "meeting_messages": "SELECT meeting,tick,sender,recipient,text FROM meeting_messages WHERE run=:run ORDER BY tick,meeting,sender,recipient",
        "relationships": "SELECT source,target,trust,interactions,cooperation,last_tick FROM relationships WHERE run=:run ORDER BY source,target",
        "structures": "SELECT x,y,kind,builder,tick FROM structures WHERE run=:run ORDER BY x,y,kind",
        "shelter_residents": "SELECT agent,x,y,invitee FROM shelter_residents WHERE run=:run ORDER BY agent",
        "families": "SELECT child,guardian_a,guardian_b,born FROM families WHERE run=:run ORDER BY child",
        "reputation_credits": "SELECT agent,day,kind,tick,points FROM reputation_credits WHERE run=:run ORDER BY tick,agent,kind",
        "reputation_penalties": """SELECT agent,tick,kind,reference,points FROM reputation_penalties
            WHERE run=:run ORDER BY tick,agent,kind,reference""",
        "daily_metrics": "SELECT tick,report FROM metrics WHERE run=:run ORDER BY tick",
        "village_history": "SELECT tick,report FROM village_history WHERE run=:run ORDER BY tick",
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
            if run.config.civic_economy:
                header["market_prices"] = coin_prices(run, run.tick)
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


def daily_history(run: Run) -> Iterator[dict]:
    for metrics, regional in run.sql("""SELECT m.report,v.report FROM metrics m
            LEFT JOIN village_history v USING(run,tick) WHERE m.run=:run ORDER BY m.tick"""):
        report = json.loads(metrics)
        report["villages"] = json.loads(regional) if regional else {}
        yield report


def export_csv(run: Run, path: Path) -> None:
    """Long-form CSV of scalar daily metrics, including per-village measurements."""

    def leaves(values: dict, prefix: str = "") -> Iterator[tuple[str, float | int | None]]:
        for name, value in values.items():
            key = f"{prefix}.{name}" if prefix else str(name)
            if isinstance(value, dict):
                yield from leaves(value, key)
            elif isinstance(value, (float, int)) or value is None:
                yield key, value
            elif name == "communities":
                yield key + ".count", len(value)

    path.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            out = csv.writer(output)
            out.writerow(("run_id", "day", "tick", "metric", "value"))
            for day in daily_history(run):
                for key, value in leaves(day):
                    out.writerow((run.id, day["day"], day["tick"], key, value))
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
