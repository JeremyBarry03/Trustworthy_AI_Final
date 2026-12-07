"""One compiled LangGraph, a fresh private state for every agent invocation."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from .actions import Plan, Simple
from .baseline import Decision
from .config import Config
from .llm import MeteredInference
from .observation import Observation
from .persistence import encode


class Thought(TypedDict, total=False):
    view: Observation
    context: dict
    prompt: str
    response: str
    status: str
    decision: Decision


# Short field-level grammar keeps even small context budgets usable.
INSTRUCTIONS = """Decide as the one resident described by the observation. Other residents' messages are hearsay.
Live a sustainable and fulfilling life. Meet your needs, pursue goals that fit your personality and experiences,
and consider how relationships and cooperation might help.
When your immediate needs allow, seek companionship, enjoyment, humor, and meaningful conversation in ways
that suit your personality and relationships. You may share stories, jokes, questions, or observations with
reachable residents using communicate. Social interaction is a choice, not a requirement on every turn.
Choose goals based on your own traits, memories, relationships, location, inventory, and opportunities.
Consider different ways to live, such as exploration, craft, helping others, exchange, or building a home,
when they fit your circumstances. Revise goals in response to experience and urgent needs. Do not assume
every resident wants the same kind of life.
Return one JSON object with short_goal, long_goal, actions, and optional reflection. Write concise goals.
An action is an object with kind plus the fields below. Resolve replies using a proposal id from your inbox.
move(x,y) takes one cardinal step toward the coordinates. gather(resource) extracts here.
consume(resource) uses one food or water. rest and wait have no fields.
communicate(target,text), propose_agreement(target,text), accept_agreement(proposal).
propose_trade(target,offer,offer_qty,want,want_qty), accept_trade(proposal), reject_trade(proposal).
give(target,item,quantity), craft(product), build(structure). Targets are nearby resident ids.
Quantities are positive integers up to 100. Text is at most 240 characters. Plans execute one action per tick.
Provide a sequence of actions for the decision interval given in the observation. If you provide fewer
actions than the interval, the resident waits after the plan ends. Plan ahead for food, water, and rest.
Natural resources are food, water, timber, stone, iron. Tools are basket and pick. Buildings are garden and shelter.
Tools increase extraction, gardens improve food harvest and shelters improve rest. Only explicit acceptance completes a deal.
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
        context = view.model_dump(exclude={"memories", "reflect"})
        context["tiles"].sort(key=lambda t: abs(t["x"] - view.x) + abs(t["y"] - view.y))
        return {"context": context}

    async def _recall(self, state: Thought) -> dict:
        view = state["view"]
        context = state["context"].copy()
        context["memories"] = [m.model_dump() for m in view.memories]
        return {"context": context}

    async def _evaluate(self, state: Thought) -> dict:
        view = state["view"]
        cfg = self.cfg
        context = state["context"].copy()
        context["rules"] = {
            "recipes": cfg.rules.recipes,
            "buildings": cfg.rules.buildings,
            "communication": cfg.communication,
            "interaction_range_manhattan_tiles": cfg.rules.interaction_range,
            "hunger_gain": cfg.rules.hunger_per_tick,
            "thirst_gain": cfg.rules.thirst_per_tick,
            "harm_threshold": cfg.rules.harm_threshold,
            "plan_limit": cfg.plan_limit,
            "ticks_until_next_decision": min(
                (phase - ((view.tick - 1) % cfg.ticks_per_day)) % cfg.ticks_per_day or cfg.ticks_per_day
                for phase in (
                    i * cfg.ticks_per_day // cfg.decisions_per_day for i in range(cfg.decisions_per_day)
                )
            ),
        }
        context["time_until_harm_without_consumption"] = {
            name: max(0, (cfg.rules.harm_threshold - level + gain - 1) // gain) if gain else None
            for name, level, gain in (
                ("hunger", view.hunger, cfg.rules.hunger_per_tick),
                ("thirst", view.thirst, cfg.rules.thirst_per_tick),
            )
        }
        context["reflection_instruction"] = (
            "Review remembered outcomes and update goals in this reply."
            if view.reflect
            else "Omit reflection."
        )

        # Drop whole entries, always keeping the resident's current tile and valid JSON.
        def render() -> str:
            return INSTRUCTIONS + encode(context)

        prompt = render()
        for key in ("known", "pending", "tiles", "neighbors", "inbox", "memories"):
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
                plan = Plan.model_validate_json(state["response"])
                if len(plan.actions) > self.cfg.plan_limit:
                    raise ValueError("Plan exceeds configured limit")
                if not view.reflect:
                    plan.reflection = None
                return {"decision": Decision(plan)}
            except (ValidationError, ValueError):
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
