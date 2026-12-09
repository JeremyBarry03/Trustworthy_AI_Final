"""Turn a resident's existing observations into concrete planning options."""

import math
from collections import Counter
from collections.abc import Iterable

from .actions import (
    AcceptJob,
    Action,
    Build,
    Craft,
    DeliverJob,
    Family,
    Gather,
    JoinMeeting,
    Move,
    PostJob,
    PostSupplyJob,
    Reply,
    ScheduleMeeting,
    Trade,
)
from .config import Config, Structure
from .observation import Observation, TileView


def _missing(stock: dict[str, int], recipe: dict) -> dict:
    return {item: count - stock.get(item, 0) for item, count in recipe.items() if stock.get(item, 0) < count}


def _accept_offer(cfg: Config, view: Observation, needed: set[str]) -> Reply | None:
    reachable = {peer.id for peer in view.neighbors if peer.reachable}
    for offer in view.inbox:
        if offer.kind != "trade" or offer.sender not in reachable or not offer.want or not offer.want_qty:
            continue
        spare = view.inventory.get(offer.want, 0) - (
            offer.want in ("food", "water") or offer.want in cfg.recipes
        )
        if spare >= offer.want_qty and offer.offer in needed:
            return Reply(kind="accept_trade", proposal=offer.id)
    return None


def _coin_bid(view: Observation, item: str) -> int:
    for trade in view.recent_trades:
        (offered, offer), (requested, want) = trade["offered"], trade["received"]
        if (offer, want) == ("coin", item):
            return math.ceil(offered / requested)
        if (offer, want) == (item, "coin"):
            return math.ceil(requested / offered)
    return 1


def _buy_material(cfg: Config, view: Observation, recipe: dict, missing: Iterable[str]) -> Trade | None:
    peers = sorted(view.neighbors, key=lambda peer: (peer.home == view.home, peer.id))
    purchase = None
    for peer in peers:
        if not peer.reachable or peer.dependent or not peer.available_goods:
            continue
        for item in missing:
            if peer.available_goods.get(item, 0) <= (item in ("food", "water")):
                continue
            for good, quantity in view.inventory.items():
                reserve = max(
                    recipe.get(good, 0), 2 if good in ("food", "water") else int(good in cfg.recipes)
                )
                if (
                    good != "coin"
                    and quantity > reserve
                    and (peer.urgent_need == good or not peer.available_goods.get(good))
                ):
                    return Trade.model_validate(
                        {
                            "kind": "propose_trade",
                            "target": peer.id,
                            "offer": good,
                            "offer_qty": 1,
                            "want": item,
                            "want_qty": 1,
                        }
                    )
            if purchase is None and cfg.civic_economy and view.inventory.get("coin"):
                bid = _coin_bid(view, item)
                if bid <= min(100, view.inventory["coin"]):
                    purchase = Trade.model_validate(
                        {
                            "kind": "propose_trade",
                            "target": peer.id,
                            "offer": "coin",
                            "offer_qty": bid,
                            "want": item,
                            "want_qty": 1,
                        }
                    )
    return purchase


