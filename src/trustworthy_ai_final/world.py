"""Seeded geography, matched village cohorts and lazy integer deposit renewal."""

import random
from typing import TYPE_CHECKING, Literal

from .config import TRAITS, VILLAGES, Config
from .persistence import encode

if TYPE_CHECKING:
    from .persistence import Run

Terrain = Literal["grassland", "farmland", "riverbank", "pines", "ridge", "pass", "cliff"]
FIRST_NAMES = (
    "Ada",
    "Alice",
    "Arthur",
    "Clara",
    "Dylan",
    "Elias",
    "Elliot",
    "Ethan",
    "Felix",
    "Harold",
    "Henry",
    "Iris",
    "Ivy",
    "James",
    "Leah",
    "Mabel",
    "Mara",
    "Nathan",
    "Oliver",
    "Ronan",
    "Rose",
    "Samuel",
    "Theo",
    "Willow",
    "Amelia",
    "Beatrice",
    "Edwin",
    "Freya",
    "Hazel",
    "Rowan",
)
CHILD_NAMES = (
    "Juniper",
    "Leon",
    "Wren",
    "Nora",
    "Silas",
    "Cora",
    "Arlo",
    "Lina",
    "Caleb",
    "Tessa",
    "Bram",
    "Esme",
    "Jasper",
    "Lark",
    "Milo",
    "Daphne",
    "Hugo",
    "Pearl",
    "Robin",
    "Mira",
    "Finley",
    "Vera",
    "Otis",
    "Sylvie",
    "Finn",
    "Lydia",
    "Orin",
    "Thea",
    "Gideon",
    "Luna",
)
TERRAIN_RESOURCES = {
    "grassland": ("food", "timber"),
    "farmland": ("food", "water"),
    "riverbank": ("water", "food", "stone"),
    "pines": ("timber", "food"),
    "ridge": ("iron", "stone"),
    "pass": ("stone", "water"),
    "cliff": (),
}


