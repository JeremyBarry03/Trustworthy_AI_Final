"""Terminal entry point for experiments, checkpoints and replay."""

import argparse
import asyncio
import logging
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

from .analytics import export_results
from .baseline import Baseline
from .config import Config
from .persistence import Run, database
from .replay import verify_replay
from .simulation import Simulation


@contextmanager
def _writer(path: Path, run: Run) -> Iterator[None]:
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
    selection = args.add_mutually_exclusive_group()
    selection.add_argument("--resume", metavar="RUN_ID")
    selection.add_argument(
        "--reset", metavar="RUN_ID", help="start a new run from the saved configuration and seed"
    )
    selection.add_argument("--replay", metavar="RUN_ID", help="verify recorded world history offline")
    selection.add_argument(
        "--export-run", metavar="RUN_ID", help="export a completed checkpoint without advancing"
    )
    selection.add_argument("--list", action="store_true", help="list saved runs")
    args.add_argument("--db", type=Path, default=Path("data/civilizations.sqlite3"))
    args.add_argument("--config", type=Path, help="JSON experiment settings")
    args.add_argument("--mode", choices=["baseline", "llm"])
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

    if run.config.mode == "baseline":
        await Simulation(run, Baseline(run.config)).advance(ticks, report)
        return
    from openai import AsyncOpenAI

    from .cognition import Cognition
    from .llm import MeteredInference, OpenAITransport

    load_dotenv(Path.cwd() / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        raise ValueError("LLM mode requires OPENAI_API_KEY in the environment or .env")
    settings = run.config.llm
    async with AsyncOpenAI(timeout=settings.timeout_seconds, max_retries=0) as client:
        cognition = Cognition(run.config, MeteredInference(run, OpenAITransport(client, settings)))
        await Simulation(run, cognition).advance(ticks, report)


async def command(args: argparse.Namespace) -> None:
    saved = args.resume or args.replay or args.reset or args.export_run
    if (saved or args.list) and any(x is not None for x in (args.config, args.mode, args.seed)):
        raise ValueError(
            "Saved runs use their persisted configuration. Supply --config, --mode or --seed on a new run."
        )
    if args.days is not None and args.days < 1:
        raise ValueError("--days must be positive")
    if args.export_run and not args.export:
        raise ValueError("--export-run requires --export RESULTS.json")
    if args.export and (args.export.suffix.lower() != ".json" or args.export.resolve() == args.db.resolve()):
        raise ValueError("--export requires a JSON output path distinct from the database")
    if args.export and args.config and args.export.resolve() == args.config.resolve():
        raise ValueError("The export would overwrite the input configuration")
    if (saved or args.list) and not args.db.is_file():
        raise ValueError(f"Database does not exist: {args.db}")
    with database(args.db) as db:
        if args.list:
            for row in db.execute("SELECT id,tick,created_at FROM runs ORDER BY created_at,id"):
                print(f"{row['id']}  tick {row['tick']}  created {row['created_at']} UTC")
            return
        if saved:
            run = Run.load(db, saved)
            if args.reset:
                run = Run.create(db, run.config)
        else:
            run = Run.create(db, Config.read(args.config, mode=args.mode, seed=args.seed, days=args.days))
        print(
            f"Run {run.id} | {run.config.mode} | seed {run.config.seed} | {args.db} | tick {run.tick}",
            flush=True,
        )
        if args.replay:
            digest = await verify_replay(run)
            print(f"Replay verified | SHA-256 {digest}")
        elif not args.export_run:
            with _writer(args.db, run):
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
        asyncio.run(command(args))
    except KeyboardInterrupt:
        raise SystemExit("Stopped. Resume from the last committed tick.")
    except (ValueError, OSError, sqlite3.Error) as error:
        raise SystemExit(str(error)) from error
