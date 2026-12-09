"""A single writer owns SQLite, the asyncio loop and any provider client."""

import argparse
import asyncio
import logging
import sqlite3
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import cast

from ..analytics import export_csv, export_results
from ..cli import (
    available_llm_providers,
    configure_new_llm_run,
    configured_llm_provider,
    new_run_config,
    open_simulation,
    writer,
)
from ..config import CLAUDE_SONNET_MODEL, CONDITIONS, LLM_PROVIDER_NAMES, Config, LLMProvider
from ..persistence import Run, database
from ..recap import export_recap
from ..replay import reconstruct
from ..simulation import Simulation
from .snapshot import Atlas, Snapshot, capture

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Reply:
    kind: str
    message: str = ""
    snapshot: Snapshot | None = None
    runs: tuple[tuple[str, int, str], ...] = ()
    providers: tuple[LLMProvider, ...] = ()


class Worker:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.commands: Queue[tuple[str, str]] = Queue()
        self.replies: Queue[Reply] = Queue()
        self.thread = Thread(target=self._thread_main, name="civilization-engine")
        self.stopping = Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.task: asyncio.Task | None = None
        self.engine: Simulation | None = None
        self.run: Run | None = None
        self.atlas: Atlas | None = None
        self.history: bytes | None = None
        self.history_day = -1
        self.stack = AsyncExitStack()
        self.initial_config: Config | None = None

    def start(self) -> None:
        self.thread.start()

    def send(self, command: str, value: str = "") -> None:
        self.commands.put((command, value))

    def close(self) -> None:
        self.stopping.set()
        loop = self.loop
        task = self.task
        if loop and task:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The worker already closed its loop.
        if self.thread.is_alive():
            self.thread.join()

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._serve())
        except asyncio.CancelledError:
            pass
        except Exception as error:
            log.exception("Simulation worker stopped")
            self.replies.put(Reply("fatal", str(error)))

    async def _serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.task = asyncio.current_task()
        with database(self.args.db) as db:
            try:
                while not self.stopping.is_set():
                    try:
                        command, value = self.commands.get_nowait()
                    except Empty:
                        await asyncio.sleep(0.012)
                        continue
                    try:
                        reply = await self._dispatch(db, command, value)
                    except (ValueError, OSError, sqlite3.Error, RuntimeError) as error:
                        log.warning("Simulation command %s failed (%s)", command, type(error).__name__)
                        reply = Reply("error", str(error))
                    self.replies.put(reply)
                    await asyncio.sleep(0)
            finally:
                await self.stack.aclose()

    async def _activate(self, run: Run) -> Reply:
        if self.run and self.run.id == run.id:
            return self._snapshot("Checkpoint open")
        async with AsyncExitStack() as candidate:
            candidate.enter_context(writer(self.args.db, run))
            atlas = Atlas.read(run)
            snap = capture(run, atlas)
            await self.stack.aclose()
            self.stack = candidate.pop_all()
            self.run, self.atlas, self.engine = run, atlas, None
            self.history, self.history_day = snap.history, run.tick // run.config.ticks_per_day
        return Reply("state", "Checkpoint open", snap)

    def _snapshot(self, message: str = "") -> Reply:
        assert self.run and self.atlas
        day = self.run.tick // self.run.config.ticks_per_day
        snap = capture(self.run, self.atlas, history=self.history if self.history_day == day else None)
        self.history, self.history_day = snap.history, day
        return Reply("state", message, snap)

    async def _dispatch(self, db: sqlite3.Connection, command: str, value: str) -> Reply:
        args = self.args
        if command == "initial":
            if args.resume:
                return await self._activate(Run.load(db, args.resume))
            config = Run.load(db, args.reset).config if args.reset else new_run_config(args)
            self.initial_config = config
            if config.mode == "llm":
                selected = args.provider or configured_llm_provider(config.llm)
                if selected is None:
                    available = available_llm_providers()
                    if len(available) != 1:
                        return Reply("pick_initial_provider", providers=available)
                    selected = available[0]
                return Reply(
                    "confirm_initial",
                    f"Start a new run with paid {LLM_PROVIDER_NAMES[selected]} inference?",
                    providers=(selected,),
                )
            if args.reset:
                return Reply("confirm_initial", "Start a new baseline run from the saved seed?")
            return await self._activate(Run.create(db, config))
        if command == "new_form":
            return Reply("new_form", providers=available_llm_providers())
        if command in ("new", "confirmed_initial"):
            config = self.initial_config or Config()
            condition = "configured"
            use_provider_defaults = False
            provider = (value or args.provider) if command == "confirmed_initial" else None
            if command == "new":
                mode, _, options = value.partition("/")
                condition, _, choice = options.partition("/")
                provider = choice or None
                if mode not in ("baseline", "llm") or condition not in CONDITIONS:
                    raise ValueError("Unknown experiment settings")
                base = self.run.config if self.run else config
                use_provider_defaults = (
                    provider == "anthropic"
                    and base.llm.model == CLAUDE_SONNET_MODEL
                    and config.llm.model != CLAUDE_SONNET_MODEL
                )
                civic = base.civic.model_copy(
                    update={
                        "distinct_ambitions": config.civic.distinct_ambitions,
                        "expanded_ambitions": config.civic.expanded_ambitions,
                        "birth_reputation": config.civic.birth_reputation,
                        "birth_reputation_points": config.civic.birth_reputation_points,
                        "reputation_penalties": config.civic.reputation_penalties,
                    }
                )
                config = base.model_copy(
                    update={"mode": mode, "civic": civic, "expanded_world": config.expanded_world}
                )
            if config.mode == "llm" and not (command == "confirmed_initial" and args.reset):
                if provider is not None and provider not in LLM_PROVIDER_NAMES:
                    raise ValueError("Unknown LLM provider")
                config = configure_new_llm_run(
                    config, cast(LLMProvider | None, provider), use_provider_defaults=use_provider_defaults
                )
            return await self._activate(Run.create(db, config, condition=condition))
        if command == "list":
            return Reply(
                "runs",
                runs=tuple(
                    (r[0], r[1], r[2])
                    for r in db.execute(
                        "SELECT id,tick,created_at FROM runs ORDER BY created_at DESC,rowid DESC"
                    )
                ),
            )
        if command == "resume":
            return await self._activate(Run.load(db, value))
        run = self.run
        if not run or not self.atlas:
            raise ValueError("Open or create a simulation first")
        if command == "step":
            if not self.engine:
                self.engine = await self.stack.enter_async_context(open_simulation(run))
            await self.engine.step()
            reply = self._snapshot()
            if self.engine.pause_reason:
                return Reply("inference_paused", self.engine.pause_reason, reply.snapshot)
            return reply
        if command in ("save", "live"):
            return self._snapshot(f"Saved at tick {run.tick}" if command == "save" else "Live checkpoint")
        if command == "history":
            tick = int(value)
            if tick == run.tick:
                return self._snapshot()
            with (
                TemporaryDirectory() as directory,
                database(Path(directory) / "history.sqlite3") as replay_db,
            ):
                past = Run.create(replay_db, run.config)
                await reconstruct(run, past, tick)
                return Reply("state", f"Recorded tick {tick}", capture(past, self.atlas, source=run))
        if command in ("json", "csv", "recap"):
            suffix = "-recap.txt" if command == "recap" else f".{command}"
            path = (
                args.export
                if args.export and command == "json"
                else Path("results") / f"{run.id}-t{run.tick}{suffix}"
            )
            if path.exists() and value != "replace":
                return Reply("overwrite_" + command, f"Replace {path.name}?")
            with run.transaction():
                {"json": export_results, "csv": export_csv, "recap": export_recap}[command](run, path)
            return Reply("notice", f"Exported {path}")
        raise ValueError(f"Unknown simulation command {command}")
