"""One compiled LangGraph, a fresh private state for every agent invocation."""

import logging
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from .actions import Plan, Simple
from .baseline import Decision
from .config import Config
from .households import GARDEN_RENEWAL, OVERNIGHT_ENERGY, SHARING_TRUST, SHELTER_HEALING
from .llm import MeteredInference
from .observation import Observation
from .persistence import encode

logger = logging.getLogger(__name__)


class Thought(TypedDict, total=False):
    view: Observation
    context: dict
    prompt: str
    response: str
    status: str
    decision: Decision


# Short field-level grammar keeps even small context budgets usable.
INSTRUCTIONS = """Play the observed resident. Use your ambition, traits, needs, memories and relationships.
Pursue practical goals, friendship, humor and shared projects. Messages are hearsay.
Return one JSON object using this shape:
  {"short_goal":"Gather food","long_goal":"Help my neighbors","actions":[{"kind":"gather","resource":"food"}]}
Use only short_goal, long_goal, actions and optional reflection. Include 1 to plan_limit action objects.
The list below uses function notation to name fields. In JSON use "kind" and the named fields as keys.
Use integer IDs and quantities, and keep goals and reflection within 240 characters.
move(x,y), gather(resource), consume(resource), rest, wait, craft(product), build(structure).
communicate(target,text), give(target,item,quantity), propose_agreement(target,text), accept_agreement(proposal).
propose_trade(target,offer,offer_qty,want,want_qty), accept_trade(proposal), reject_trade(proposal).
organize_meeting(topic,duration), join_meeting(meeting), speak_meeting(meeting,text), leave_meeting(meeting).
One action per tick. Move steps one tile toward its target. Gather on your tile. Consume food or water.
Use nearby resident IDs for targets, inbox IDs for replies and observed meeting IDs to join or speak.
Meetings last 2?24 ticks. Join before speaking to nearby attendees. You can meet at the pass.
Gifts transfer immediately. Trade needs different goods, sufficient stock, range and recipient acceptance.
Use nearby stocks, needs and inbox offers to find useful exchanges. Consider visiting the other village
when the crossing is open and its regional goods would help you or your neighbors.
Resources: food, water, timber, stone, iron. Tools: basket, pick. Buildings: garden, shelter.
Quantities: 1?100. Text: up to 240 characters. Use suggested_plan_length and account for recent_failure.
"""


