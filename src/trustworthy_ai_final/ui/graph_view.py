"""Interactive directed graph explorer, with node and edge evidence inspection."""

import math
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace

import networkx as nx
import pygame as pg

from .graph_model import LAYERS, LAYOUTS, METRIC_KEY, SIZE_METRICS, Filters, Projection, project
from .theme import BLUE, BORDER, DEEP, GOLD, GREEN, INK, MUTED, RED, TEXT, VILLAGE, Canvas, font, wrapped
from .view import View, event_text

UNITS = {"social": "interactions", "economic": "units transferred", "information": "messages"}
COMMUNITY_COLORS = (GOLD, BLUE, GREEN, RED, "#B79ABF", "#92C6BE")


class GraphScreen:
    def __init__(self) -> None:
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="graph-layout")
        self.future: Future | None = None
        self.request: tuple = ()
        self.ready: tuple = ()
        self.displayed: tuple = ()
        self.model: Projection | None = None
        self.filters = Filters()
        self.layout = LAYOUTS[0]
        self.size = "Uniform"
        self.labels = self.arrows = True
        self.communities = self.expanded = False
        self.zoom = 1.0
        self.pan = pg.Vector2()
        self.coordinates: dict[int, tuple[float, float]] = {}
        self.pixels: dict[int, tuple[pg.Vector2, int]] = {}
        self.segments: list[tuple[int, int, pg.Vector2, pg.Vector2]] = []
        self.edge: tuple[int, int] | None = None
        self.drag_node: int | None = None
        self.drag_point: tuple[int, int] | None = None
        self.query = ""
        self.typing = False
        self.plot = pg.Rect(0, 0, 0, 0)
        self.inspect = pg.Rect(0, 0, 0, 0)
        self.controls = pg.Rect(0, 0, 0, 0)
        self.control_offset = 0
        self.scroll = 0
        self.hover: list[str] = []
        self.generation = 0
        self.failure = ""

    def close(self) -> None:
        self.pool.shutdown(wait=True, cancel_futures=True)

    def _node_values(self, v: View, model: Projection, *, for_ranking: bool = False) -> dict | None:
        if self.size in ("Reputation", "Cash"):
            field = self.size.lower()
            return {
                i: a["reputation"] if field == "reputation" else a["inventory"].get("coin", 0)
                for i in model.graph
                if "market_wealth" in (a := v.residents[i])
            }
        ranking = METRIC_KEY.get(self.size, "degree_centrality" if for_ranking else "")
        return model.metrics.get(ranking)

    def _refresh(self, v: View) -> None:
        key = (v.frame.run_id, v.frame.tick, self.filters, self.layout, self.generation)
        if self.displayed and (
            self.displayed[0] != key[0] or self.displayed[1] > key[1] or self.displayed[2] != self.filters
        ):
            self.model = None
            if self.displayed[0] != key[0]:
                self.coordinates.clear()
            self.displayed = ()
        if self.future and self.future.done():
            try:
                model = self.future.result()
                if self.request[:1] == key[:1] and self.request[1] <= key[1] and self.request[2:] == key[2:]:
                    self.displayed = self.request
                    self.model = model
                    if self.edge and not model.graph.has_edge(*self.edge):
                        self.edge = None
                    self.failure = ""
            except (nx.NetworkXException, ArithmeticError, ValueError) as error:
                self.model = None
                self.failure = f"Graph unavailable · {type(error).__name__}"
            self.ready = self.request
            self.future = None
        if self.ready != key and self.future is None:
            same_run = self.ready[:1] == key[:1]
            prev = self.model if same_run and self.ready[-1:] == key[-1:] else None
            if prev:
                prev = replace(prev, positions=prev.positions.copy())
            if not same_run:
                self.coordinates.clear()
            if not same_run or self.ready[2:3] != key[2:3]:
                self.model = None
            self.future = self.pool.submit(
                project, v, self.filters, self.layout, prev, self.coordinates.copy() if prev else {}
            )
            self.request = key

    def draw(self, c: Canvas, r: pg.Rect, v: View) -> None:
        self._refresh(v)
        toolbar = pg.Rect(r.x, r.y, r.w, 45)
        c.panel(toolbar)
        x = r.x + 10
        for layer in LAYERS:
            c.button(
                pg.Rect(x, r.y + 7, 100, 31), layer.title(), "layer/" + layer, self.filters.layer == layer
            )
            x += 106
        search = pg.Rect(r.right - 320, r.y + 7, 200, 31)
        c.button(
            search,
            (self.query + "|" if self.typing else self.query) or "Search resident…",
            "search",
            self.typing,
        )
        c.button(
            pg.Rect(r.right - 110, r.y + 7, 100, 31),
            "Show panels" if self.expanded else "Expand graph",
            "expand",
        )
        y = r.y + 55
        panel_width = 191
        right_w = min(280, max(216, r.w // 5))
        self.plot = pg.Rect(
            r.x if self.expanded else r.x + panel_width + 10,
            y,
            r.w if self.expanded else r.w - panel_width - right_w - 20,
            r.bottom - y,
        )
        self.inspect = (
            pg.Rect(r.right - right_w, y, right_w, r.bottom - y) if not self.expanded else pg.Rect(0, 0, 0, 0)
        )
        if not self.expanded:
            self.controls = pg.Rect(r.x, y, panel_width, r.bottom - y)
            c.panel(self.controls)
            height = 550 if self.filters.layer == "information" else 518
            self.control_offset = max(0, min(self.control_offset, height - self.controls.h))
            with c.clip(self.controls):
                self._controls(c, self.controls.move(0, -self.control_offset))
            self._inspector(c, v)
        self._plot(c, v)
        if self.hover:
            c.tooltip(self.hover)

    def _controls(self, c: Canvas, r: pg.Rect) -> None:
        x, y, w = r.x + 12, r.y + 14, r.w - 24
        c.label("Village filter", x, y)
        y += 24
        for village in VILLAGE:
            c.button(pg.Rect(x, y, w, 29), village, "village/" + village, village in self.filters.villages)
            y += 34
        c.button(pg.Rect(x, y, w, 29), "Cross-village only", "cross", self.filters.cross)
        y += 46
        c.label("Minimum edge weight", x, y)
        y += 23
        c.button(pg.Rect(x, y, 34, 27), "−", "less")
        c.text(self.filters.minimum, x + 50, y + 2, 16, GOLD, "mono")
        c.button(pg.Rect(x + w - 34, y, 34, 27), "+", "more")
        y += 32
        c.text(UNITS[self.filters.layer], x, y, 13, MUTED)
        y += 28
        c.rule(x, y, w)
        y += 13
        for label, value, action in (("Layout", self.layout, "layout"), ("Node size", self.size, "size")):
            c.label(label, x, y)
            c.button(pg.Rect(x, y + 21, w, 29), value + "  ›", action)
            y += 60
        for title, key, on in (
            ("Node labels", "labels", self.labels),
            ("Direction arrows", "arrows", self.arrows),
            ("Community rings", "communities", self.communities),
        ):
            c.button(pg.Rect(x, y, w, 27), title, key, on)
            y += 32
        if self.filters.layer == "information":
            c.button(pg.Rect(x, y, w, 27), "Last simulated day", "recent", self.filters.recent)
            y += 32
        c.button(pg.Rect(x, y + 5, w, 29), "Reset layout", "reset_graph")

    def _plot(self, c: Canvas, v: View) -> None:
        r = self.plot
        c.panel(r, DEEP)
        self.pixels.clear()
        self.segments.clear()
        self.hover = []
        model = self.model
        if not model:
            c.text(self.failure or "Preparing graph…", r.x + 20, r.y + 18, 16, MUTED)
            return
        g = model.graph
        metric = self._node_values(v, model) or {}
        offset = max(0, -min(metric.values(), default=0))
        max_value = max(metric.values(), default=0) + offset
        centers = (
            {i: j for j, group in enumerate(model.metrics["communities"]) for i in group}
            if self.communities
            else {}
        )
        selected = v.selected if v.selected in g else None
        neighbors = {*g.predecessors(selected), *g.successors(selected), selected} if selected else set()
        with c.clip(r.inflate(-2, -2)):
            for x in range(r.x + 16, r.right, 38):
                for y in range(r.y + 16, r.bottom, 38):
                    c.s.set_at((x, y), BORDER)
            for i in g:
                target = pg.Vector2(model.positions[i])
                current = pg.Vector2(self.coordinates.get(i, target)).lerp(target, 0.18)
                self.coordinates[i] = (current.x, current.y)
                p = self._pixel(current)
                radius = round(
                    (
                        (14 if len(g) <= 60 else 8)
                        + (7 * (metric.get(i, 0) + offset) / max_value if max_value else 0)
                    )
                    * min(1.45, self.zoom**0.35)
                )
                self.pixels[i] = (p, max(4, radius))
            for s, t, edge in g.edges(data=True):
                a, ra = self.pixels[s]
                b, rb = self.pixels[t]
                delta = b - a
                if delta.length() < ra + rb + 2:
                    continue
                unit = delta.normalize()
                mid = (a + b) / 2
                if g.has_edge(t, s):
                    mid += pg.Vector2(-unit.y, unit.x) * min(14, delta.length() * 0.14)
                start = a + (mid - a).normalize() * ra
                end = b + (mid - b).normalize() * rb
                cross = g.nodes[s]["village"] != g.nodes[t]["village"]
                trust = edge.get("trust")
                color = (
                    RED
                    if trust is not None and trust < 0
                    else GREEN
                    if trust is not None and trust > 0
                    else GOLD
                    if cross or self.filters.layer == "economic"
                    else BLUE
                    if self.filters.layer == "information"
                    else MUTED
                )
                if self.edge == (s, t):
                    color = TEXT
                elif selected and selected not in (s, t):
                    color = BORDER
                thickness = min(7, 1 + int(math.log2(max(1, edge["weight"]))))
                pg.draw.lines(c.s, color, False, [start, mid, end], thickness)
                if cross:
                    pg.draw.circle(c.s, GOLD, mid, 3)
                if self.arrows:
                    back = mid - end
                    if back.length() > 0:
                        back.scale_to_length(7 + thickness)
                        normal = pg.Vector2(-back.y, back.x) * 0.42
                        pg.draw.polygon(c.s, color, [end, end + back + normal, end + back - normal])
                self.segments.extend(((s, t, start, mid), (s, t, mid, end)))
            for i, (p, radius) in self.pixels.items():
                if not r.inflate(60, 60).collidepoint(p):
                    continue
                agent = v.residents[i]
                lit = not selected or i in neighbors
                match = bool(self.query.strip() and self.query.casefold() in v.name(i).casefold())
                color = VILLAGE[agent["home"]] if lit or match else "#56605F"
                pg.draw.circle(c.s, INK, p, radius + 2)
                pg.draw.circle(c.s, color, p, radius)
                fill = (
                    ("#34483A" if agent["home"] == "Buryport" else "#314453")
                    if lit and agent["health"]
                    else INK
                )
                pg.draw.circle(c.s, fill, p, radius - 1)
                if self.communities and i in centers:
                    pg.draw.circle(
                        c.s, COMMUNITY_COLORS[centers[i] % len(COMMUNITY_COLORS)], p, radius + 3, 1
                    )
                if selected == i or match:
                    pg.draw.circle(c.s, GOLD, p, radius + 5, 2)
                if self.labels and (lit or match):
                    label = v.name(i).removeprefix("Resident ")
                    c.text(
                        label,
                        round(p.x) - font(13, "mono").size(label)[0] // 2,
                        round(p.y) - font(13, "mono").get_height() // 2
                        if radius >= 12
                        else round(p.y) + radius + 3,
                        13,
                        TEXT if lit else color,
                        "mono",
                    )
            c.label(f"{self.filters.layer} network   /   Tick {self.displayed[1]}", r.x + 14, r.y + 11)
            if self.layout == "Village clusters":
                for village, center in (("Buryport", -0.51), ("Greylock", 0.51)):
                    if village in self.filters.villages:
                        anchor = self._pixel(pg.Vector2(center, -1.0))
                        c.text(
                            village,
                            round(anchor.x) - font(18, "serif").size(village)[0] // 2,
                            round(anchor.y) - 8,
                            18,
                            VILLAGE[village],
                            "serif",
                        )
            if not g.number_of_edges():
                c.text(
                    "No connections match these filters." if g else "No residents match these filters.",
                    r.x + 14,
                    r.y + 34,
                    14,
                    MUTED,
                )
            c.text(
                "Width · " + UNITS[self.filters.layer] + "     Gold marker · cross-village",
                r.x + 12,
                r.bottom - 25,
                12,
                MUTED,
                width=r.w - 24,
            )
        if r.collidepoint(c.mouse) and not self.drag_point:
            node, edge_id = self._hit(c.mouse)
            if node:
                resident = v.residents[node]
                self.hover = [
                    v.name(node),
                    resident["home"],
                    f"{g.in_degree(node)} incoming · {g.out_degree(node)} outgoing",
                ]
            elif edge_id:
                self.hover = self._edge_lines(v, edge_id)[:7]

    def _pixel(self, point: pg.Vector2) -> pg.Vector2:
        return (
            pg.Vector2(self.plot.center)
            + self.pan
            + pg.Vector2(point.x * self.plot.w * 0.43, point.y * self.plot.h * 0.39) * self.zoom
        )

    def _hit(self, pos: tuple[int, int]) -> tuple[int | None, tuple[int, int] | None]:
        mouse = pg.Vector2(pos)
        for i, (p, radius) in self.pixels.items():
            if mouse.distance_to(p) <= radius + 5:
                return i, None
        best = 7.0
        found = None
        for s, t, a, b in self.segments:
            line = b - a
            fraction = max(0, min(1, (mouse - a).dot(line) / max(0.001, line.length_squared())))
            distance = mouse.distance_to(a + line * fraction)
            if distance < best:
                best, found = distance, (s, t)
        return None, found

    def _edge_lines(self, v: View, edge: tuple[int, int]) -> list[str]:
        assert self.model
        s, t = edge
        attrs = self.model.graph[s][t]
        lines = [v.name(s) + " → " + v.name(t), f"{attrs['weight']} {UNITS[self.filters.layer]}"]
        for key, val in attrs.items():
            if key not in ("weight", "message_ids") and val != {}:
                info = (
                    ", ".join(f"{item} {n}" for item, n in val.items()) if isinstance(val, dict) else str(val)
                )
                lines.append(f"{key.replace('_', ' ').title()}   {info}")
        return lines

    def _inspector(self, c: Canvas, v: View) -> None:
        r = self.inspect
        c.panel(r)
        model = self.model
        if not model:
            return
        m, g = model.metrics, model.graph
        x, y, w = r.x + 14, r.y + 12, r.w - 28
        c.text("Network measures", x, y, 21, TEXT, "serif")
        y += 38
        assort = m["village_assortativity"]
        for label, value in (
            ("Residents", len(g)),
            ("Directed edges", m["edges"]),
            ("Density", f"{m['density']:.3f}"),
            ("Cross-village edges", m["cross_edges"]),
            ("Groups incl. isolates", len(m["communities"])),
            ("Village assortativity", "N/A" if assort is None else f"{assort:.3f}"),
        ):
            c.text(label, x, y, 14, MUTED)
            c.text(value, r.right - 64, y, 14, TEXT, "mono")
            y += 23
        c.rule(x, y + 4, w)
        y += 17
        civic_size = self.size in ("Reputation", "Cash")
        ranking = self._node_values(v, model, for_ranking=True)
        c.label((self.size if self.size != "Uniform" else "Degree") + " ranking", x, y)
        y += 23
        if g.number_of_edges() and ranking is None:
            c.text("N/A · did not converge", x, y, 14, MUTED)
            y += 25
        elif ranking and (civic_size or g.number_of_edges()):
            for i, score in sorted(ranking.items(), key=lambda kv: (-kv[1], kv[0]))[:3]:
                c.text(v.name(i), x, y, 14, VILLAGE[v.residents[i]["home"]])
                c.text(f"{score:d}" if civic_size else f"{score:.3f}", r.right - 64, y, 13, TEXT, "mono")
                c.hit(pg.Rect(x, y, w, 21), f"select/{i}")
                y += 23
        else:
            c.text("No civic data." if civic_size else "No observed interactions.", x, y, 14, MUTED)
            y += 25
        c.rule(x, y, w)
        y += 14
        lines = []
        if self.edge and g.has_edge(*self.edge):
            c.label("Selected edge", x, y)
            lines = self._edge_lines(v, self.edge)
            s, t = self.edge
            layer = self.filters.layer
            if layer == "economic":
                if jobs := g[s][t].get("jobs"):
                    lines.append(f"{jobs} completed paid jobs")
                lines += [
                    f"T{e['tick']} · {e['quantity']} {e['item']} · "
                    + ("gift" if e["proposal"] is None else "trade")
                    for e in v.values["transfers"]
                    if (e["sender"], e["recipient"]) == (s, t)
                ]
            elif layer == "information":
                ids = set(g[s][t]["message_ids"])
                lines += [f"T{e['tick']} · {e['text']}" for e in v.values["messages"] if e["id"] in ids]
            else:
                lines += [
                    f"T{e['tick']} · {event_text(v, e)}"
                    for e in v.values["interactions"]
                    if {e["actor"], e["target"]} == {s, t}
                ]
        elif v.selected in g:
            i = v.selected
            c.label("Selected resident", x, y)
            c.button(pg.Rect(r.right - 77, y - 5, 63, 25), "Profile", "profile")
            lines = [
                v.name(i),
                f"{g.in_degree(i)} incoming · {g.out_degree(i)} outgoing",
                *[
                    f"{k}   {m[field][i]:.3f}" if m[field] else f"{k}   N/A"
                    for k, field in METRIC_KEY.items()
                ],
            ]
        else:
            c.label("Inspection", x, y)
            lines = ["Select a resident or connection to inspect its records."]
        if self.filters.layer == "information":
            lines.append(
                "Messages record transmission. Verification of subsequent propagation is unavailable."
            )
        y += 24
        details = pg.Rect(x, y, w, max(1, r.bottom - y - 10))
        chunks = [part for line in lines for part in wrapped(line, w, 14)]
        self.scroll = max(0, min(self.scroll, len(chunks) - max(1, details.h // 21)))
        with c.clip(details):
            for j, line in enumerate(chunks[self.scroll : self.scroll + details.h // 21 + 1]):
                c.text(line, x, y + j * 21, 14, GOLD if j + self.scroll == 0 else TEXT)

    def action(self, key: str, v: View) -> None:
        self.typing = key == "search"
        if key.startswith("layer/"):
            self.filters = replace(self.filters, layer=key.split("/")[1])
            self.edge = None
        elif key.startswith("village/"):
            village = key.split("/")[1]
            self.filters = replace(
                self.filters,
                villages=tuple(n for n in VILLAGE if (n in self.filters.villages) != (n == village)),
            )
        elif key in ("less", "more"):
            self.filters = replace(
                self.filters, minimum=max(1, self.filters.minimum + (1 if key == "more" else -1))
            )
        elif key == "recent":
            self.filters = replace(self.filters, recent=not self.filters.recent)
        elif key == "cross":
            self.filters = replace(self.filters, cross=not self.filters.cross)
        elif key == "labels":
            self.labels = not self.labels
        elif key == "arrows":
            self.arrows = not self.arrows
        elif key == "communities":
            self.communities = not self.communities
        elif key == "profile":
            v.tab = "Agents"
        elif key == "expand":
            self.expanded = not self.expanded
        elif key == "size":
            choices: tuple[str, ...] = SIZE_METRICS
            if any("market_wealth" in resident for resident in v.residents.values()):
                choices += ("Reputation", "Cash")
            self.size = (
                choices[(choices.index(self.size) + 1) % len(choices)] if self.size in choices else choices[0]
            )
        elif key == "layout":
            self.layout = LAYOUTS[(LAYOUTS.index(self.layout) + 1) % len(LAYOUTS)]
        elif key == "reset_graph":
            self.pan.update(0, 0)
            self.zoom = 1.0
            self.generation += 1
        elif key.startswith("select/"):
            v.selected = int(key.split("/")[1])
            self.edge = None
        self.scroll = 0

    def event(self, e: pg.event.Event, pos: tuple[int, int], v: View) -> None:
        if self.typing and e.type == pg.TEXTINPUT:
            self.query = (self.query + e.text)[:64]
        elif self.typing and e.type == pg.KEYDOWN:
            if e.key == pg.K_BACKSPACE:
                self.query = self.query[:-1]
            if e.key in (pg.K_ESCAPE, pg.K_RETURN):
                if e.key == pg.K_RETURN and self.model:
                    match = next(
                        (i for i in self.model.graph if self.query.casefold() in v.name(i).casefold()), None
                    )
                    if match:
                        v.selected, self.edge = match, None
                self.typing = False
        elif e.type == pg.MOUSEWHEEL:
            if not self.expanded and self.controls.collidepoint(pos):
                self.control_offset -= 24 * e.y
            if self.inspect.collidepoint(pos):
                self.scroll -= 3 * e.y
            if self.plot.collidepoint(pos):
                old = self.zoom
                self.zoom = max(0.3, min(5.0, old * 1.16 ** max(-8, min(8, e.y))))
                delta = pg.Vector2(pos) - self.plot.center
                self.pan = delta + (self.pan - delta) * (self.zoom / old)
        elif e.type == pg.MOUSEBUTTONDOWN and e.button in (1, 2, 3) and self.plot.collidepoint(pos):
            self.typing = False
            self.drag_point = pos
            self.drag_node, edge = self._hit(pos) if e.button == 1 else (None, None)
            if e.button == 1:
                v.selected, self.edge = self.drag_node, edge
                self.scroll = 0
        elif e.type == pg.MOUSEMOTION and self.drag_point:
            delta = pg.Vector2(pos) - self.drag_point
            if self.drag_node and self.model and self.drag_node in self.coordinates:
                i = self.drag_node
                x, y = self.coordinates[i]
                point = (
                    x + delta.x / (self.plot.w * 0.43 * self.zoom),
                    y + delta.y / (self.plot.h * 0.39 * self.zoom),
                )
                self.coordinates[i] = self.model.positions[i] = point
            else:
                self.pan += delta
            self.drag_point = pos
        elif e.type == pg.MOUSEBUTTONUP:
            self.drag_node = self.drag_point = None
