import asyncio
import json
from pathlib import Path

import anthropic
import httpx2
import pytest
from openai import AsyncOpenAI

from trustworthy_ai_final.actions import Consume
from trustworthy_ai_final.cli import command, parser, writer
from trustworthy_ai_final.cognition import Cognition
from trustworthy_ai_final.config import Config, LLMSettings
from trustworthy_ai_final.llm import Completion, MeteredInference
from trustworthy_ai_final.mechanics import execute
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
        schema = body["response_format"]["json_schema"]["schema"]
        assert schema["$defs"]["Move"]["required"] == ["kind", "x", "y"]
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
    options = ["--days", "1", "--db", str(path), "--config", str(config)]
    with pytest.raises(ValueError, match="Multiple LLM keys.*--llm-provider"):
        asyncio.run(command(parser().parse_args(["--mode", "llm", *options])))
    asyncio.run(command(parser().parse_args(["--llm-provider", "gemini", *options])))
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


@pytest.mark.parametrize("explicit", [False, True])
def test_cli_uses_anthropic_messages_and_resumes_saved_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], explicit: bool
) -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        assert request.url == "https://api.anthropic.com/v1/messages"
        assert request.headers["authorization"] == "Bearer fake-anthropic-key"
        assert request.headers["anthropic-version"] == "2026-10-21"
        body = json.loads(request.content)
        assert body["model"] == "claude-haiku-5-5"
        assert body["max_tokens"] == 1200
        assert "output_config" not in body
        assert "Return only one JSON object" in body["system"]
        return httpx2.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": '{"actions":[{"kind":"rest"}]}'}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 100, "output_tokens": 20},
            },
        )

    sdk = anthropic.AsyncAnthropic

    def mock_client(**options: object) -> anthropic.AsyncAnthropic:
        assert options["max_retries"] == 0
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        return sdk(http_client=http, **options)

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-key")
    monkeypatch.setattr(anthropic, "AsyncAnthropic", mock_client)
    selection = ["--mode", "llm"]
    if explicit:
        monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
        selection = ["--provider", "anthropic"]
    config = tmp_path / "settings.json"
    config.write_text(
        '{"width":12,"height":8,"population_per_village":1,"ticks_per_day":1,"decisions_per_day":1}',
        encoding="utf-8",
    )
    path = tmp_path / "claude.sqlite3"
    args = parser().parse_args([*selection, "--days", "1", "--db", str(path), "--config", str(config)])
    asyncio.run(command(args))
    assert "LLM provider Claude | model claude-haiku-5-5" in capsys.readouterr().out
    with database(path) as db:
        run_id = db.execute("SELECT id FROM runs").fetchone()[0]
    resume = parser().parse_args(["--resume", run_id, "--days", "2", "--db", str(path)])
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    asyncio.run(command(resume))
    with database(path) as db:
        run = Run.load(db, run_id)
        assert run.config.llm.provider == "anthropic" and run.tick == 2
        assert [r[0] for r in run.sql("SELECT status FROM decisions WHERE run=:run")] == ["ok"] * 4
        for row in run.sql("SELECT input_tokens,output_tokens,estimated_usd FROM usage WHERE run=:run"):
            assert tuple(row) == pytest.approx((100, 20, 0.000020))
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    resume.days = 3
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        asyncio.run(command(resume))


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


def test_removing_saved_budget_releases_metered_inference_without_advancing(tmp_path: Path) -> None:
    cfg = Config(mode="llm", width=12, height=8, population_per_village=1, llm=LLMSettings(budget_usd=0))
    path = tmp_path / "limited.sqlite3"
    fake = FakeModel()
    with database(path) as db:
        run = Run.create(db, cfg)
        assert Config().llm.budget_usd is None
        assert asyncio.run(MeteredInference(run, fake).request(1, 1, "hello"))[1] == "budget_limit"
        saved_id = run.id
        args = parser().parse_args(["--db", str(path), "--remove-budget-limit", saved_id])
        with writer(path, run), pytest.raises(ValueError, match="active writer"):
            asyncio.run(command(args))
        assert Run.load(db, saved_id).config.llm.budget_usd == 0

    asyncio.run(command(args))
    with database(path) as db:
        loaded = Run.load(db, saved_id)
        assert loaded.tick == 0 and loaded.config.llm.budget_usd is None
        assert (
            loaded.sql("SELECT json_extract(config,'$.llm.budget_usd') FROM runs WHERE id=:run").fetchone()[0]
            == 0
        )
        assert fake.calls == 0
        assert asyncio.run(MeteredInference(loaded, fake).request(1, 1, "hello"))[1] == "ok"
        assert loaded.sql("SELECT status FROM usage WHERE run=:run").fetchone()[0] == "metered"