def _job_step(cfg: Config, view: Observation, here: TileView) -> Action | None:
    for job in view.jobs:
        if job["sponsor"] == view.agent or job["worker"] not in (None, view.agent):
            continue
        item, structure = job["item"], job["structure"]
        required = {item: job["quantity"]} if item else cfg.buildings.get(structure, {})
        if not required:
            continue
        distance = abs(job["x"] - view.x) + abs(job["y"] - view.y)
        if not cfg.cross_village_access and (job["x"] < cfg.width // 2) != (view.x < cfg.width // 2):
            continue
        missing = _missing(view.inventory, required)
        if job["worker"] is None:
            earliest = view.tick + distance + 1
            if not missing and distance <= cfg.rules.interaction_range and earliest < job["expires_tick"]:
                return AcceptJob(job=job["id"])
            continue
        if missing:
            if item in cfg.recipes and not _missing(view.inventory, cfg.recipes[item]):
                return Craft(product=item)
            for resource in missing:
                if here.resources.get(resource, 0):
                    return Gather.model_validate({"kind": "gather", "resource": resource})
        elif distance == 0:
            if item:
                return DeliverJob(job=job["id"])
            return Build(structure=structure)
        elif view.tick + distance < job["expires_tick"]:
            for tile in view.tiles:
                if (
                    tile.cost
                    and abs(tile.x - view.x) + abs(tile.y - view.y) == 1
                    and abs(tile.x - job["x"]) + abs(tile.y - job["y"]) < distance
                ):
                    return Move(x=tile.x, y=tile.y)
    return None


def _project_options(cfg: Config, view: Observation, here: TileView, nearby: dict[str, int]) -> list[Action]:
    structures = {item for tile in view.tiles for item in tile.structures}
    candidates: list[Structure] = []
    if "water" not in here.resources and not nearby.get("water"):
        candidates.append("well")
    candidates.append("shelter")
    if view.inventory.get("clay") or view.inventory.get("copper") or view.inventory.get("water_jar"):
        candidates.append("workshop")
    if "food" in here.resources and view.inventory.get("iron"):
        candidates.append("garden")

    cash = view.inventory.get("coin", 0)
    # Avoid suggesting a new project while this resident already has work posted.
    can_hire = cfg.civic_economy and cash >= 2 and all(job["sponsor"] != view.agent for job in view.jobs)
    for structure in candidates:
        recipe = cfg.buildings.get(structure)
        if not recipe or structure in structures:
            continue
        if any(
            job["structure"] == structure and (job["x"], job["y"]) == (view.x, view.y) for job in view.jobs
        ):
            continue
        missing = _missing(view.inventory, recipe)
        if not missing:
            return [Build(structure=structure)]
        options: list[Action] = []
        if offer := _accept_offer(cfg, view, set(missing)):
            options.append(offer)
        elif trade := _buy_material(cfg, view, recipe, missing):
            options.append(trade)
        if can_hire and any(
            p.reachable and not p.dependent and not _missing(p.available_goods or {}, recipe)
            for p in view.neighbors
        ):
            options.append(PostJob(structure=structure, reward=min(4, cash)))
        if options:
            return options
        if can_hire and set(recipe) != set(missing):
            for item, count in missing.items():
                quantity = min(3, count)
                in_reach = any(
                    p.reachable and not p.dependent and (p.available_goods or {}).get(item, 0)
                    for p in view.neighbors
                )
                if not in_reach and not here.resources.get(item) and nearby.get(item, 0) >= quantity:
                    return [PostSupplyJob(item=item, quantity=quantity, reward=min(cash, quantity + 1))]
    return []


def _meeting_option(cfg: Config, view: Observation) -> dict | None:
    if not cfg.communication:
        return None
    reach = cfg.rules.interaction_range
    peers = [peer for peer in view.neighbors if peer.reachable and not peer.dependent]
    for meeting in view.meetings:
        if (
            not meeting.start_tick <= view.tick < meeting.end_tick
            or abs(view.x - meeting.x) + abs(view.y - meeting.y) > reach
            or not any(
                peer.id in meeting.attendees and abs(peer.x - meeting.x) + abs(peer.y - meeting.y) <= reach
                for peer in peers
            )
        ):
            continue
        if meeting.joined and not meeting.spoke:
            return {"kind": "speak_meeting", "meeting": meeting.id}
        if not meeting.joined and view.tick + 1 < meeting.end_tick:
            return JoinMeeting(meeting=meeting.id).model_dump()
    if (
        view.hosted_recently
        or len(peers) < 2
        or any(abs(view.x - meeting.x) + abs(view.y - meeting.y) <= reach for meeting in view.meetings)
    ):
        return None
    shared_needs = Counter(peer.urgent_need for peer in peers if peer.urgent_need)
    topic = next(
        (f"Coordinate local {item} supplies" for item, count in shared_needs.items() if count >= 2), None
    )
    if topic is None and any(peer.home != view.home for peer in peers):
        topic = "Arrange a shared market or trade at the pass"
    if topic is None:
        topic = next(
            (
                goal
                for goal in (view.ambition, view.secondary_ambition)
                if goal
                and any(
                    word in goal.casefold()
                    for word in (
                        "village decisions",
                        "cooperate",
                        "together",
                        "project",
                        "market",
                        "conversation",
                    )
                )
            ),
            None,
        )
    if topic is None:
        return None
    decision_gap = cfg.ticks_per_day // cfg.decisions_per_day
    return ScheduleMeeting(
        topic=topic, starts_in=max(3, min(12, decision_gap)), duration=max(6, min(24, 2 * decision_gap))
    ).model_dump()


def _family_option(view: Observation) -> Family | None:
    family = (view.civic or {}).get("family")
    if not family:
        return None
    invitations = family["invitations"]
    if invitations:
        return Family(kind="accept_family", target=invitations[0])
    if family.get("sent_to") is None and family["eligible"]:
        return Family(kind="invite_family", target=family["eligible"][0])
    return None


def opportunities(cfg: Config, view: Observation) -> list[dict]:
    if view.energy <= cfg.rules.action_energy:
        return []
    family = _family_option(view)
    if not cfg.expanded_world:
        return [family.model_dump()] if family else []
    needed = {item for item in ("food", "water") if view.inventory.get(item, 0) < 2}
    if view.rations_due is not None and needed.intersection(view.rations_due):
        if acceptance := _accept_offer(cfg, view, needed):
            return [acceptance.model_dump()]
        short = [item for item in view.rations_due if not view.inventory.get(item)]
        if short:
            if proposal := _buy_material(cfg, view, {}, short):
                return [proposal.model_dump()]
            return []
    here = next(tile for tile in view.tiles if (tile.x, tile.y) == (view.x, view.y))
    options: list[Action] = []
    if cfg.civic_economy and (job_step := _job_step(cfg, view, here)):
        options.append(job_step)
    nearby: dict[str, int] = {}
    for goods in (
        *(t.resources for t in view.tiles if t.cost),
        *(p.available_goods or {} for p in view.neighbors if p.reachable),
    ):
        for item, amount in goods.items():
            nearby[item] = max(nearby.get(item, 0), amount)
    options.extend(_project_options(cfg, view, here, nearby))
    for product, recipe in cfg.recipes.items():
        if not view.inventory.get(product) and not _missing(view.inventory, recipe):
            options.append(Craft(product=product))
            break
    choices = [option.model_dump() for option in options]
    if meeting := _meeting_option(cfg, view):
        choices.append(meeting)
    if family:
        choices.append(family.model_dump())
    return choices
