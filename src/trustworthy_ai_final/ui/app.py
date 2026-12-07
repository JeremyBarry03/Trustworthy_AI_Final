"""Pygame main-thread renderer and the desktop simulation controls."""

import argparse
import time
from queue import Empty

import pygame as pg

from ..config import CONDITIONS, LLM_PROVIDER_NAMES
from .agents_view import AgentsScreen
from .analytics_view import AnalyticsScreen
from .graph_model import Filters
from .graph_view import GraphScreen
from .theme import (
    BG,
    BLUE,
    BORDER,
    DEEP,
    GOLD,
    GREEN,
    INK,
    MUTED,
    PANEL,
    RED,
    TEXT,
    Canvas,
    font,
    glyph,
    icon,
    wrapped,
)
from .view import View, clock_text
from .worker import Reply, Worker
from .world_view import WorldScreen

TABS = ("World", "Networks", "Agents", "Analytics")
TITLES = {
    "World": "World atlas",
    "Networks": "Network explorer",
    "Agents": "Agent profiles",
    "Analytics": "Research dashboard",
}
SPEEDS = (1, 2, 4, 8)


class Desktop:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.worker = Worker(args)
        self.world = WorldScreen()
        self.graph = GraphScreen()
        self.agents = AgentsScreen()
        self.analytics = AnalyticsScreen()
        self.screens: dict[str, WorldScreen | GraphScreen | AgentsScreen | AnalyticsScreen] = {
            "World": self.world,
            "Networks": self.graph,
            "Agents": self.agents,
            "Analytics": self.analytics,
        }
        self.view: View | None = None
        self.busy = False
        self.playing = False
        self.remaining = 0
        self.speed = 1
        self.due = 0.0
        self.status = "Opening checkpoint…"
        self.error = False
        self.fatal = False
        self.modal = ""
        self.question = ""
        self.confirmation = ("", "")
        self.new_mode = "baseline"
        self.condition = "configured"
        self.runs: tuple[tuple[str, int, str], ...] = ()
        self.list_offset = 0
        self.canvas: Canvas | None = None
        self.running = True
        self.fullscreen = False
        self.window_size = (1440, 900)
        self.exported: tuple[str, int] | None = None

    def submit(self, command: str, value: str = "") -> None:
        if self.busy:
            self.status = "Finishing the current operation"
            return
        self.busy = True
        self.error = False
        self.status = {
            "step": "Resolving tick…",
            "history": "Reconstructing recorded decisions…",
            "save": "Checking committed checkpoint…",
            "resume": "Opening checkpoint…",
        }.get(command, "Working…")
        self.worker.send(command, value)

    def pause(self) -> None:
        self.playing = False
        self.remaining = 0

    def _confirm(self, question: str, command: str, value: str = "") -> None:
        self.pause()
        self.modal = "confirm"
        self.question = question
        self.confirmation = command, value

    def receive(self, reply: Reply) -> None:
        self.busy = False
        self.error = reply.kind in ("error", "fatal")
        if self.error:
            self.fatal = reply.kind == "fatal"
            self.pause()
            self.status = reply.message
            self.modal = "error"
            self.question = reply.message
            return
        if reply.kind == "confirm_initial":
            self._confirm(reply.message, "confirmed_initial")
            return
        if reply.kind.startswith("overwrite_"):
            self._confirm(reply.message, reply.kind.removeprefix("overwrite_"), "replace")
            return
        if reply.kind == "runs":
            self.runs = reply.runs
            self.list_offset = 0
            self.modal = "resume"
        if reply.snapshot:
            old = self.view
            self.view = View(reply.snapshot)
            if old and old.frame.run_id == reply.snapshot.run_id:
                self.view.tab = old.tab
                self.view.selected = old.selected
            else:
                self.pause()
                self.analytics.target = None
                self.analytics.cache_key = ()
                self.world.feed_scroll = 0
                self.graph.query = self.agents.query = ""
                self.graph.edge = None
                self.graph.pan.update(0, 0)
                self.graph.zoom = 1.0
            if self.view.past:
                self.pause()
            elif self.view.frame.tick >= self.horizon:
                self.playing = False
                tag = (self.view.frame.run_id, self.horizon)
                if self.args.export and self.exported != tag:
                    self.exported = tag
                    self.submit("json")
            if reply.kind == "inference_paused":
                self.pause()
                self.status = reply.message
                self.question = reply.message
                self.modal = "error"
                return
            failures = {k: n for k, n in self.view.values["decisions"].items() if k != "ok"}
            if failures:
                self.status = "Decision outcomes · " + ", ".join(f"{s}: {n}" for s, n in failures.items())
                return
        if not self.busy:
            self.status = reply.message or "Tick committed"

    @property
    def horizon(self) -> int:
        assert self.view
        return (self.args.days or self.view.values["days"]) * self.view.values["ticks_per_day"]

    def pump(self) -> None:
        while True:
            try:
                self.receive(self.worker.replies.get_nowait())
            except Empty:
                break
        if self.busy or self.modal or not self.view or self.view.past:
            return
        if self.playing and self.view.frame.tick >= self.horizon:
            self.pause()
            self.status = "Configured duration reached"
        if (self.playing or self.remaining) and time.monotonic() >= self.due:
            self.remaining = max(0, self.remaining - 1)
            self.due = time.monotonic() + 0.85 / self.speed
            self.submit("step")

    def draw(self, s: pg.Surface, mouse: tuple[int, int]) -> None:
        c = Canvas(s, mouse)
        self.canvas = c
        w, h = s.get_size()
        s.fill(BG)
        pg.draw.rect(s, DEEP, (0, 0, w, 62))
        pg.draw.line(s, BORDER, (0, 61), (w, 61))
        pg.draw.rect(s, GOLD, (20, 15, 34, 32), border_radius=4)
        icon(s, "mark", 26, 22, INK)
        c.text("DATA405", 65, 8, 26, TEXT, "serif")
        c.text("Civilization simulator", 66, 37, 12, MUTED)
        start = 225 if w < 1150 else 271
        tab_w = 112 if w < 1150 else 125
        v = self.view
        tab = v.tab if v else "World"
        for j, name in enumerate(TABS):
            x = start + j * tab_w
            box = pg.Rect(x, 0, tab_w - 4, 61)
            if tab == name:
                pg.draw.rect(s, PANEL, box)
                pg.draw.line(s, GOLD, (x + 12, 59), (box.right - 12, 59), 3)
            color = GOLD if tab == name else MUTED
            icon(s, name, x + 12, 22, color)
            c.text(name, x + 39, 18, 16, color, "bold" if tab == name else "sans")
            c.hit(box, "tab/" + name)
        c.button(pg.Rect(w - 126, 15, 106, 32), "Run menu  ›", "menu")
        pg.draw.rect(s, PANEL, (0, 63, w, 58))
        self._transport(c, w)
        c.text(TITLES[tab], 20, 130, 30, TEXT, "serif")
        if v:
            meta = f"{v.frame.atlas.width} × {v.frame.atlas.height} tiles   /   Seed {v.values['seed']}"
            c.text(meta, w - 20 - font(14, "mono").size(meta)[0], 145, 14, MUTED, "mono")
            body = pg.Rect(20, 180, w - 40, h - 223)
            self.screens[tab].draw(c, body, v)
        else:
            c.text(
                "Opening the simulation…"
                if self.busy
                else "Open a saved checkpoint or create a run from the Run menu.",
                24,
                205,
                17,
                MUTED,
            )
        pg.draw.line(s, BORDER, (0, h - 31), (w, h - 31))
        state = (
            "Historical"
            if v and v.past
            else "Running"
            if self.playing
            else "Advancing"
            if self.remaining or self.busy
            else "Paused"
        )
        pg.draw.circle(s, GREEN if self.playing else GOLD, (23, h - 15), 4)
        c.text(state, 34, h - 26, 14, TEXT, "bold")
        c.text(self.status, 135, h - 25, 13, RED if self.error else MUTED, width=w - 490)
        if v:
            c.text(
                f"Run {v.frame.run_id[:8]}   ·   Tick {v.frame.tick} / {v.frame.live_tick if v.past else self.horizon}",
                w - 315,
                h - 24,
                13,
                MUTED,
                "mono",
                width=299,
            )
        if self.modal:
            self._dialog(c)
        elif v and v.past:
            c.button(pg.Rect(w - 380, 137, 118, 29), "Return to live", "live", True)

    def _transport(self, c: Canvas, w: int) -> None:
        v = self.view
        label = "Offline baseline"
        if v and v.values["mode"] == "llm":
            label = LLM_PROVIDER_NAMES[v.values["provider"]]
        c.label("Decision policy", 21, 68)
        c.text(label, 20, 86, 16, GREEN if label == "Offline baseline" else BLUE, "bold")
        x = 173
        c.label("Simulation clock", x, 68)
        c.text(clock_text(v.frame.tick, v.values["ticks_per_day"]) if v else "—", x, 87, 17, TEXT, "mono")
        x = 365 if w >= 1100 else 335
        for name, key, width in (
            (("Pause" if self.playing or self.remaining else "Play"), "play", 65),
            ("+1 tick", "step", 64),
            ("+1 day", "day", 66),
            (f"{self.speed}×", "speed", 48),
        ):
            enabled = bool(v and not v.past and (not self.busy or key in ("play", "speed")))
            if key == "play" and v and not self.remaining and v.frame.tick >= self.horizon:
                enabled = False
            c.button(pg.Rect(x, 75, width, 32), name, key, primary=key == "play", enabled=enabled)
            x += width + 5
        x += 19
        c.label("Population", x, 68)
        c.text(
            sum(row["population"] for row in v.values["villages"].values()) if v else "—",
            x,
            87,
            18,
            TEXT,
            "mono",
        )
        x += 139 if w > 1150 else 107
        c.label("Est. LLM cost", x, 68)
        c.text(f"${v.values['cost']:.5f}" if v else "—", x, 87, 16, TEXT, "mono")
        if w > 1220 and v and v.values["mode"] == "llm":
            c.label("Model", x + 150, 68)
            c.text(v.values["model"], x + 150, 87, 15, MUTED, width=w - x - 164)

    def _dialog(self, c: Canvas) -> None:
        c.hits.clear()
        shade = pg.Surface(c.s.get_size(), pg.SRCALPHA)
        shade.fill((8, 12, 15, 189))
        c.s.blit(shade, (0, 0))
        height = {"menu": 300, "new": 345, "resume": 420, "confirm": 225, "error": 235}[self.modal]
        r = pg.Rect(0, 0, 490, height)
        r.center = c.s.get_rect().center
        c.panel(r)
        x, y, w = r.x + 22, r.y + 17, r.w - 44
        title = {
            "menu": "Simulation run",
            "new": "Create a simulation",
            "resume": "Saved checkpoints",
            "confirm": "Confirm operation",
            "error": "Operation interrupted",
        }[self.modal]
        c.text(title, x, y, 27, TEXT, "serif")
        c.button(pg.Rect(r.right - 51, y + 1, 29, 27), "×", "close")
        y += 55
        if self.modal == "menu":
            for name, action in (
                ("Save checkpoint", "save"),
                ("Resume a saved run", "list"),
                ("Start a new run", "new_form"),
            ):
                enabled = not self.busy and (action != "save" or bool(self.view and not self.view.past))
                c.button(pg.Rect(x, y, w, 42), name, action, enabled=enabled)
                y += 53
        elif self.modal == "new":
            c.label("Decision policy", x, y)
            y += 22
            for j, mode in enumerate(("baseline", "llm")):
                c.button(
                    pg.Rect(x + j * 145, y, 135, 34), mode.upper(), "mode/" + mode, self.new_mode == mode
                )
            y += 55
            c.label("Environmental conditions", x, y)
            y += 23
            for j, (key, label) in enumerate(CONDITIONS.items()):
                c.button(
                    pg.Rect(x + j % 2 * 222, y + j // 2 * 39, 212, 32),
                    label,
                    "condition/" + key,
                    self.condition == key,
                )
            c.button(pg.Rect(x, r.bottom - 53, w, 34), "Review new run", "review_new", primary=True)
        elif self.modal == "resume":
            if not self.runs:
                c.text("No saved runs in this database.", x, y, 16, MUTED)
            for j, (run, tick, created) in enumerate(self.runs[self.list_offset : self.list_offset + 7]):
                c.button(
                    pg.Rect(x, y + j * 38, w, 32),
                    f"{run[:10]}     ·     Tick {tick}     ·     {created} UTC",
                    "open/" + run,
                )
            if len(self.runs) > 7:
                c.button(pg.Rect(x, r.bottom - 44, 100, 28), "Previous", "list_prev")
                c.button(pg.Rect(x + 110, r.bottom - 44, 100, 28), "Next", "list_next")
        else:
            for j, line in enumerate(wrapped(self.question, w, 16)[:4]):
                c.text(line, x, y + j * 23, 16)
            c.button(
                pg.Rect(x, r.bottom - 55, 134, 34), "Close" if self.modal == "error" else "Cancel", "close"
            )
            if self.modal == "confirm":
                c.button(pg.Rect(r.right - 170, r.bottom - 55, 146, 34), "Confirm", "confirm", primary=True)

    def act(self, key: str) -> None:
        v = self.view
        if key == "close":
            self.modal = ""
            if self.fatal:
                self.running = False
        elif key == "confirm":
            if not self.busy:
                self.modal = ""
                self.submit(*self.confirmation)
        elif key == "menu":
            self.pause()
            self.modal = "menu"
        elif key == "new_form":
            self.modal = "new"
        elif key.startswith("mode/"):
            self.new_mode = key.split("/")[1]
        elif key.startswith("condition/"):
            self.condition = key.split("/")[1]
        elif key == "review_new":
            note = " Hosted inference can incur charges." if self.new_mode == "llm" else ""
            condition = (
                "Buryport food renewal at 25% from day one"
                if self.condition == "drought"
                else CONDITIONS[self.condition].lower()
            )
            self._confirm(
                f"Create a new {self.new_mode.upper()} run with {condition}?{note}",
                "new",
                self.new_mode + "/" + self.condition,
            )
        elif key in ("list_prev", "list_next"):
            self.list_offset = min(
                max(0, len(self.runs) - 7), max(0, self.list_offset + (7 if key == "list_next" else -7))
            )
        elif key.startswith("open/"):
            if not self.busy:
                self.modal = ""
                self.submit("resume", key.split("/")[1])
        elif key in ("save", "list", "live", "csv", "json"):
            self.pause()
            if not self.busy:
                self.modal = ""
                if key == "live":
                    self.analytics.target = None
                self.submit(key)
        elif v:
            if key.startswith("tab/"):
                self.graph.typing = self.agents.typing = False
                v.tab = key.split("/")[1]
            elif key == "speed":
                self.speed = SPEEDS[(SPEEDS.index(self.speed) + 1) % len(SPEEDS)]
            elif key == "play" and not v.past:
                if self.playing or self.remaining:
                    self.pause()
                elif v.frame.tick < self.horizon:
                    self.playing = True
                else:
                    self.status = "Configured duration reached · manual steps available"
            elif key in ("step", "day") and not v.past and not self.busy:
                self.playing = False
                self.remaining = 1 if key == "step" else v.values["ticks_per_day"]
                self.due = 0.0
            elif key == "inspect_time" and not self.busy:
                self.pause()
                tick = self.analytics.target
                if tick is not None:
                    self.submit("history", str(tick))
            else:
                if v.tab == "Agents" and key == "locate":
                    self.world.focus_requested = True
                if v.tab == "Agents" and key == "network":
                    self.graph.filters = Filters()
                    self.graph.edge = None
                    self.graph.query = ""
                    self.graph.pan.update(0, 0)
                    self.graph.zoom = 1.0
                self.screens[v.tab].action(key, v)

    def event(self, e: pg.event.Event, pos: tuple[int, int]) -> None:
        if e.type == pg.QUIT:
            self.running = False
            return
        if e.type == pg.KEYDOWN and e.key == pg.K_F11:
            self.fullscreen = not self.fullscreen
            if self.fullscreen:
                self.window_size = pg.display.get_window_size()
            pg.display.set_mode(
                (0, 0) if self.fullscreen else self.window_size,
                pg.FULLSCREEN if self.fullscreen else pg.RESIZABLE,
            )
            return
        if e.type == pg.WINDOWFOCUSLOST:
            self.world.drag = None
            self.graph.drag_point = None
            self.graph.drag_node = None
        if self.modal and e.type == pg.KEYDOWN and e.key == pg.K_ESCAPE:
            self.act("close")
            return
        if self.canvas and e.type == pg.MOUSEBUTTONDOWN and e.button == 1:
            for box, key in reversed(self.canvas.hits):
                if box.collidepoint(pos):
                    self.act(key)
                    self.canvas = None
                    return
        if self.modal or not self.view:
            return
        v = self.view
        typing = (v.tab == "Networks" and self.graph.typing) or (v.tab == "Agents" and self.agents.typing)
        if e.type == pg.KEYDOWN and not typing:
            actions = {
                pg.K_SPACE: "play",
                pg.K_PERIOD: "step",
                pg.K_1: "tab/World",
                pg.K_2: "tab/Networks",
                pg.K_3: "tab/Agents",
                pg.K_4: "tab/Analytics",
            }
            if e.key in actions:
                self.act(actions[e.key])
                return
        self.screens[v.tab].event(e, pos, v)


def launch(args: argparse.Namespace) -> None:
    pg.display.init()
    pg.font.init()
    app = Desktop(args)
    try:
        monitor = pg.display.get_desktop_sizes()[0]
        app.window_size = (min(1440, monitor[0] - 32), min(900, monitor[1] - 80))
        pg.display.set_mode(app.window_size, pg.RESIZABLE)
        pg.display.set_caption("DATA405 · Two-village civilization simulator")
        pg.key.start_text_input()
        app.worker.start()
        app.submit("initial")
        timer = pg.time.Clock()
        backing = None
        while app.running:
            window = pg.display.get_surface()
            assert window
            w, h = window.get_size()
            factor = min(1.0, w / 1024, h / 740)
            logical = (round(w / factor), round(h / factor))
            if logical == (w, h):
                target = window
            else:
                if backing is None or backing.get_size() != logical:
                    backing = pg.Surface(logical)
                target = backing
            mouse = tuple(round(coord / factor) for coord in pg.mouse.get_pos())
            app.pump()
            app.draw(target, (mouse[0], mouse[1]))
            if target is not window:
                pg.transform.scale(target, window.get_size(), window)
            pg.display.flip()
            for e in pg.event.get():
                pos = (
                    (round(e.pos[0] / factor), round(e.pos[1] / factor))
                    if hasattr(e, "pos")
                    else (mouse[0], mouse[1])
                )
                app.event(e, pos)
            timer.tick(60)
    finally:
        app.worker.close()
        app.graph.close()
        glyph.cache_clear()
        font.cache_clear()
        pg.quit()