def test_adaptive_planning_reassigns_a_slot_and_drinks_while_idle(tmp_path: Path) -> None:
    class Model(FakeModel):
        async def complete(self, prompt: str) -> Completion:
            view = json.loads("{" + prompt.split("\n{", 1)[1])
            if view["agent"] == 1 and view["tick"] == 1:
                assert view["neighbors"][0]["available_goods"]["water"] == 3
                return await super().complete(prompt)
            if view["agent"] == 1:
                assert "gather:" in view["recent_failure"]
                return Completion('{"actions":[{"kind":"rest"}]}', 100, 10)
            return Completion('{"actions":[{"kind":"wait"},{"kind":"wait"},{"kind":"wait"}]}', 100, 10)

    cfg = Config(
        mode="llm",
        width=12,
        height=8,
        population_per_village=1,
        ticks_per_day=4,
        decisions_per_day=2,
        household_economy=False,
    )
    model = Model('{"actions":[{"kind":"gather","resource":"iron"},{"kind":"rest"}]}')
    with database(tmp_path / "adaptive.sqlite3") as db:
        run = Run.create(db, cfg)
        run.sql(
            "UPDATE agents SET x=4,y=4,thirst=87 WHERE run=:run",
        )
        run.sql("DELETE FROM deposits WHERE run=:run AND x=4 AND y=4 AND resource='iron'")
        engine = Simulation(run, Cognition(cfg, MeteredInference(run, model)))
        asyncio.run(engine.advance(3))
        assert run.sql("SELECT count(*) FROM decisions WHERE run=:run AND tick=2").fetchone()[0] == 0
        assert run.sql("SELECT agent FROM decisions WHERE run=:run AND tick=3").fetchone()[0] == 1
        assert (
            run.sql("SELECT kind FROM events WHERE run=:run AND tick=2 AND actor=1").fetchone()[0]
            == "consume"
        )


def test_daily_provider_cap_counts_retries_and_resets_next_day(tmp_path: Path) -> None:
    class Timeout:
        async def complete(self, prompt: str) -> Completion:
            raise TimeoutError()

    cfg = Config(mode="llm", population_per_village=1, ticks_per_day=2, decisions_per_day=1)
    with database(tmp_path / "calls.sqlite3") as db:
        run = Run.create(db, cfg)
        inference = MeteredInference(run, Timeout())
        assert asyncio.run(inference.request(1, 1, "hello"))[1] == "api_failure"
        assert asyncio.run(inference.request(2, 2, "hello"))[1] == "daily_call_limit"
        assert asyncio.run(inference.request(2, 3, "hello"))[1] == "api_failure"
        assert run.sql("SELECT count(*) FROM usage WHERE run=:run").fetchone()[0] == 4


def test_fenced_plan_validates_with_one_call(run: Run) -> None:
    fake = FakeModel('```json\n{"actions":[{"kind":"rest"}]}\n```')
    policy = Cognition(run.config, MeteredInference(run, fake))
    result = asyncio.run(policy.decide(observe(run, 1, 1)))
    assert result.status == "ok" and result.plan.actions[0].kind == "rest"
    assert fake.calls == 1


def test_prompt_shows_automatic_rations_and_a_feasible_construction_job(tmp_path: Path) -> None:
    cfg = Config(width=12, height=8, population_per_village=2, mode="llm")
    with database(tmp_path / "opportunities.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run AND id IN (1,2)")
            run.sql("UPDATE inventory SET quantity=3 WHERE run=:run AND agent=2 AND item='timber'")
            run.sql("INSERT INTO inventory VALUES(:run,2,'stone',2)")
            assert execute(run, 1, 1, Consume(resource="food"))

        class Model(FakeModel):
            async def complete(self, prompt: str) -> Completion:
                context = json.loads("{" + prompt.split("\n{", 1)[1])
                assert context["rations_due"] == ["water"]
                assert {"kind": "post_job", "structure": "shelter", "reward": 4} in context["opportunities"]
                return await super().complete(prompt)

        transport = Model('{"actions":[{"kind":"post_job","structure":"shelter","reward":4}]}')
        policy = Cognition(cfg, MeteredInference(run, transport))
        decision = asyncio.run(policy.decide(observe(run, 1, 2)))
        assert decision.status == "ok"
        with run.transaction():
            assert execute(run, 2, 1, decision.plan.actions[0])
        assert run.sql("SELECT reward FROM jobs WHERE run=:run").fetchone()[0] == 4


def test_validation_pause_limits_calls_and_replays(tmp_path: Path) -> None:
    cfg = Config(mode="llm", width=12, height=8, population_per_village=5, llm=LLMSettings(max_concurrency=2))
    fake = FakeModel('{"actions":[]}')
    with database(tmp_path / "pause.sqlite3") as db:
        run = Run.create(db, cfg)
        policy = Cognition(cfg, MeteredInference(run, fake))
        engine = Simulation(run, policy, guard_inference=True)
        asyncio.run(engine.advance(5))
        assert run.tick == 1 and "invalid response" in engine.pause_reason
        assert fake.calls == 6
        assert dict(run.sql("SELECT status,count(*) FROM decisions WHERE run=:run GROUP BY status")) == {
            "invalid_response": 6,
            "validation_paused": 4,
        }
        assert asyncio.run(verify_replay(run))
        assert fake.calls == 6
