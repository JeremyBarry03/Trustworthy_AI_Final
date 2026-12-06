import asyncio
import json
from pathlib import Path

import httpx2
import pytest
from openai import AsyncOpenAI

from trustworthy_ai_final.cli import command, parser
from trustworthy_ai_final.cognition import Cognition
from trustworthy_ai_final.config import Config, LLMSettings
from trustworthy_ai_final.llm import Completion, MeteredInference
from trustworthy_ai_final.observation import observe
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.replay import verify_replay
from trustworthy_ai_final.simulation import Simulation


def test_cli_uses_gemini_key_and_persists_provider_and_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plan = '{"actions":[{"kind":"rest"}]}'

    def respond(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path == "/v1beta/openai/chat/completions"
        assert request.headers["authorization"] == "Bearer fake-gemini-key"
        body = json.loads(request.content)
        assert body["model"] == "gemini-3.1-flash-lite"
        assert body["max_tokens"] == 1200
        assert body["response_format"] == {"type": "json_object"}
        return httpx2.Response(
            200,
            json={
                "id": "gemini_test",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": plan}}
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            },
        )

    def mock_client(**options: object) -> AsyncOpenAI:
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        return AsyncOpenAI(http_client=http, **options)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai-key")
    monkeypatch.setattr("openai.AsyncOpenAI", mock_client)
    config = tmp_path / "test.json"
    config.write_text(
        '{"width":12,"height":8,"population_per_village":1,"ticks_per_day":1,"decisions_per_day":1}',
        encoding="utf-8",
    )
    path = tmp_path / "gemini.sqlite3"
    args = parser().parse_args(["--mode", "llm", "--days", "1", "--db", str(path), "--config", str(config)])
    asyncio.run(command(args))
    assert "LLM provider Gemini | model gemini-3.1-flash-lite" in capsys.readouterr().out
    with database(path) as db:
        run_id = db.execute("SELECT id FROM runs").fetchone()[0]
        run = Run.load(db, run_id)
        assert (run.config.llm.provider, run.config.llm.model) == ("gemini", "gemini-3.1-flash-lite")
        assert [r[0] for r in run.sql("SELECT status FROM decisions WHERE run=:run")] == ["ok", "ok"]
        for row in run.sql("SELECT input_tokens,output_tokens,estimated_usd FROM usage WHERE run=:run"):
            assert tuple(row) == pytest.approx((100, 20, 0.000055))
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        asyncio.run(command(parser().parse_args(["--resume", run_id, "--days", "2", "--db", str(path)])))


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
