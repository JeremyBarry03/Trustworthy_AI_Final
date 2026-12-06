"""Bounded asynchronous inference with durable, run-wide cost reservations."""

import asyncio
from dataclasses import dataclass
from json import JSONDecodeError
from typing import Protocol

from openai import APIConnectionError, APIError, APIStatusError, AsyncOpenAI
from openai.types.chat import ChatCompletion
from openai.types.responses import Response

from .config import LLMSettings
from .persistence import Run

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int | None
    output_tokens: int | None


class Transport(Protocol):
    async def complete(self, prompt: str) -> Completion: ...


class OpenAITransport:
    def __init__(self, client: AsyncOpenAI, settings: LLMSettings):
        self.client = client
        self.settings = settings

    async def complete(self, prompt: str) -> Completion:
        response = await self.client.responses.create(
            model=self.settings.model,
            input=prompt,
            text={"format": {"type": "json_object"}},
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
    def __init__(self, client: AsyncOpenAI, settings: LLMSettings):
        self.client = client
        self.settings = settings

    async def complete(self, prompt: str) -> Completion:
        response = await self.client.chat.completions.create(
            model=self.settings.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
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
        ceiling = self.cost(size + 256, self.settings.max_output_tokens)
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
                except (TimeoutError, APIError, JSONDecodeError) as error:
                    retryable = isinstance(error, (TimeoutError, APIConnectionError)) or (
                        isinstance(error, APIStatusError)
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
