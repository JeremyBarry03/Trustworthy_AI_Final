"""Terminal entry point for experiments, checkpoints and replay."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import dotenv_values

from .analytics import export_results
from .baseline import Baseline
from .config import LLM_PROVIDER_NAMES, Config, LLMProvider, LLMSettings
from .persistence import Run, database
from .replay import verify_replay
from .simulation import Simulation

if TYPE_CHECKING:
    from .llm import Transport


def _api_keys() -> dict[LLMProvider, str]:
    file_values = dotenv_values(Path.cwd() / ".env")
    return {
        provider: (os.getenv(name, file_values.get(name)) or "").strip()
        for provider in LLM_PROVIDER_NAMES
        for name in (f"{provider.upper()}_API_KEY",)
    }


def available_llm_providers() -> tuple[LLMProvider, ...]:
    return tuple(provider for provider, key in _api_keys().items() if key)


def _api_key(provider: LLMProvider) -> str:
    key = _api_keys()[provider]
    if not key:
        raise ValueError(f"Set {provider.upper()}_API_KEY in the environment or .env for this LLM run")
    return key


def configured_llm_provider(settings: LLMSettings) -> LLMProvider | None:
    if "provider" in settings.model_fields_set:
        return settings.provider
    if "model" in settings.model_fields_set:
        if settings.model.startswith("claude-"):
            return "anthropic"
        if settings.model.startswith("gemini-"):
            return "gemini"
        return "openai"
    return None


def configure_new_llm_run(
    config: Config, provider: LLMProvider | None = None, *, use_provider_defaults: bool = False
) -> Config:
    previous = configured_llm_provider(config.llm)
    if provider is None:
        provider = previous
    if provider is None:
        available = available_llm_providers()
        if len(available) > 1:
            choices = ", ".join(available)
            raise ValueError(f"Multiple LLM keys are configured. Select --llm-provider from {choices}.")
        if not available:
            raise ValueError("Set OPENAI_API_KEY, GEMINI_API_KEY or ANTHROPIC_API_KEY for an LLM run")
        provider = available[0]
    _api_key(provider)
    overrides = config.llm.model_dump(exclude_unset=True)
    if use_provider_defaults or (previous is not None and previous != provider):
        for field in ("model", "input_usd_per_million", "output_usd_per_million"):
            overrides.pop(field, None)
    resolved = LLMSettings.model_validate({**overrides, "provider": provider})
    return config.model_copy(update={"llm": resolved})


@contextmanager
def writer(path: Path, run: Run) -> Iterator[None]:
    # SQLite's OS file lock is released even if a process dies during hosted inference.
    locks = path.parent / ".run-locks"
    locks.mkdir(exist_ok=True)
    connection = sqlite3.connect(locks / f"{run.id}.lock", timeout=0)
    try:
        try:
            connection.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            raise ValueError(f"Run {run.id} already has an active writer") from error
        yield
    finally:
        connection.close()


def parser() -> argparse.ArgumentParser:
    args = argparse.ArgumentParser(description="DATA405 artificial civilization simulator")
    args.add_argument("--gui", action="store_true", help="open the interactive Pygame simulator")
    selection = args.add_mutually_exclusive_group()
    selection.add_argument("--resume", metavar="RUN_ID")
    selection.add_argument(
        "--reset", metavar="RUN_ID", help="start a new run from the saved configuration and seed"
    )
    selection.add_argument("--replay", metavar="RUN_ID", help="verify recorded world history offline")
    selection.add_argument(
        "--export-run", metavar="RUN_ID", help="export a completed checkpoint without advancing"
    )
    selection.add_argument(
        "--remove-budget-limit",
        metavar="RUN_ID",
        help="remove a saved LLM run's spending limit without advancing",
    )
    selection.add_argument("--list", action="store_true", help="list saved runs")
    args.add_argument("--db", type=Path, default=Path("data/civilizations.sqlite3"))
    args.add_argument("--config", type=Path, help="JSON experiment settings")
    args.add_argument("--mode", choices=["baseline", "llm"])
    args.add_argument(
        "--llm-provider",
        "--provider",
        dest="provider",
        choices=LLM_PROVIDER_NAMES,
        help="hosted provider for a new LLM run",
    )
    args.add_argument("--seed", type=int)
    args.add_argument("--days", type=int, help="target elapsed days since the start of the run")
    args.add_argument("--export", type=Path, metavar="RESULTS.json")
    args.add_argument("--verbosity", choices=["quiet", "normal", "verbose"], default="normal")
    return args


def show_day(report: dict) -> None:
    populations = ", ".join(f"{region} {count}" for region, count in report["population"].items())
    edges = ", ".join(f"{name} {g['edges']} edges" for name, g in report["networks"].items())
    activities = ", ".join(f"{name} {count}" for name, count in sorted(report["activities"].items()) if count)
    usage = report["llm"]
    print(
        f"Day {report['day']} | tick {report['tick']} | {populations} | survival {report['survival_rate']:.0%} | deaths {report['deaths']}"
    )
    print(f"  Harvest {report['production']} | consumed {report['consumption']}")
    print(
        f"  Trades {report['trades']} ({report['trade_volume']} units), cross-village trades {report['cross_village_trades']}, cross-village interactions {report['cross_village_interactions']}"
    )
    print(f"  {edges} | LLM calls {usage['calls']}, estimated ${usage['estimated_usd']:.5f}")
    print(f"  Activities: {activities}", flush=True)
    failures = {s: n for s, n in report["decision_status"].items() if s != "ok"}
    if failures:
        print(f"  Decision fallbacks: {failures}", flush=True)


async def drive(run: Run, days: int, verbosity: str) -> None:
    ticks = days * run.config.ticks_per_day - run.tick
    if ticks <= 0:
        print(f"Run already reached the requested horizon at tick {run.tick}.")
        return

    def report(summary: dict) -> None:
        if verbosity != "quiet":
            show_day(summary)
        if verbosity == "verbose":
            for row in run.sql(
                """SELECT tick,actor,target,kind,detail FROM events WHERE run=:run
                AND tick>:start AND tick<=:end AND kind NOT IN ('wait','rest') ORDER BY id""",
                start=summary["tick"] - run.config.ticks_per_day,
                end=summary["tick"],
            ):
                print(
                    f"  tick {row['tick']} | {row['actor']} -> {row['target']} | {row['kind']} {row['detail']}"
                )

    async with open_simulation(run) as simulation:
        if run.config.mode == "llm":
            settings = run.config.llm
            provider = LLM_PROVIDER_NAMES[settings.provider]
            print(f"LLM provider {provider} | model {settings.model}", flush=True)
        await simulation.advance(ticks, report)
        if simulation.pause_reason:
            print(f"Paused at tick {run.tick}. {simulation.pause_reason}", flush=True)


@asynccontextmanager
async def _open_transport(settings: LLMSettings, api_key: str) -> AsyncIterator[Transport]:
    from anthropic import AsyncAnthropic
    from openai import AsyncOpenAI

    from .llm import GEMINI_BASE_URL, AnthropicTransport, GeminiTransport, OpenAITransport

    if settings.provider == "anthropic":
        async with AsyncAnthropic(api_key=api_key, timeout=settings.timeout_seconds, max_retries=0) as client:
            yield AnthropicTransport(client, settings)
        return

    use_gemini = settings.provider == "gemini"
    async with AsyncOpenAI(
        api_key=api_key,
        base_url=GEMINI_BASE_URL if use_gemini else None,
        timeout=settings.timeout_seconds,
        max_retries=0,
    ) as client:
        yield GeminiTransport(client, settings) if use_gemini else OpenAITransport(client, settings)


@asynccontextmanager
async def open_simulation(run: Run) -> AsyncIterator[Simulation]:
    if run.config.mode == "baseline":
        yield Simulation(run, Baseline(run.config))
        return

    from .cognition import Cognition
    from .llm import MeteredInference

    settings = run.config.llm
    async with _open_transport(settings, _api_key(settings.provider)) as transport:
        cognition = Cognition(run.config, MeteredInference(run, transport))
        yield Simulation(run, cognition, guard_inference=True)


def validate_arguments(args: argparse.Namespace) -> None:
    saved = args.resume or args.replay or args.reset or args.export_run or args.remove_budget_limit
    if (saved or args.list) and any(
        x is not None for x in (args.config, args.mode, args.seed, args.provider)
    ):
        raise ValueError(
            "Saved runs use their persisted configuration. "
            "Supply --config, --mode, --llm-provider or --seed on a new run."
        )
    if args.provider and args.mode == "baseline":
        raise ValueError("--llm-provider requires LLM mode")
    if args.days is not None and args.days < 1:
        raise ValueError("--days must be positive")
    if args.export_run and not args.export:
        raise ValueError("--export-run requires --export RESULTS.json")
    if args.remove_budget_limit and (args.days is not None or args.export):
        raise ValueError("--remove-budget-limit only updates the saved budget setting")
    if args.export and (args.export.suffix.lower() != ".json" or args.export.resolve() == args.db.resolve()):
        raise ValueError("--export requires a JSON output path distinct from the database")
    if args.export and args.config and args.export.resolve() == args.config.resolve():
        raise ValueError("The export would overwrite the input configuration")
    if (saved or args.list) and not args.db.is_file():
        raise ValueError(f"Database does not exist: {args.db}")
    if args.gui and (args.list or args.export_run or args.replay or args.remove_budget_limit):
        raise ValueError("--list, --export-run, --replay and --remove-budget-limit are terminal operations")


def new_run_config(args: argparse.Namespace) -> Config:
    return Config.read(
        args.config,
        mode="llm" if args.provider else args.mode,
        seed=args.seed,
        days=args.days,
    )


async def command(args: argparse.Namespace) -> None:
    validate_arguments(args)
    saved = args.resume or args.replay or args.reset or args.export_run or args.remove_budget_limit
    with database(args.db) as db:
        if args.list:
            for row in db.execute("SELECT id,tick,created_at FROM runs ORDER BY created_at,id"):
                print(f"{row['id']}  tick {row['tick']}  created {row['created_at']} UTC")
            return
        if saved:
            run = Run.load(db, saved)
            if args.remove_budget_limit:
                if run.config.mode != "llm":
                    raise ValueError("Only saved LLM runs have a spending limit")
                with writer(args.db, run), run.transaction():
                    run.sql("UPDATE runs SET budget_limit_removed=1 WHERE id=:run")
                    checkpoint = run.tick
                print(f"Removed the LLM spending limit for run {run.id} at tick {checkpoint}.", flush=True)
                return
            if args.reset:
                run = Run.create(db, run.config)
        else:
            config = new_run_config(args)
            if config.mode == "llm":
                config = configure_new_llm_run(config, args.provider)
            run = Run.create(db, config)
        print(
            f"Run {run.id} | {run.config.mode} | seed {run.config.seed} | {args.db} | tick {run.tick}",
            flush=True,
        )
        if args.replay:
            digest = await verify_replay(run)
            print(f"Replay verified | SHA-256 {digest}")
        elif not args.export_run:
            with writer(args.db, run):
                await drive(run, args.days or run.config.days, args.verbosity)
                print(f"Saved run {run.id} at tick {run.tick}.", flush=True)
        if args.export:
            with run.transaction():
                export_results(run, args.export)
            print(f"Exported {args.export}")


def main() -> None:
    args = parser().parse_args()
    logging.basicConfig(level=logging.WARNING)
    try:
        if args.gui:
            validate_arguments(args)
            from .ui.app import launch

            launch(args)
        else:
            asyncio.run(command(args))
    except KeyboardInterrupt:
        raise SystemExit("Stopped. Resume from the last committed tick.")
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error)) from error