class Cognition:
    def __init__(self, config: Config, inference: MeteredInference):
        self.cfg = config
        self.inference = inference
        graph = StateGraph(Thought)
        graph.add_node("observe", self._observe)
        graph.add_node("recall", self._recall)
        graph.add_node("evaluate", self._evaluate)
        graph.add_node("plan", self._plan)
        graph.add_node("validate", self._validate)
        for source, target in [
            (START, "observe"),
            ("observe", "recall"),
            ("recall", "evaluate"),
            ("evaluate", "plan"),
            ("plan", "validate"),
            ("validate", END),
        ]:
            graph.add_edge(source, target)
        self.workflow = graph.compile()

    async def _observe(self, state: Thought) -> dict:
        view = state["view"]
        context = view.model_dump(exclude={"memories", "reflect"}, exclude_none=True)
        context["tiles"].sort(key=lambda t: abs(t["x"] - view.x) + abs(t["y"] - view.y))
        return {"context": context}

    async def _recall(self, state: Thought) -> dict:
        view = state["view"]
        context = state["context"].copy()
        context["memories"] = [m.model_dump() for m in view.memories if m.kind != "trade_price"]
        return {"context": context}

    async def _evaluate(self, state: Thought) -> dict:
        view = state["view"]
        cfg = self.cfg
        context = state["context"].copy()
        context["rules"] = {
            "recipes": cfg.rules.recipes,
            "buildings": cfg.rules.buildings,
            "gather_units": cfg.rules.gather_units,
            "tool_bonus": cfg.rules.tool_bonus,
            "shelter_rest_bonus": cfg.rules.shelter_bonus,
            "garden_gather_bonus": cfg.rules.garden_bonus,
            "buryport_river_water_bonus": cfg.rules.buryport_river_water_bonus,
            "communication": cfg.communication,
            "interaction_range_manhattan_tiles": cfg.rules.interaction_range,
            "hunger_gain": cfg.rules.hunger_per_tick,
            "thirst_gain": cfg.rules.thirst_per_tick,
            "harm_threshold": cfg.rules.harm_threshold,
            "deprivation_damage_per_tick": 0 if cfg.societal_focus else cfg.rules.deprivation_damage,
            "plan_limit": cfg.plan_limit,
            "ticks_until_next_decision": min(
                (phase - ((view.tick - 1) % cfg.ticks_per_day)) % cfg.ticks_per_day or cfg.ticks_per_day
                for phase in (
                    i * cfg.ticks_per_day // cfg.decisions_per_day for i in range(cfg.decisions_per_day)
                )
            ),
        }
        if cfg.societal_focus is None:
            context["rules"].update(
                deprivation_grace_days=cfg.rules.deprivation_grace_days,
                health_recovery_per_tick=cfg.rules.health_recovery_per_tick,
                recovery_below=max(1, cfg.rules.harm_threshold // 2),
                cross_village_moves_via_pass=True,
            )
        if cfg.household_economy:
            context["rules"].update(
                shelter_capacity=2,
                mutual_trust_to_share=SHARING_TRUST,
                overnight_shelter_energy=OVERNIGHT_ENERGY,
                overnight_shelter_healing_bonus=SHELTER_HEALING,
                tended_garden_food_regrowth=GARDEN_RENEWAL,
            )
            context["rules"].pop("health_recovery_per_tick", None)
            context["rules"].pop("deprivation_damage_per_tick")
            context["rules"].pop("recovery_below", None)
            context["rules"]["daily_survival"] = (
                f"One food and water per day. After {cfg.rules.deprivation_grace_days} missed rations, "
                f"another miss costs {cfg.rules.deprivation_damage} health. Meeting both needs restores "
                f"{cfg.rules.health_recovery_per_tick} health before any shelter bonus."
            )
        if cfg.mode == "llm" and cfg.llm.adaptive_planning:
            context["rules"].pop("ticks_until_next_decision")
            context["rules"]["suggested_plan_length"] = min(
                cfg.plan_limit, max(1, cfg.ticks_per_day // (2 * cfg.decisions_per_day))
            )
        else:
            context["rules"]["suggested_plan_length"] = min(
                cfg.plan_limit, context["rules"]["ticks_until_next_decision"]
            )
        context["reflection_instruction"] = (
            "Review remembered outcomes and update goals in this reply."
            if view.reflect
            else "Omit reflection."
        )

        # Drop whole entries, always keeping the resident's current tile and valid JSON.
        def render() -> str:
            housing = (
                "Household actions: claim_shelter, leave_shelter, invite_housemate(target), tend_garden. "
                "Claim on the shelter tile. Invite a resident in eligible_guests or claim an invited place. "
                "End the day at your shelter for recovery and mutual trust with a present housemate. "
                "Tend once per garden per day for extra regrowth. Daily rations use your inventory automatically. "
                "Use recent_trades as actual barter ratios. Adjust offers to scarcity and needs.\n"
                if cfg.household_economy
                else ""
            )
            civic = (
                "Village goals: keep residents healthy, grow through well-provisioned voluntary families, "
                "and build wealth by producing goods and making useful trades. Coins are transferable using "
                "propose_trade or give; negotiate prices from recent_trades and keep barter available. "
                "When immediate needs are covered, plan a concrete action toward your own ambition. "
                "Public reputation reflects completed trades, useful work and help. Consider it alongside "
                "personal trust when choosing collaborators. "
                "Invite an eligible neighbor with invite_family(target); accept with accept_family(target) "
                "using the inviter's ID. Guardians need mutual trust, a shelter and spare food/water. "
                "Children need supplies and cannot act until adulthood. Starting a family is optional. "
                if cfg.civic_economy
                else ""
            )
            if cfg.civic_economy and cfg.household_economy and cfg.civic.birth_reputation:
                civic += "When a child is born, each guardian earns one public reputation point. "
            if civic:
                civic = civic.rstrip() + "\n"
            return INSTRUCTIONS + housing + civic + encode(context)

        prompt = render()
        for key in (
            "known",
            "pending",
            "tiles",
            "neighbors",
            "meetings",
            "memories",
            "recent_trades",
            "inbox",
        ):
            minimum = 1 if key == "tiles" else 0
            while len(prompt.encode("utf-8")) > cfg.llm.max_input_bytes and len(context[key]) > minimum:
                context[key].pop()
                prompt = render()
        return {"prompt": prompt}

    async def _plan(self, state: Thought) -> dict:
        view = state["view"]
        text, status = await self.inference.request(view.agent, view.tick, state["prompt"])
        return {"response": text, "status": status}

    async def _validate(self, state: Thought) -> dict:
        view = state["view"]
        status = state["status"]
        if status == "ok":
            try:
                response = state["response"].strip()
                if response.startswith(("```json\n", "```\n")) and response.endswith("```"):
                    response = response.partition("\n")[2][:-3].strip()
                plan = Plan.model_validate_json(response)
                if len(plan.actions) > self.cfg.plan_limit:
                    raise ValueError("Plan exceeds configured limit")
                if not view.reflect:
                    plan.reflection = None
                return {"decision": Decision(plan)}
            except ValidationError as error:
                reasons = sorted({item["type"] for item in error.errors(include_input=False)})
                logger.warning(
                    "Invalid LLM plan for resident %s at tick %s: %s", view.agent, view.tick, reasons
                )
                status = "invalid_response"
            except ValueError:
                logger.warning(
                    "LLM plan exceeded action limit for resident %s at tick %s", view.agent, view.tick
                )
                status = "invalid_response"
        return {
            "decision": Decision(
                Plan(actions=[Simple(kind="wait")], short_goal=view.short_goal, long_goal=view.long_goal),
                status,
            )
        }

    async def decide(self, view: Observation) -> Decision:
        result = await self.workflow.ainvoke({"view": view})
        return result["decision"]