def terrain_at(x: int, y: int, cfg: Config, rng: random.Random) -> Terrain:
    middle, route = cfg.width // 2, cfg.height // 2
    if x == middle:
        return "pass" if abs(y - route) <= 1 else "cliff"
    if y == route:
        return "riverbank" if x % 4 == 0 else "pass"
    if x < middle and (y + x // 4) % 9 == 0:
        return "riverbank"
    weights = cfg.buryport_terrain if x < middle else cfg.greylock_terrain
    terrain = sorted(weights)
    return rng.choices(terrain, weights=[weights[t] for t in terrain])[0]


AMBITIONS = (
    "Earn the trust to lead a shared project",
    "Become a skilled craftsperson",
    "Build lasting friendships",
    "Connect the villages through trade",
    "Explore and share discoveries",
    "Help neighbors through shortages",
)

FAMILY_AMBITION = "Start a family with a trusted neighbor and keep our children well supplied"
CIVIC_AMBITIONS = (
    "Build up my coin savings",
    "Make close friends",
    "Earn a strong public reputation",
    FAMILY_AMBITION,
    "Build gardens and shelters",
    "Become a skilled craftsperson and supply useful tools",
    "Explore resources and routes",
    "Keep a reserve of food and water",
    "Connect the villages by trading goods that are scarce on the other side",
)


def resident_ambitions(cfg: Config) -> tuple[str, ...]:
    if not (cfg.civic_economy and cfg.civic.distinct_ambitions):
        return AMBITIONS
    if cfg.household_economy:
        return CIVIC_AMBITIONS
    return tuple(goal for goal in CIVIC_AMBITIONS if goal != FAMILY_AMBITION)


def resident_name(cfg: Config, agent: int, *, newborn: bool = False) -> str:
    if not cfg.named_agents:
        return f"Resident {agent:03}"
    names, offset = FIRST_NAMES, agent - 1
    if newborn and cfg.civic.distinct_child_names:
        names, offset = CHILD_NAMES, offset - 2 * cfg.population_per_village
    generation, index = divmod(offset, len(names))
    return names[index] + (f" {generation + 1}" if generation else "")


def populate(run: "Run") -> None:
    cfg = run.config
    rng = random.Random(cfg.seed)
    middle, route = cfg.width // 2, cfg.height // 2
    offset = max(2, cfg.width // 12)
    centers = (middle - offset, middle + offset)
    for village, x in zip(VILLAGES, centers, strict=True):
        run.sql("INSERT INTO villages VALUES(:run,:name,:x,:y)", name=village, x=x, y=route)
    tiles = []
    deposits = []
    for y in range(cfg.height):
        for x in range(cfg.width):
            west = x < middle
            village = VILLAGES[0 if west else 1]
            biome = cfg.buryport if west else cfg.greylock
            terrain = terrain_at(x, y, cfg, rng)
            tiles.append((run.id, x, y, village, terrain, cfg.rules.movement_cost[terrain]))
            for item in TERRAIN_RESOURCES[terrain]:
                cap = getattr(biome, item)
                if cap:
                    capacity = rng.randint(max(1, cap // 2), cap)
                    productivity = cfg.biome_renewal.get(village, cfg.rules.renewal_per_day)
                    renewal = getattr(productivity, item)
                    # Richer deposits replenish faster under the same regional conditions.
                    rate = min(renewal, capacity)
                    deposits.append((run.id, x, y, item, capacity, capacity, rate))
    run.db.executemany("INSERT INTO tiles VALUES(?,?,?,?,?,?)", tiles)
    run.db.executemany(
        "INSERT INTO deposits(run,x,y,resource,stock,capacity,renewal) VALUES(?,?,?,?,?,?,?)", deposits
    )
    cohort = [
        {
            name: round(min(1, max(0, rng.gauss(cfg.personality_mean, cfg.personality_sd))), 3)
            for name in TRAITS
        }
        for _ in range(cfg.population_per_village)
    ]
    choices = resident_ambitions(cfg)
    ambitions = [choices[i % len(choices)] for i in range(cfg.population_per_village)]
    ambition_rng = random.Random(f"{cfg.seed}:ambitions")
    for group, (village, center) in enumerate(zip(VILLAGES, centers, strict=True)):
        rng.shuffle(cohort)
        ambition_rng.shuffle(ambitions)
        for index, traits in enumerate(cohort):
            agent = group * cfg.population_per_village + index + 1
            x, y = center + rng.randint(-1, 1), route + rng.randint(-1, 1)
            run.sql(
                """INSERT INTO agents(run,id,name,home,x,y,traits,short_goal,long_goal,ambition)
                    VALUES(:run,:id,:name,:village,:x,:y,:traits,'Meet immediate needs','Learn how to sustain myself',:ambition)""",
                id=agent,
                name=resident_name(cfg, agent),
                village=village,
                x=x,
                y=y,
                traits=encode(traits),
                ambition=ambitions[index] if cfg.societal_focus is None else None,
            )
            inventory = dict(cfg.starting_inventory)
            if cfg.civic_economy:
                inventory["coin"] = cfg.civic.starting_coins
            run.many(
                "INSERT INTO inventory VALUES(:run,:agent,:item,:qty)",
                ({"agent": agent, "item": i, "qty": q} for i, q in inventory.items() if q),
            )
    run.event(0, "settled", population=cfg.population_per_village * 2)


def available(
    stock: int, capacity: int, renewal: int, updated: int, tick: int, village: str, resource: str, cfg: Config
) -> int:
    if not renewal or stock == capacity:
        return stock
    shock = cfg.shock

    def cumulative(at: int) -> int:
        effective = at * 100
        if shock and shock.village == village and shock.resource == resource:
            after = max(0, at - (shock.start_day - 1) * cfg.ticks_per_day)
            effective -= after * (100 - shock.percent_remaining)
        return effective * renewal // (100 * cfg.ticks_per_day)

    return min(capacity, stock + cumulative(tick) - cumulative(updated))
