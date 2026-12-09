"""Presentation state shared by the four screens."""

import json
from dataclasses import dataclass, field
from functools import lru_cache

from .snapshot import Snapshot


@lru_cache(maxsize=2)
def _days(history: bytes) -> list[dict]:
    return json.loads(history)


@dataclass
class View:
    frame: Snapshot
    values: dict = field(init=False)
    residents: dict[int, dict] = field(init=False)
    selected: int | None = None
    tab: str = "World"

    def __post_init__(self) -> None:
        self.values = json.loads(self.frame.payload)
        self.values["history"] = _days(self.frame.history)
        self.residents = {a["id"]: a for a in self.values["agents"]}

    @property
    def past(self) -> bool:
        return self.frame.live_tick != self.frame.tick

    def name(self, resident: int | None) -> str:
        if resident is None or resident not in self.residents:
            return "World"
        agent = self.residents[resident]
        return agent["name"] + (" (child)" if agent["adult_tick"] > self.frame.tick else "")


def description(action: dict) -> str:
    kind = action.get("kind", "")
    if kind == "wait" and action.get("wait_reason"):
        return f"wait · {action['wait_reason']}"
    details = {k: v for k, v in action.items() if k not in ("kind", "origin", "intention", "partner")}
    if kind == "gather" and "quantity" in details:
        return f"gathered {details.get('quantity', '')} {details.get('resource', '')}".replace("  ", " ")
    if kind == "move" and "arrived" in details:
        return f"moved to {tuple(details['arrived'])}"
    if kind == "harm" and "damage" in details:
        count = len(details["witnesses"])
        return f"injury · {details['damage']} health lost · {count} witness{'es' if count != 1 else ''}"
    if kind == "accept_trade" and "priced_item" in details:
        item = details["priced_item"].replace("_", " ")
        return f"{item} trade · {details['unit_price']:.2g} coins/unit · market {details['market_price']:.2g}"
    if kind == "build" and "paid_coins" in details:
        return f"built a {details['structure']} for {details['paid_coins']} coins"
    if kind == "schedule_meeting" and "start_tick" in details:
        return f"scheduled meeting T{details['start_tick']} · {details['topic']}"
    if kind == "post_job":
        return f"offered {details['reward']} coins to build a {details['structure']}"
    if kind == "post_supply_job":
        return (
            f"offered {details['reward']} coins for {details['quantity']} {details['item'].replace('_', ' ')}"
        )
    if kind == "deliver_job" and "paid_coins" in details:
        return f"delivered {details['quantity']} {details['item'].replace('_', ' ')} for {details['paid_coins']} coins"
    if kind == "settled":
        return f"{details.get('population')} residents settled"
    if kind == "rejected":
        return f"{action.get('intention', {}).get('kind', 'Action')} rejected · {details.get('reason', '')}"
    return " · ".join([kind.replace("_", " ")] + [f"{k.replace('_', ' ')} {v}" for k, v in details.items()])


def event_text(view: View, event: dict) -> str:
    who = view.name(event["actor"]) if event["actor"] is not None else ""
    target = f" → {view.name(event['target'])}" if event["target"] is not None else ""
    detail = event["detail"]
    text = f"{who}{target}  {description({'kind': event['kind'], **detail})}".strip()
    if "reputation_change" in detail:
        text += f" · {view.name(detail['reputation_agent'])} {detail['reputation_change']:+d} reputation"
    return text


def clock_text(tick: int, ticks_per_day: int) -> str:
    day, phase = divmod(tick, ticks_per_day)
    hours, minutes = divmod(phase * 1440 // ticks_per_day, 60)
    return f"Day {day + 1}   {hours:02}:{minutes:02}"
