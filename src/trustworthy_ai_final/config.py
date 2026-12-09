"""Validated experimental conditions. Each run stores the fully resolved settings."""

import json
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

Village = Literal["Buryport", "Greylock"]
Natural = Literal["food", "water", "timber", "stone", "iron", "clay", "reeds", "copper"]
Tool = Literal["pick", "basket", "water_jar", "sickle"]
Supply = Literal[Natural, Tool]
Item = Literal[Supply, "coin"]
Structure = Literal["shelter", "garden", "well", "workshop"]
NEW_RECIPES: dict[Tool, dict[Natural, int]] = {
    "water_jar": {"clay": 2, "reeds": 1},
    "sickle": {"copper": 2, "reeds": 1},
}
NEW_BUILDINGS: dict[Structure, dict[Natural, int]] = {
    "well": {"stone": 4, "clay": 2},
    "workshop": {"timber": 4, "clay": 3, "copper": 1},
}
Land = Literal["grassland", "farmland", "riverbank", "pines", "ridge"]
Capacity = Annotated[int, Field(ge=0, le=1_000_000)]
LLMProvider = Literal["openai", "gemini", "anthropic"]
LLM_PROVIDER_NAMES: dict[LLMProvider, str] = {"openai": "OpenAI", "gemini": "Gemini", "anthropic": "Claude"}
CLAUDE_HAIKU_MODEL = "claude-haiku-5-5"
CLAUDE_SONNET_MODEL = "claude-sonnet-5-5"
CONDITIONS = {
    "configured": "Configured settings",
    "drought": "Buryport food drought",
    "abundance": "Double food capacity",
    "closed": "Close village crossing",
}
TRAITS = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism")
VILLAGES: tuple[Village, Village] = ("Buryport", "Greylock")
RESIDENT_ID_LIMIT = 1000


class Settings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", validate_default=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class Biome(Settings):
    food: Capacity
    water: Capacity
    timber: Capacity
    stone: Capacity
    iron: Capacity


class Shock(Settings):
    village: Village = "Buryport"
    resource: Natural = "food"
    start_day: PositiveInt = 8
    percent_remaining: int = Field(25, ge=0, le=100)


class Rules(Settings):
    vision: int = Field(2, ge=1, le=6)
    interaction_range: int = Field(3, ge=1, le=6)
    gather_units: PositiveInt = 3
    buryport_river_water_bonus: NonNegativeInt = 3
    tool_bonus: PositiveInt = 2
    action_energy: NonNegativeInt = 1
    rest_energy: PositiveInt = 12
    shelter_bonus: PositiveInt = 8
    garden_bonus: PositiveInt = 2
    hunger_per_tick: NonNegativeInt = 2
    thirst_per_tick: NonNegativeInt = 3
    meal_relief: PositiveInt = 38
    drink_relief: PositiveInt = 48
    harm_threshold: int = Field(90, ge=1, le=100)
    deprivation_damage: PositiveInt = 4
    deprivation_grace_days: PositiveInt = 7
    health_recovery_per_tick: PositiveInt = 2
    renewal_per_day: Biome = Biome(food=8, water=12, timber=2, stone=0, iron=0)
    recipes: dict[Tool, dict[Natural, PositiveInt]] = {
        "pick": {"timber": 1, "iron": 2},
        "basket": {"timber": 2},
    }
    buildings: dict[Structure, dict[Natural, PositiveInt]] = {
        "shelter": {"timber": 3, "stone": 2},
        "garden": {"stone": 2, "iron": 1},
    }
    movement_cost: dict[
        Literal["grassland", "farmland", "riverbank", "pines", "ridge", "pass", "cliff"], NonNegativeInt
    ] = {"grassland": 1, "farmland": 1, "riverbank": 2, "pines": 2, "ridge": 3, "pass": 1, "cliff": 0}
    proposal_lifetime: PositiveInt = 24

    @model_validator(mode="after")
    def validate_tables(self) -> Self:
        if set(self.movement_cost) != {
            "grassland",
            "farmland",
            "riverbank",
            "pines",
            "ridge",
            "pass",
            "cliff",
        }:
            raise ValueError("movement_cost must cover all terrain types")
        if not self.movement_cost["pass"]:
            raise ValueError("the mountain pass must be traversable")
        if self.movement_cost["cliff"] or any(not n for t, n in self.movement_cost.items() if t != "cliff"):
            raise ValueError("cliff must cost zero and all other terrains must have positive costs")
        if any(not recipe for recipe in [*self.recipes.values(), *self.buildings.values()]):
            raise ValueError("crafting and construction require ingredients")
        return self


class SocialRules(Settings):
    gift_trust: float = Field(0.1, ge=0, le=1)
    consent_trust: float = Field(0.05, ge=0, le=1)
    conversation_trust: float = Field(0.02, ge=0, le=1)


class CivicRules(Settings):
    starting_coins: Capacity = 12
    distinct_child_names: bool = True
    distinct_ambitions: bool = True
    expanded_ambitions: bool = True
    birth_reputation: bool = True
    birth_reputation_points: PositiveInt = 3
    reputation_penalties: bool = True
    childhood_days: PositiveInt = 7
    family_rations_per_guardian: PositiveInt = 2
    family_trust: float = Field(0.05, ge=0, le=1)


