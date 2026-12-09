"""Bounded asynchronous inference with durable, run-wide cost reservations."""

import asyncio
import logging
from dataclasses import dataclass
from json import JSONDecodeError
from typing import Protocol

import anthropic
from openai import APIConnectionError, APIError, APIStatusError, AsyncOpenAI
from openai.types.chat import ChatCompletion
from openai.types.responses import Response

from .actions import Plan
from .config import CLAUDE_SONNET_MODEL, LLMSettings
from .persistence import Run, encode

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
logger = logging.getLogger(__name__)


def _portable_schema(value: dict) -> dict:
    """Keep a small JSON Schema shared by the hosted providers."""
    schema: dict = {}
    for key, item in value.items():
        if key in (
            "default",
            "title",
            "discriminator",
            "minLength",
            "maxLength",
            "minimum",
            "maximum",
            "maxItems",
        ):
            continue
        if key == "const":
            schema["enum"] = [item]
        elif key in ("oneOf", "anyOf"):
            schema["anyOf"] = [_portable_schema(branch) for branch in item]
        elif key in ("properties", "$defs"):
            schema[key] = {name: _portable_schema(child) for name, child in item.items()}
        elif key == "items":
            schema[key] = _portable_schema(item)
        else:
            schema[key] = item
    if "properties" in schema and "kind" in schema["properties"]:
        schema["required"] = list(schema["properties"])
    return schema


PLAN_SCHEMA = _portable_schema(Plan.model_json_schema())
CLAUDE_JSON_INSTRUCTION = (
    "Return only one JSON object for the resident plan, with no prose. "
    'Example: {"actions":[{"kind":"rest"}]}. Use the action names and fields in the prompt.'
)


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int | None
    output_tokens: int | None


class Transport(Protocol):
    async def complete(self, prompt: str) -> Completion: ...


class OpenAITransport:
    schema_bytes = len(encode(PLAN_SCHEMA).encode())

    def __init__(self, client: AsyncOpenAI, settings: LLMSettings):
        self.client = client
        self.settings = settings

    async def complete(self, prompt: str) -> Completion:
        response = await self.client.responses.create(
            model=self.settings.model,
            input=prompt,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "resident_plan",
                    "schema": PLAN_SCHEMA,
                    "strict": False,
                }
            },
            max_output_tokens=self.settings.max_output_tokens,
            store=False,
        )
        if not isinstance(response, Response):
            return Completion("", None, None)
        usage = response.usage
        return Completion(
            response.output_text if response.status == "completed" else "",
            usage.input_tokens if usage else None,
            usage.output_tokens if usage else None,
        )


class GeminiTransport:
    schema_bytes = len(encode(PLAN_SCHEMA).encode())

    def __init__(self, client: AsyncOpenAI, settings: LLMSettings):
        self.client = client
        self.settings = settings

    async def complete(self, prompt: str) -> Completion:
        response = await self.client.chat.completions.create(
            model=self.settings.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "resident_plan", "schema": PLAN_SCHEMA},
            },
            max_tokens=self.settings.max_output_tokens,
        )
        if not isinstance(response, ChatCompletion):
            return Completion("", None, None)
        choice = next(iter(response.choices or ()), None)
        usage = response.usage
        return Completion(
            (choice.message.content or "") if choice and choice.finish_reason == "stop" else "",
            usage.prompt_tokens if usage else None,
            usage.completion_tokens if usage else None,
        )


class AnthropicTransport:
    def __init__(self, client: anthropic.AsyncAnthropic, settings: LLMSettings):
        self.client = client
        self.settings = settings

    async def complete(self, prompt: str) -> Completion:
        # The full action union exceeds Claude's grammar compiler limit. Cognition validates every plan.
        response = await self.client.messages.create(
            model=self.settings.model,
            messages=[{"role": "user", "content": prompt}],
            system=CLAUDE_JSON_INSTRUCTION,
            output_config={"effort": "medium"}
            if self.settings.model == CLAUDE_SONNET_MODEL
            else anthropic.omit,
            max_tokens=self.settings.max_output_tokens,
        )
        text = ""
        if response.stop_reason == "end_turn":
            text = "".join(block.text for block in response.content if block.type == "text")
        return Completion(text, response.usage.input_tokens, response.usage.output_tokens)


