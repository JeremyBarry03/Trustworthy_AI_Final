import asyncio
from pathlib import Path

from trustworthy_ai_final.cognition import Cognition
from trustworthy_ai_final.config import Config, LLMSettings
from trustworthy_ai_final.llm import Completion, MeteredInference
from trustworthy_ai_final.observation import observe
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation


class FakeModel:
    def __init__(self, text: str = '{"actions":[{"kind":"wait"}]}'):
        self.text = text
        self.calls = 0
        self.active = 0
        self.peak = 0

    async def complete(self, prompt: str) -> Completion:
        self.calls += 1
        self.active += 1
        self.peak = max(self.active, self.peak)
        await asyncio.sleep(0.001)
        self.active -= 1
        return Completion(self.text, 100, 10)


def test_graph_validates_invalid_output_and_records_tokens(run: Run) -> None:
    fake = FakeModel('{"actions":[{"kind":"give","target":2,"item":"iron","quantity":-5}]}')
    policy = Cognition(run.config, MeteredInference(run, fake))
    result = asyncio.run(policy.decide(observe(run, 1, 1)))
    assert result.status == "invalid_response" and result.plan.actions[0].kind == "wait"
    assert tuple(
        run.sql("SELECT input_tokens,output_tokens,estimated_usd FROM usage WHERE run=:run").fetchone()
    ) == (100, 10, 0.000045)


def test_concurrent_reservations_cannot_overspend_and_survive_reopen(tmp_path: Path) -> None:
    path = tmp_path / "budget.sqlite3"
    cfg = Config(
        width=12,
        height=8,
        population_per_village=2,
        llm=LLMSettings(budget_usd=0.0004, max_output_tokens=128, max_concurrency=3),
    )
    fake = FakeModel()
    with database(path) as db:
        run = Run.create(db, cfg)
        inference = MeteredInference(run, fake)

        async def phase() -> list[tuple[str, str]]:
            return await asyncio.gather(*(inference.request(a, 1, "hello") for a in (1, 2, 3, 4)))

        results = asyncio.run(phase())
        assert fake.calls == 1
        assert [s for _, s in results].count("budget_limit") == 3
        run_id = run.id
    with database(path) as db:
        loaded = Run.load(db, run_id)
        inference = MeteredInference(loaded, fake)
        assert asyncio.run(inference.request(1, 1, "hello"))[1] == "interrupted_request"
        assert fake.calls == 1


def test_graph_isolated_parallel_inference_and_zero_call_replay(tmp_path: Path) -> None:
    cfg = Config(
        mode="llm",
        width=12,
        height=8,
        population_per_village=3,
        ticks_per_day=3,
        decisions_per_day=1,
        llm=LLMSettings(max_concurrency=2),
    )
    fake = FakeModel()
    with database(tmp_path / "llm.sqlite3") as db:
        run = Run.create(db, cfg)
        policy = Cognition(cfg, MeteredInference(run, fake))
        asyncio.run(Simulation(run, policy).advance(3))
        assert fake.calls == 6 and fake.peak == 2
        assert asyncio.run(verify_replay(run))
        assert fake.calls == 6


def test_timeout_retries_are_bounded_and_uncertain_cost_is_retained(tmp_path: Path) -> None:
    class Timeout:
        calls = 0

        async def complete(self, prompt: str) -> Completion:
            self.calls += 1
            raise TimeoutError()

    cfg = Config(width=12, height=8, population_per_village=1, llm=LLMSettings(retries=1))
    with database(tmp_path / "timeouts.sqlite3") as db:
        run = Run.create(db, cfg)
        fake = Timeout()
        policy = Cognition(cfg, MeteredInference(run, fake))
        result = asyncio.run(policy.decide(observe(run, 1, 1)))
        assert result.status == "api_failure" and fake.calls == 2
        assert all(
            r[0] > 0 and r[1] is None
            for r in run.sql("SELECT estimated_usd,input_tokens FROM usage WHERE run=:run")
        )


def test_zero_budget_and_oversized_context_skip_transport(tmp_path: Path) -> None:
    cfg = Config(width=12, height=8, population_per_village=1, llm=LLMSettings(budget_usd=0))
    with database(tmp_path / "zero.sqlite3") as db:
        run = Run.create(db, cfg)
        fake = FakeModel()
        client = MeteredInference(run, fake)
        assert asyncio.run(client.request(1, 1, "x" * 10001))[1] == "context_limit"
        assert asyncio.run(client.request(1, 1, "hello"))[1] == "budget_limit"
        assert fake.calls == 0
