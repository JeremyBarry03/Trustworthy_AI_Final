"""An explicitly heuristic control condition using the same detached inputs as inference."""

import random
from dataclasses import dataclass
from typing import Literal, Protocol

from .actions import (
    Action,
    Build,
    Communicate,
    Consume,
    Craft,
    Family,
    Gather,
    Give,
    Move,
    Plan,
    Reply,
    Simple,
    Trade,
)
from .config import Config, Natural
from .observation import Observation, TileView


@dataclass(frozen=True)
class Decision:
    plan: Plan
    status: str = "ok"


class Policy(Protocol):
    async def decide(self, view: Observation) -> Decision: ...


class Baseline:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def social_action(self, view: Observation, rng: random.Random) -> Action | None:
        peers = [p.id for p in view.neighbors if p.reachable and not p.dependent]
        family = view.civic.get("family") if view.civic else None
        if family and family["invitations"]:
            return Family(kind="accept_family", target=family["invitations"][0])
        for offer in view.inbox:
            if offer.sender not in peers:
                continue
            if offer.kind == "trade" and offer.want and offer.want_qty:
                kind: Literal["accept_trade", "reject_trade"] = (
                    "accept_trade" if view.inventory.get(offer.want, 0) >= offer.want_qty else "reject_trade"
                )
                return Reply(kind=kind, proposal=offer.id)
            if offer.kind == "agreement":
                return Reply(kind="accept_agreement", proposal=offer.id)
        if not peers:
            return None
        if family and family["eligible"] and not family["sent_to"]:
            return Family(kind="invite_family", target=family["eligible"][0])
        peer = rng.choice(peers)
        if view.civic and view.inventory.get("coin", 0):
            need: Literal["food", "water"] = min(
                ("food", "water"), key=lambda item: view.inventory.get(item, 0)
            )
            if not view.inventory.get(need, 0):
                return Trade(target=peer, offer="coin", offer_qty=1, want=need, want_qty=1)
        here = next(t for t in view.tiles if (t.x, t.y) == (view.x, view.y))
        best: Literal["food", "water"] = (
            "food" if view.inventory.get("food", 0) >= view.inventory.get("water", 0) else "water"
        )
        if not view.inventory.get(best):
            return None
        choice = rng.randrange(6)
        if choice == 0 and self.cfg.communication:
            return Communicate(
                kind="communicate", target=peer, text=f"At ({here.x},{here.y}) I saw {here.resources}."
            )
        if choice == 1 and view.inventory[best] >= 3:
            return Give(target=peer, item=best, quantity=1)
        if choice == 2 and self.cfg.communication:
            return Communicate(
                kind="propose_agreement",
                target=peer,
                text="Shall we share news of local supplies when we meet?",
            )
        if view.civic and choice == 3 and view.inventory[best] >= 3:
            return Trade(target=peer, offer=best, offer_qty=1, want="coin", want_qty=1)
        return Trade(
            target=peer, offer=best, offer_qty=1, want="water" if best == "food" else "food", want_qty=1
        )

    async def decide(self, view: Observation) -> Decision:
        rng = random.Random(f"{self.cfg.seed}:{view.tick}:{view.agent}")
        rules = self.cfg.rules
        social = self.social_action(view, rng)
        stock = dict(view.inventory)
        x, y = view.x, view.y
        hunger, thirst, energy = view.hunger, view.thirst, view.energy
        tiles = {(t.x, t.y): t.model_copy(deep=True) for t in view.tiles}
        actions: list[Action] = []
        built = False
        explored = False
        for slot in range(self.cfg.plan_limit):
            here = tiles[x, y]
            action: Action
            if not self.cfg.household_economy and thirst >= rules.drink_relief and stock.get("water", 0):
                action = Consume(resource="water")
                thirst -= rules.drink_relief
                stock["water"] -= 1
            elif not self.cfg.household_economy and hunger >= rules.meal_relief and stock.get("food", 0):
                action = Consume(resource="food")
                hunger -= rules.meal_relief
                stock["food"] -= 1
            elif energy <= rules.rest_energy:
                action = Simple(kind="rest")
                energy += rules.rest_energy
            elif social and slot == 0:
                action = social
                if isinstance(social, Give):
                    stock[social.item] -= social.quantity
            elif not built and (project := _affordable_project(self.cfg, here, stock)):
                action, ingredients = project
                built = True
                for item, quantity in ingredients.items():
                    stock[item] -= quantity
                if isinstance(action, Craft):
                    stock[action.product] = 2 if "workshop" in here.structures else 1
            else:
                need: Natural | None = None
                if stock.get("water", 0) < 2:
                    need = "water"
                elif stock.get("food", 0) < 2:
                    need = "food"
                choices = [
                    (t.x, t.y) for t in tiles.values() if t.cost and t.resources.get(need or "", 0) > 0
                ]
                if need and choices and (x, y) not in choices:
                    goal = min(choices, key=lambda p: (abs(p[0] - x) + abs(p[1] - y), p))
                    step = _neighbor_toward(tiles, x, y, goal)
                    action = Move(x=step.x, y=step.y) if step else Simple(kind="rest")
                elif need and here.resources.get(need, 0):
                    action = Gather(resource=need)
                elif (
                    not explored and not isinstance(social, Trade) and rng.random() < view.traits["openness"]
                ):
                    neighbors = [t for t in tiles.values() if t.cost and abs(t.x - x) + abs(t.y - y) == 1]
                    step = rng.choice(neighbors) if neighbors else here
                    action = Move(x=step.x, y=step.y)
                    explored = True
                else:
                    resources = [k for k, q in here.resources.items() if q > 0]
                    if resources:
                        chosen = min(resources, key=lambda k: (stock.get(k, 0), rng.random()))
                        action = Gather.model_validate({"kind": "gather", "resource": chosen})
                    else:
                        action = Simple(kind="rest")
            if isinstance(action, Move):
                x, y = action.x, action.y
                energy -= tiles[x, y].cost
            elif isinstance(action, Gather):
                limit = rules.gather_units
                if action.resource == "water" and here.region == "Buryport" and here.terrain == "riverbank":
                    limit += rules.buryport_river_water_bonus
                gained = min(limit, here.resources[action.resource])
                here.resources[action.resource] -= gained
                stock[action.resource] = stock.get(action.resource, 0) + gained
                energy -= rules.action_energy
            actions.append(action)
            hunger += rules.hunger_per_tick
            thirst += rules.thirst_per_tick
        reflection = f"I recall {len(view.memories)} episodes. My current food and water are {view.inventory.get('food', 0)} and {view.inventory.get('water', 0)}."
        return Decision(Plan(actions=actions, reflection=reflection if view.reflect else None))


def _affordable_project(
    cfg: Config, tile: TileView, stock: dict[str, int]
) -> tuple[Craft | Build, dict[Natural, int]] | None:
    for product, ingredients in sorted(cfg.recipes.items()):
        if not stock.get(product) and all(stock.get(item, 0) >= qty for item, qty in ingredients.items()):
            return Craft(product=product), ingredients
    for structure, ingredients in sorted(cfg.buildings.items()):
        if structure in tile.structures or (structure == "garden" and "food" not in tile.resources):
            continue
        if structure == "well" and "water" in tile.resources:
            continue
        if all(stock.get(item, 0) >= qty for item, qty in ingredients.items()):
            return Build(structure=structure), ingredients
    return None


def _neighbor_toward(
    tiles: dict[tuple[int, int], TileView], x: int, y: int, goal: tuple[int, int]
) -> TileView | None:
    candidates = [
        t
        for t in tiles.values()
        if t.cost
        and abs(t.x - x) + abs(t.y - y) == 1
        and abs(t.x - goal[0]) + abs(t.y - goal[1]) < abs(x - goal[0]) + abs(y - goal[1])
    ]
    return min(candidates, key=lambda t: (t.cost, t.x, t.y), default=None)
