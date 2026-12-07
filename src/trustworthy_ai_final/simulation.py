"""The clock separates immutable decision phases from atomic physical ticks."""

import asyncio
import json
import random
from collections.abc import Callable

from pydantic import TypeAdapter

from .actions import Action, Plan, Simple
from .analytics import summarize, village_day
from .baseline import Decision, Policy
from .mechanics import execute, metabolize
from .networks import Networks
from .observation import Observation, learn, observe
from .persistence import Run, encode

ACTION = TypeAdapter(Action)


class Simulation:
    def __init__(self, run: Run, policy: Policy):
        self.run = run
        self.policy = policy
        cfg = run.config
        self.phases = {i * cfg.ticks_per_day // cfg.decisions_per_day for i in range(cfg.decisions_per_day)}
        self.priority = list(range(1, 2 * cfg.population_per_village + 1))
        random.Random(cfg.seed).shuffle(self.priority)

    async def _choose(self, view: Observation) -> Decision:
        run = self.run
        existing = run.sql(
            "SELECT plan,status FROM decisions WHERE run=:run AND tick=:tick AND agent=:agent",
            tick=view.tick,
            agent=view.agent,
        ).fetchone()
        if existing:
            return Decision(Plan.model_validate_json(existing["plan"]), existing["status"])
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

    async def step(self) -> dict | None:
        run = self.run
        cfg = run.config
        with run.transaction():
            tick = run.tick + 1
            offset = (tick - 1) % len(self.priority)
            order = self.priority[offset:] + self.priority[:offset]
            living = {r[0] for r in run.sql("SELECT id FROM agents WHERE run=:run AND health>0")}
            active = [a for a in order if a in living]
            scheduled = (tick - 1) % cfg.ticks_per_day in self.phases
            views = [observe(run, a, tick) for a in active] if scheduled else []
        # Every view was detached before any policy was invoked.
        requests = [asyncio.create_task(self._choose(view)) for view in views]
        try:
            decisions = await asyncio.gather(*requests)
        except BaseException:
            # Drain sibling requests before releasing the writer or reusing the engine.
            for request in requests:
                request.cancel()
            await asyncio.gather(*requests, return_exceptions=True)
            raise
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
            for view, decision in zip(views, decisions, strict=True):
                learn(run, view)
                plan = decision.plan
                if plan.reflection and view.reflect:
                    run.remember(tick, view.agent, "reflection", plan.reflection, 5)
                run.sql(
                    """UPDATE agents SET plan=:plan,short_goal=:short,long_goal=:long WHERE run=:run AND id=:agent""",
                    plan=encode([a.model_dump() for a in plan.actions]),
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
                    action = Simple(kind="wait")
                execute(run, tick, agent, action)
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