class LLMSettings(Settings):
    adaptive_planning: bool = True
    survival_fallback: bool = True
    provider: LLMProvider = "openai"
    model: str = Field("gpt-5-mini", min_length=1)
    max_concurrency: int = Field(4, ge=1, le=64)
    timeout_seconds: float = Field(45, gt=0)
    retries: int = Field(1, ge=0, le=3)
    input_usd_per_million: float = Field(0.25, gt=0)
    output_usd_per_million: float = Field(2, gt=0)
    budget_usd: float | None = Field(None, ge=0)
    max_input_bytes: int = Field(10000, ge=4096, le=100000)
    max_output_tokens: int = Field(1200, ge=64, le=8000)

    @model_validator(mode="before")
    @classmethod
    def apply_provider_defaults(cls, values: object) -> object:
        if isinstance(values, dict) and values.get("provider") == "anthropic":
            model = values.get("model", CLAUDE_HAIKU_MODEL)
            input_price, output_price = (0.10, 0.50) if model == CLAUDE_HAIKU_MODEL else (2.0, 10.0)
            return {
                "model": model,
                "input_usd_per_million": input_price,
                "output_usd_per_million": output_price,
                **values,
            }
        if isinstance(values, dict) and values.get("provider") == "gemini":
            return {
                "model": "gemini-3.1-flash-lite",
                "input_usd_per_million": 0.25,
                "output_usd_per_million": 1.50,
                **values,
            }
        return values


class Config(Settings):
    seed: int = 42
    named_agents: bool = True
    mode: Literal["baseline", "llm"] = "baseline"
    days: PositiveInt = 3
    width: int = Field(64, ge=12, le=256)
    height: int = Field(64, ge=8, le=256)
    population_per_village: int = Field(15, ge=1, le=250)
    ticks_per_day: int = Field(24, ge=1, le=240)
    decisions_per_day: PositiveInt = 3
    plan_limit: int = Field(8, ge=1, le=16)
    memory_limit: int = Field(6, ge=1, le=32)
    reflection_days: PositiveInt = 2
    communication: bool = True
    cross_village_access: bool = True
    shared_geography: bool = True
    household_economy: bool = True
    civic_economy: bool = True
    expanded_world: bool = True
    # Boolean values identify historical checkpoints using the two former survival rules.
    societal_focus: bool | None = Field(None, repr=False)
    starting_inventory: dict[Item, Capacity] = {"food": 3, "water": 3, "timber": 1}
    personality_mean: float = Field(0.5, ge=0, le=1)
    personality_sd: float = Field(0.2, ge=0, le=1)
    buryport: Biome = Biome(food=32, water=40, timber=6, stone=1, iron=0)
    greylock: Biome = Biome(food=4, water=6, timber=30, stone=24, iron=20)
    biome_renewal: dict[Village, Biome] = {}
    buryport_terrain: dict[Land, PositiveInt] = {"farmland": 5, "grassland": 4, "pines": 2, "ridge": 1}
    greylock_terrain: dict[Land, PositiveInt] = {"pines": 6, "ridge": 5, "riverbank": 2, "grassland": 1}
    rules: Rules = Rules()
    social: SocialRules = SocialRules()
    civic: CivicRules = CivicRules()
    llm: LLMSettings = LLMSettings()
    shock: Shock | None = None

    def day_window(self, tick: int) -> tuple[int, int]:
        """Return the inclusive tick bounds for an action tick."""
        start = ((tick - 1) // self.ticks_per_day) * self.ticks_per_day + 1
        return start, start + self.ticks_per_day - 1

    @property
    def daily_decision_limit(self) -> int:
        return 2 * self.population_per_village * self.decisions_per_day

    @property
    def recipes(self) -> dict[Tool, dict[Natural, int]]:
        return (NEW_RECIPES if self.expanded_world else {}) | self.rules.recipes

    @property
    def buildings(self) -> dict[Structure, dict[Natural, int]]:
        return (NEW_BUILDINGS if self.expanded_world else {}) | self.rules.buildings

    @model_validator(mode="after")
    def check_clock(self) -> Self:
        if not self.buryport_terrain or not self.greylock_terrain:
            raise ValueError("Each village needs at least one weighted land terrain")
        if self.decisions_per_day > self.ticks_per_day:
            raise ValueError("decisions_per_day cannot exceed ticks_per_day")
        if "coin" in self.starting_inventory:
            raise ValueError("Set civic.starting_coins to configure the starting coin supply")
        return self

    def with_condition(self, condition: str) -> Self:
        """Resolve a new experiment before the seeded world is generated."""
        if condition == "configured":
            return self
        if condition == "drought":
            return self.model_copy(update={"shock": Shock(start_day=1)})
        if condition == "closed":
            return self.model_copy(update={"cross_village_access": False})
        if condition == "abundance":
            regions = {}
            for name, biome in (("buryport", self.buryport), ("greylock", self.greylock)):
                regions[name] = Biome.model_validate({**biome.model_dump(), "food": biome.food * 2})
            return self.model_copy(update=regions)
        raise ValueError(f"Unknown environmental condition {condition!r}")

    @classmethod
    def read(cls, path: Path | None, **overrides: object) -> Self:
        fields = json.loads(path.read_text(encoding="utf-8")) if path else {}
        if not isinstance(fields, dict):
            return cls.model_validate(fields)
        fields.update({k: v for k, v in overrides.items() if v is not None})
        return cls.model_validate(fields)
