"""The clock separates immutable decision phases from atomic physical ticks."""

import asyncio
import json
import random
from collections.abc import Callable

from pydantic import TypeAdapter

from .actions import Action, Consume, Plan, Simple
from .analytics import summarize, village_day
from .baseline import Decision, Policy
from .jobs import close_stale_jobs
from .mechanics import execute, metabolize
from .networks import Networks
from .observation import Observation, learn, observe
from .persistence import Run, encode

ACTION = TypeAdapter(Action)
INVALID_PLAN_LIMIT = 5


class Simulation:
    def __init__(self, run: Run, policy: Policy, *, guard_inference: bool = False):
        self.run = run
        self.policy = policy
        self.guard_inference = guard_inference
        self.pause_reason = ""
        self.invalid_streak = 0
        cfg = run.config
        self.phases = {i * cfg.ticks_per_day // cfg.decisions_per_day for i in range(cfg.decisions_per_day)}
        self.priority = list(range(1, 2 * cfg.population_per_village + 1))
        random.Random(cfg.seed).shuffle(self.priority)

    def _decision_agents(self, active: list[int], tick: int) -> list[int]:
        run = self.run
        cfg = run.config
        if cfg.mode != "llm" or not cfg.llm.adaptive_planning:
            return active if (tick - 1) % cfg.ticks_per_day in self.phases else []
        start, _ = cfg.day_window(tick)
        cohort = 2 * cfg.population_per_village
        # Release one round at dawn, then spread the remaining slots across the day.
        released = cohort + (cfg.daily_decision_limit - cohort) * (tick - start) // max(
            1, cfg.ticks_per_day - 1
        )
        previous = run.sql(
            "SELECT count(*) FROM decisions WHERE run=:run AND tick>=:start AND tick<:tick",
            start=start,
            tick=tick,
        ).fetchone()[0]
        candidates = dict(
            run.sql(
                """SELECT a.id,coalesce(max(d.tick),0)
            FROM agents a LEFT JOIN decisions d ON d.run=a.run AND d.agent=a.id AND d.tick<:tick
            WHERE a.run=:run AND a.health>0 AND a.plan='[]' GROUP BY a.id""",
                tick=tick,
            )
        )
        # Preserve rotated priority for ties and prefer residents waiting longest.
        ready = sorted((agent for agent in active if agent in candidates), key=candidates.__getitem__)
        return ready[: max(0, released - previous)]

    def _idle_action(self, agent: int) -> Consume | Simple:
        cfg = self.run.config
        if cfg.mode == "llm" and cfg.llm.survival_fallback and not cfg.household_economy:
            row = self.run.sql(
                """SELECT hunger,thirst,
                EXISTS(SELECT 1 FROM inventory WHERE run=:run AND agent=:agent AND item='food' AND quantity>0),
                EXISTS(SELECT 1 FROM inventory WHERE run=:run AND agent=:agent AND item='water' AND quantity>0)
                FROM agents WHERE run=:run AND id=:agent""",
                agent=agent,
            ).fetchone()
            hunger, thirst, food, water = row
            rules = cfg.rules
            hunger += rules.hunger_per_tick
            thirst += rules.thirst_per_tick
            if water and thirst >= rules.harm_threshold and (not food or thirst >= hunger):
                return Consume(resource="water")
            if food and hunger >= rules.harm_threshold:
                return Consume(resource="food")
        return Simple(kind="wait")

    async def _choose(self, view: Observation, *, skip: bool = False) -> Decision:
        run = self.run
        existing = run.sql(
            "SELECT plan,status FROM decisions WHERE run=:run AND tick=:tick AND agent=:agent",
            tick=view.tick,
            agent=view.agent,
        ).fetchone()
        if existing:
            return Decision(Plan.model_validate_json(existing["plan"]), existing["status"])
        if skip:
            decision = Decision(
                Plan(actions=[Simple(kind="wait")], short_goal=view.short_goal, long_goal=view.long_goal),
                "validation_paused",
            )
        else:
            decision = await self.policy.decide(view)
        if len(decision.plan.actions) > run.config.plan_limit:
            raise ValueError("Policy exceeded configured plan length")
        run.sql(
            "INSERT INTO decisions VALUES(:run,:tick,:agent,:plan,:status)",
            tick=view.tick,
            agent=view.agent,
            plan=decision.plan.model_dump_json(),
            status=decision.status,
        )
        return decision

    async def _decide(self, views: list[Observation]) -> list[Decision]:
        size = self.run.config.llm.max_concurrency if self.guard_inference else max(1, len(views))
        decisions: list[Decision] = []
        for start in range(0, len(views), size):
            requests = [
                asyncio.create_task(self._choose(view, skip=bool(self.pause_reason)))
                for view in views[start : start + size]
            ]
            try:
                batch = await asyncio.gather(*requests)
            except BaseException:
                for request in requests:
                    request.cancel()
                await asyncio.gather(*requests, return_exceptions=True)
                raise
            decisions.extend(batch)
            if self.guard_inference and not self.pause_reason:
                for decision in batch:
                    if decision.status in ("invalid_response", "api_failure"):
                        self.invalid_streak += 1
                    else:
                        self.invalid_streak = 0
                    if self.invalid_streak >= INVALID_PLAN_LIMIT:
                        self.pause_reason = (
                            f"Paused after {INVALID_PLAN_LIMIT} consecutive LLM failures "
                            f"({decision.status.replace('_', ' ')}). See the terminal log for details."
                        )
                        break
        return decisions

    async def step(self) -> dict | None:
        if self.pause_reason:
            self.pause_reason = ""
            self.invalid_streak = 0
        run = self.run
        cfg = run.config
        with run.transaction():
            tick = run.tick + 1
            living = {
                r[0]
                for r in run.sql(
                    "SELECT id FROM agents WHERE run=:run AND health>0 AND adult_tick<=:tick", tick=tick
                )
            }
            priority = self.priority + sorted(living.difference(self.priority))
            offset = (tick - 1) % len(priority)
            order = priority[offset:] + priority[:offset]
            active = [a for a in order if a in living]
            views = [observe(run, a, tick) for a in self._decision_agents(active, tick)]
        # Every view was detached before any policy was invoked.
        decisions = await self._decide(views)
        with run.transaction():
            if run.tick != tick - 1:
                raise RuntimeError("Another writer advanced this simulation")
            shock = cfg.shock
            if shock and tick == 1 + (shock.start_day - 1) * cfg.ticks_per_day:
                run.event(tick, "environmental_shock", **shock.model_dump())
            run.sql(
                """UPDATE proposals SET status='expired' WHERE run=:run AND status='open' AND tick<=:old""",
                old=tick - cfg.rules.proposal_lifetime,
            )
            if cfg.civic_economy:
                close_stale_jobs(run, tick)
                run.sql(
                    "DELETE FROM family_requests WHERE run=:run AND tick<=:old",
                    old=tick - cfg.rules.proposal_lifetime,
                )
                for resident in run.sql(
                    "SELECT id FROM agents WHERE run=:run AND adult_tick=:tick AND health>0 ORDER BY id",
                    tick=tick,
                ):
                    run.event(tick, "adulthood", resident[0])
            for view, decision in zip(views, decisions, strict=True):
                learn(run, view)
                plan = decision.plan
                actions = plan.actions
                if (
                    decision.status != "ok"
                    and cfg.mode == "llm"
                    and (cfg.llm.adaptive_planning or cfg.llm.survival_fallback)
                ):
                    actions = []
                if plan.reflection and view.reflect:
                    run.remember(tick, view.agent, "reflection", plan.reflection, 5)
                run.sql(
                    """UPDATE agents SET plan=:plan,short_goal=:short,long_goal=:long WHERE run=:run AND id=:agent""",
                    plan=encode([a.model_dump() for a in actions]),
                    short=plan.short_goal,
                    long=plan.long_goal,
                    agent=view.agent,
                )
            pending = {
                row["id"]: json.loads(row["plan"])
                for row in run.sql("SELECT id,plan FROM agents WHERE run=:run AND health>0")
            }
            for agent in active:
                actions = pending[agent]
                if actions:
                    action = ACTION.validate_python(actions.pop(0))
                    run.sql(
                        "UPDATE agents SET plan=:plan WHERE run=:run AND id=:agent",
                        plan=encode(actions),
                        agent=agent,
                    )
                else:
                    action = self._idle_action(agent)
                succeeded = execute(run, tick, agent, action)
                if not succeeded and actions and cfg.mode == "llm" and cfg.llm.adaptive_planning:
                    run.sql("UPDATE agents SET plan='[]' WHERE run=:run AND id=:agent", agent=agent)
            metabolize(run, tick)
            run.sql("UPDATE runs SET tick=:tick WHERE id=:run", tick=tick)
            if tick % cfg.ticks_per_day == 0:
                graphs = Networks.from_run(run)
                report = summarize(run, tick, graphs)
                run.sql("INSERT INTO metrics VALUES(:run,:tick,:report)", tick=tick, report=encode(report))
                run.sql(
                    "INSERT INTO village_history VALUES(:run,:tick,:report)",
                    tick=tick,
                    report=encode(village_day(run, tick, graphs, report)),
                )
                return report
        return None

    async def advance(self, ticks: int, on_day: Callable[[dict], None] | None = None) -> None:
        if ticks < 0:
            raise ValueError("Tick count must be nonnegative")
        for _ in range(ticks):
            report = await self.step()
            if report is not None and on_day:
                on_day(report)
            if self.pause_reason:
                break
