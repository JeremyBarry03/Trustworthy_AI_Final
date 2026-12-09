"""A readable timeline of a run's committed events."""

import json
import sqlite3
from collections import Counter
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import CONDITIONS, VILLAGES
from .persistence import Run


def _line(value: str) -> str:
    return " ".join(value.split())


def _highlight(event: sqlite3.Row, detail: dict, village_boundary: int) -> str | None:
    kind, actor, target = event["kind"], event["actor_name"], event["target_name"]
    origin = tuple(detail.get("origin", ()))
    match kind:
        case "settled":
            return f"{detail['population']} residents settled."
        case "experiment_condition":
            condition = detail["condition"]
            return f"Experiment condition · {CONDITIONS.get(condition, condition)}."
        case "move":
            arrived = detail.get("arrived")
            if origin and arrived and (origin[0] < village_boundary) != (arrived[0] < village_boundary):
                return f"{actor} crossed from {VILLAGES[origin[0] >= village_boundary]} into " + (
                    f"{VILLAGES[arrived[0] >= village_boundary]} at {tuple(arrived)}."
                )
        case "accept_trade":
            if event["offer"] is None:
                return f"{actor} accepted trade #{detail['proposal']} from {target}."
            cross = event["actor_home"] != event["target_home"]
            trade = "purchase" if "coin" in (event["offer"], event["want"]) else "barter"
            scope = f"Cross-village {trade}" if cross else trade.capitalize()
            return (
                f"{scope} · {target} traded {event['offer_qty']} {event['offer']} to {actor} "
                f"for {event['want_qty']} {event['want']}."
            )
        case "give":
            return f"{actor} gave {target} {detail['quantity']} {detail['item']}."
        case "harm":
            count = len(detail["witnesses"])
            return (
                f"{actor} injured {target} at {origin}, costing {detail['damage']} health. "
                f"Witnesses: {count}."
            )
        case "communicate" | "propose_agreement":
            verb = "told" if kind == "communicate" else "proposed an agreement to"
            return f"{actor} {verb} {target} · “{_line(detail['text'])}”"
        case "accept_agreement":
            terms = f" · “{_line(event['terms'])}”" if event["terms"] else ""
            return f"{actor} accepted {target}'s agreement{terms}."
        case "organize_meeting":
            return f"{actor} organized meeting #{detail['meeting']} · “{_line(detail['topic'])}” at {origin}."
        case "schedule_meeting":
            return (
                f"{actor} scheduled meeting #{detail['meeting']} at {origin} for tick {detail['start_tick']} "
                f"· “{_line(detail['topic'])}”"
            )
        case "join_meeting" | "leave_meeting":
            verb = "joined" if kind == "join_meeting" else "left"
            return f"{actor} {verb} meeting #{detail['meeting']}."
        case "speak_meeting":
            return f"{actor} spoke at meeting #{detail['meeting']} · “{_line(detail['text'])}”"
        case "build":
            if "paid_coins" in detail:
                return f"{actor} built a {detail['structure']} at {origin} and earned {detail['paid_coins']} coins."
            return f"{actor} built a {detail['structure']} at {origin}."
        case "post_job":
            return f"{actor} offered {detail['reward']} coins to build a {detail['structure']} at {origin}."
        case "post_supply_job":
            return (
                f"{actor} offered {detail['reward']} coins to deliver "
                f"{detail['quantity']} {detail['item'].replace('_', ' ')} to {origin}."
            )
        case "accept_job":
            work = detail.get("structure") or f"{detail['item'].replace('_', ' ')} delivery"
            return f"{actor} accepted {target}'s {work} job for {detail['reward']} coins."
        case "deliver_job":
            return (
                f"{actor} delivered {detail['quantity']} {detail['item'].replace('_', ' ')} to {target} "
                f"and earned {detail['paid_coins']} coins."
            )
        case "job_refunded":
            return f"{actor} received {detail['reward']} reserved coins back. {detail['reason']}."
        case "craft":
            product = detail["product"].replace("_", " ")
            quantity = detail.get("quantity", 1)
            return f"{actor} crafted {quantity} {product}{'s' if quantity > 1 else ''}."
        case "claim_shelter" | "leave_shelter" | "tend_garden":
            verb = {
                "claim_shelter": "claimed a shelter",
                "leave_shelter": "left their shelter",
                "tend_garden": "tended a garden",
            }[kind]
            location = f" at {origin}" if kind != "leave_shelter" and origin else ""
            return f"{actor} {verb}{location}."
        case "invite_housemate":
            return f"{actor} invited {target} to share their shelter at {origin}."
        case "shared_shelter":
            return f"{actor} and {target} spent the night in their shared shelter."
        case "environmental_shock":
            return f"{detail['village']} {detail['resource']} renewal set to {detail['percent_remaining']}%."
        case "death":
            return f"{actor} died ({detail.get('cause', 'cause unrecorded')})."
        case "birth":
            return f"{actor} was born in {event['actor_home']} and reaches adulthood at tick {detail['adulthood_tick']}."
        case "adulthood":
            return f"{actor} reached adulthood."
    return None


