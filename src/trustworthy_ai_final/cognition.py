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
from .opportunities import opportunities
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
INSTRUCTIONS = """Play this resident. Return JSON with short_goal, long_goal, actions and optional reflection.
Use kind and the fields below. IDs and quantities are integers.
move(x,y), gather(resource), consume(resource), rest, wait, craft(product), build(structure).
communicate(target,text), give(target,item,quantity), propose_agreement(target,text), accept_agreement(proposal).
propose_trade(target,offer,offer_qty,want,want_qty), accept_trade(proposal), reject_trade(proposal).
organize_meeting(topic,duration), join_meeting(meeting), speak_meeting(meeting,text), leave_meeting(meeting).
schedule_meeting(topic,starts_in,duration) announces a meeting here. Use meetings for group concerns.
Join during its time window, then speak in your own words. Use observed IDs. Move one tile; gather here.
Trades need different items, stock, reach and consent. harm(target) injures and costs trust.
Use observed resources and recipes. Heed recent_failure and plan limits.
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
        context = view.model_dump(exclude={"memories", "reflect", "hosted_recently"}, exclude_none=True)
        if "ambition" in context:
            context["primary_ambition"] = context.pop("ambition")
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
        context["opportunities"] = opportunities(cfg, view)
        context["rules"] = {
            "recipes": cfg.recipes,
            "buildings": cfg.buildings,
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
            for key in (
                "health_recovery_per_tick",
                "deprivation_damage_per_tick",
                "recovery_below",
                "deprivation_grace_days",
                "hunger_gain",
                "thirst_gain",
                "harm_threshold",
            ):
                context["rules"].pop(key, None)
            context["rules"]["daily_survival"] = (
                f"One food and water per day. A missed ration after {cfg.rules.deprivation_grace_days} "
                f"days costs {cfg.rules.deprivation_damage} health. Both rations restore "
                f"{cfg.rules.health_recovery_per_tick} health before shelter bonuses."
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
                "Households: claim_shelter on its tile, leave_shelter, invite_housemate(target), "
                "tend_garden. Invite eligible_guests. Keep each rations_due item in stock for automatic use. "
                "Tend once daily for regrowth.\n"
                if cfg.household_economy
                else ""
            )
            civic = (
                "Trade or give coins. post_job(structure,reward) reserves coins. accept_job(job) near its "
                "site; build there with your materials before expires_tick. Weigh trust. "
                "Consider invite_family(target) when an eligible partner fits your goals. Decide promptly "
                "on family invitations; accept_family(target) names the inviter and has a child. "
                "Both guardians consent and need trust, shelter and spare rations. "
                if cfg.civic_economy
                else ""
            )
            if cfg.civic_economy and cfg.household_economy and cfg.civic.birth_reputation:
                civic += f"Birth earns each guardian {cfg.civic.birth_reputation_points} reputation points. "
            if cfg.civic_economy and cfg.civic.reputation_penalties:
                civic += "Injury and extreme prices cost public reputation. "
            expansion = ""
            if cfg.expanded_world:
                expansion = (
                    "Finish commitments. Barter when both have useful surplus. Answer useful offers in reach. "
                    "Hire for construction or special deliveries. Consider group and economic opportunities. "
                    "Jars improve water yields, sickles food yields, wells add water, workshops double crafts. "
                )
                if cfg.civic_economy:
                    expansion += (
                        "post_supply_job(item,quantity,reward) pays for supplies; accept then deliver_job(job) "
                        "with the goods on site. Use recent trades to price offers. "
                    )
            if cfg.cross_village_access and view.shared_geography:
                expansion += (
                    "Seek scarce goods via the pass. Scheduled meetings need travel before end_tick. "
                )
            if civic:
                civic = civic.rstrip() + "\n"
            return INSTRUCTIONS + housing + civic + (expansion + "\n" if expansion else "") + encode(context)

        prompt = render()
        for key in (
            "known",
            "pending",
            "tiles",
            "neighbors",
            "memories",
            "recent_trades",
            "inbox",
            "meetings",
            "jobs",
        ):
            minimum = 1 if key == "tiles" else 0
            while len(prompt.encode("utf-8")) > cfg.llm.max_input_bytes and len(context[key]) > minimum:
                context[key].pop()
                prompt = render()
        for key in ("shared_geography", "short_goal", "long_goal"):
            if len(prompt.encode("utf-8")) <= cfg.llm.max_input_bytes:
                break
            context.pop(key, None)
            prompt = render()
        while len(prompt.encode("utf-8")) > cfg.llm.max_input_bytes and context["opportunities"]:
            context["opportunities"].pop()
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
