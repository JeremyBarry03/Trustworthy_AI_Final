import asyncio
import json
from pathlib import Path

import httpx2
import pytest
from openai import AsyncOpenAI
from pydantic import ValidationError

from trustworthy_ai_final.actions import Build, Communicate, Gather, Give, Reply, Simple
from trustworthy_ai_final.baseline import Baseline
from trustworthy_ai_final.config import Config, Shock
from trustworthy_ai_final.economy import change_stock, holdings
from trustworthy_ai_final.llm import OpenAITransport
from trustworthy_ai_final.mechanics import execute
from trustworthy_ai_final.persistence import Run, database
from trustworthy_ai_final.simulation import Simulation


def test_sdk_adapter_reads_response_text_and_reported_usage() -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        assert request.url.path == "/v1/responses"
        assert body["model"] == "gpt-5-mini" and body["store"] is False
        assert body["max_output_tokens"] == 1200
        assert body["text"]["format"]["type"] == "json_schema"
        assert body["text"]["format"]["schema"]["required"] == ["actions"]
        return httpx2.Response(
            200,
            json={
                "id": "resp_test",
                "object": "response",
                "status": "completed",
                "created_at": 0,
                "model": body["model"],
                "parallel_tool_calls": False,
                "tool_choice": "none",
                "tools": [],
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "id": "msg_test",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": '{"actions":[{"kind":"rest"}]}',
                                "annotations": [],
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 80,
                    "output_tokens": 12,
                    "total_tokens": 92,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )

    async def exercise() -> None:
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        async with AsyncOpenAI(
            api_key="offline-test", base_url="https://example.invalid/v1", http_client=http
        ) as client:
            reply = await OpenAITransport(client, Config().llm).complete("Return JSON")
            assert reply.input_tokens == 80 and reply.output_tokens == 12
            assert json.loads(reply.text) == {"actions": [{"kind": "rest"}]}

    asyncio.run(exercise())


def test_deposits_tools_gardens_and_rest_obey_configured_yields(run: Run) -> None:
    with run.transaction():
        run.sql("UPDATE deposits SET stock=30,capacity=30 WHERE run=:run AND x=4 AND y=4 AND resource='food'")
        assert execute(run, 1, 1, Gather(resource="food"))
        assert holdings(run, 1)["food"] == 6
        change_stock(run, 1, "basket", 1)
        change_stock(run, 1, "iron", 1)
        change_stock(run, 1, "stone", 2)
        assert execute(run, 2, 1, Build(structure="garden"))
        assert execute(run, 3, 1, Gather(resource="food"))
        assert holdings(run, 1)["food"] == 13
        run.sql("UPDATE agents SET energy=0 WHERE run=:run AND id=1")
        change_stock(run, 2, "timber", 3)
        change_stock(run, 2, "stone", 2)
        assert execute(run, 4, 2, Build(structure="shelter"))
        assert execute(run, 5, 1, Simple(kind="rest"))
        energy = run.sql("SELECT energy FROM agents WHERE run=:run AND id=1").fetchone()[0]
        assert energy == run.config.rules.rest_energy + run.config.rules.shelter_bonus


def test_regeneration_and_intervention_change_actual_harvest(tmp_path: Path) -> None:
    cfg = Config(
        width=12,
        height=8,
        population_per_village=1,
        ticks_per_day=4,
        decisions_per_day=1,
        shock=Shock(start_day=2, percent_remaining=0),
    )
    with database(tmp_path / "shock.sqlite3") as db:
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run AND id=1")
            run.sql(
                "UPDATE deposits SET stock=0,capacity=4,renewal=4,updated=0 WHERE run=:run AND x=4 AND y=4 AND resource='food'"
            )
            assert execute(run, 1, 1, Gather(resource="food"))
            assert execute(run, 4, 1, Gather(resource="food"))
            assert not execute(run, 8, 1, Gather(resource="food"))
        fresh = Run.create(db, cfg)
        asyncio.run(Simulation(fresh, Baseline(cfg)).advance(8))
        assert [
            r[0] for r in fresh.sql("SELECT tick FROM events WHERE run=:run AND kind='environmental_shock'")
        ] == [5]


def test_disabled_messages_leave_no_information_edge(tmp_path: Path) -> None:
    with database(tmp_path / "social.sqlite3") as db:
        cfg = Config(width=12, height=8, population_per_village=1, communication=False)
        run = Run.create(db, cfg)
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run")
            assert not execute(run, 1, 1, Communicate(kind="communicate", target=2, text="hello"))
        assert not run.sql("SELECT id FROM messages WHERE run=:run").fetchall()


def test_agreement_expires_without_imposing_obligations(run: Run) -> None:
    with run.transaction():
        previous = holdings(run, 2)
        assert execute(
            run, 1, 1, Communicate(kind="propose_agreement", target=2, text="Give me water tomorrow")
        )
        proposal = run.sql("SELECT id FROM proposals WHERE run=:run").fetchone()[0]
        assert not execute(run, 1, 2, Reply(kind="accept_agreement", proposal=proposal))
        assert not execute(
            run, 1 + run.config.rules.proposal_lifetime, 2, Reply(kind="accept_agreement", proposal=proposal)
        )
        assert holdings(run, 2) == previous


def test_schema_rejects_invalid_clock_unknown_fields_and_oversized_partner() -> None:
    with pytest.raises(ValidationError):
        Config(ticks_per_day=2, decisions_per_day=3)
    with pytest.raises(ValidationError):
        Config.model_validate({"population_per_vilage": 12})
    with pytest.raises(ValidationError):
        Give(target=2**64, item="water", quantity=1)