def _items(counts: Counter[str]) -> str:
    return ", ".join(f"{count} {item.replace('_', ' ')}" for item, count in sorted(counts.items())) or "none"


def export_recap(run: Run, path: Path) -> None:
    """Group initial conditions and every recorded day up to the saved tick."""
    tick, cfg = run.tick, run.config
    events = run.sql(
        """SELECT e.tick,e.actor,e.kind,e.detail,a.name AS actor_name,a.home AS actor_home,
        t.name AS target_name,t.home AS target_home,p.offer,p.offer_qty,p.want,p.want_qty,p.terms
        FROM events e LEFT JOIN agents a ON a.run=e.run AND a.id=e.actor
        LEFT JOIN agents t ON t.run=e.run AND t.id=e.target
        LEFT JOIN proposals p ON p.run=e.run AND e.kind IN ('accept_trade','accept_agreement')
            AND p.id=json_extract(e.detail,'$.proposal')
        WHERE e.run=:run AND e.tick<=:tick ORDER BY e.tick,e.id""",
        tick=tick,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            policy = f"LLM ({cfg.llm.model})" if cfg.mode == "llm" else "Baseline"
            output.write(
                f"Simulation recap\nRun {run.id} | {policy} | Seed {cfg.seed} | Through tick {tick}\n"
            )
            output.write("Daily totals cover recorded actions. Selected events are listed in time order.\n")
            if tick == 0:
                output.write("No simulation ticks have been completed.\n")
            for day, records in groupby(events, lambda event: (event["tick"] - 1) // cfg.ticks_per_day + 1):
                title = "Settlement" if day == 0 else f"Day {day}"
                if day and tick < day * cfg.ticks_per_day:
                    title += " (in progress)"
                activity: Counter[str] = Counter()
                harvest: Counter[str] = Counter()
                rations: Counter[str] = Counter()
                highlights = []
                for event in records:
                    kind = event["kind"]
                    activity[kind] += 1
                    detail = json.loads(event["detail"])
                    if kind == "gather":
                        harvest[detail["resource"]] += detail["quantity"]
                    elif kind == "consume":
                        rations[detail["resource"]] += 1
                    if (description := _highlight(event, detail, cfg.width // 2)) is not None:
                        if "reputation_change" in detail:
                            subject = (
                                event["actor_name"]
                                if detail["reputation_agent"] == event["actor"]
                                else event["target_name"]
                            )
                            description += (
                                f" {subject} lost {-detail['reputation_change']} reputation points."
                            )
                            if "priced_item" in detail:
                                description += (
                                    f" Price per unit: {detail['unit_price']:.2g} coins. "
                                    f"Recent median: {detail['market_price']:.2g} coins."
                                )
                        highlights.append(f"  Tick {event['tick']:>5}  {description}\n")
                output.write(f"\n{title}\n{'-' * len(title)}\n")
                if day:
                    output.write(f"Harvest · {_items(harvest)} | Consumed · {_items(rations)}\n")
                    output.write(f"Recorded activity · {_items(activity)}\n")
                output.writelines(highlights)
        temporary.replace(path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