class MeteredInference:
    def __init__(self, run: Run, transport: Transport):
        self.run = run
        self.transport = transport
        self.settings = run.config.llm
        self.slots = asyncio.Semaphore(self.settings.max_concurrency)

    def cost(self, inputs: int, outputs: int) -> float:
        return (
            inputs * self.settings.input_usd_per_million + outputs * self.settings.output_usd_per_million
        ) / 1_000_000

    async def request(self, agent: int, tick: int, prompt: str) -> tuple[str, str]:
        size = len(prompt.encode("utf-8"))
        if size > self.settings.max_input_bytes:
            return "", "context_limit"
        # A byte per input token is conservative for byte-pair tokenization; allow framing too.
        ceiling = self.cost(
            size + 256 + getattr(self.transport, "schema_bytes", 0), self.settings.max_output_tokens
        )
        async with self.slots:
            for attempt in range(self.settings.retries + 1):
                params = {"agent": agent, "tick": tick, "attempt": attempt}
                with self.run.transaction():
                    if self.run.sql(
                        """SELECT 1 FROM usage WHERE run=:run AND agent=:agent
                        AND tick=:tick AND attempt=:attempt""",
                        **params,
                    ).fetchone():
                        return "", "interrupted_request"
                    cfg = self.run.config
                    if cfg.mode == "llm" and self.settings.adaptive_planning:
                        start, end = cfg.day_window(tick)
                        attempts = self.run.sql(
                            "SELECT count(*) FROM usage WHERE run=:run AND tick BETWEEN :start AND :end",
                            start=start,
                            end=end,
                        ).fetchone()[0]
                        if attempts >= cfg.daily_decision_limit:
                            return "", "daily_call_limit"
                    if self.settings.budget_usd is not None:
                        spend = self.run.sql(
                            "SELECT coalesce(sum(estimated_usd),0) FROM usage WHERE run=:run"
                        ).fetchone()[0]
                        if spend + ceiling > self.settings.budget_usd:
                            return "", "budget_limit"
                    self.run.sql(
                        """INSERT INTO usage(run,tick,agent,attempt,status,estimated_usd)
                        VALUES(:run,:tick,:agent,:attempt,'reserved',:ceiling)""",
                        ceiling=ceiling,
                        **params,
                    )
                try:
                    async with asyncio.timeout(self.settings.timeout_seconds):
                        reply = await self.transport.complete(prompt)
                except (TimeoutError, APIError, anthropic.APIError, JSONDecodeError) as error:
                    retryable = isinstance(
                        error, (TimeoutError, APIConnectionError, anthropic.APIConnectionError)
                    ) or (
                        isinstance(error, (APIStatusError, anthropic.APIStatusError))
                        and (error.status_code in (408, 409, 429) or error.status_code >= 500)
                    )
                    # Timeout or lost response can be billable. Keep the reservation in the ledger.
                    self.run.sql(
                        """UPDATE usage SET status=:status WHERE run=:run AND agent=:agent AND
                        tick=:tick AND attempt=:attempt""",
                        status=type(error).__name__,
                        **params,
                    )
                    if retryable and attempt < self.settings.retries:
                        await asyncio.sleep(min(2**attempt, 4))
                        continue
                    detail = type(error).__name__
                    if isinstance(error, (APIStatusError, anthropic.APIStatusError)):
                        detail += f" (HTTP {error.status_code})"
                        if "compiled grammar is too large" in str(error.body).lower():
                            detail += ": provider rejected the response schema as too large"
                    logger.warning(
                        "LLM %s request failed for resident %s at tick %s: %s",
                        self.settings.provider,
                        agent,
                        tick,
                        detail,
                    )
                    return "", "api_failure"
                metered = reply.input_tokens is not None and reply.output_tokens is not None
                estimated = (
                    self.cost(reply.input_tokens or 0, reply.output_tokens or 0) if metered else ceiling
                )
                self.run.sql(
                    """UPDATE usage SET status=:status,input_tokens=:inputs,output_tokens=:outputs,
                    estimated_usd=:estimated WHERE run=:run AND tick=:tick AND agent=:agent AND attempt=:attempt""",
                    status="metered" if metered else "unknown_usage",
                    inputs=reply.input_tokens,
                    outputs=reply.output_tokens,
                    estimated=estimated,
                    **params,
                )
                return reply.text, "ok"
        raise RuntimeError("Unreachable retry state")
