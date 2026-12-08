"""Daily measurements rendered as native charts with explicit units and missing observations."""

import math
from dataclasses import dataclass

import pygame as pg

from .theme import BLUE, BORDER, GOLD, GREEN, MUTED, TEXT, VILLAGE, Canvas
from .view import View

GROUPS = {
    "Villages": ("Population", "Food stores", "Water stores", "Inventory inequality"),
    "Economy": ("Harvest", "Survival consumption", "Goods traded", "Cross-village goods"),
    "Cooperation": ("Completed trades", "Gifts", "Cooperative actions", "Cross-village interactions"),
    "Networks": ("Density", "Cross-village edges", "Communities", "Village assortativity"),
    "Inference": ("Provider attempts", "Estimated cost", "Input tokens", "Output tokens"),
    "Wealth": ("Market-valued wealth", "Coin balances", "Coin spending", "Coin inequality"),
    "Growth": ("Births", "Dependent children", "Founder survival", "Average reputation"),
}
REGIONAL = {
    "Food stores": ("food", "units held"),
    "Water stores": ("water", "units held"),
    "Inventory inequality": ("gini", "Gini coefficient"),
    "Harvest": ("production", "units / day"),
    "Survival consumption": ("consumption", "units / day"),
    "Goods traded": ("volume", "goods sent / day"),
    "Cross-village goods": ("cross_volume", "goods sent / day"),
    "Completed trades": ("trades", "trades / day"),
    "Gifts": ("gifts", "gifts sent / day"),
    "Cooperative actions": ("cooperation", "actions / day"),
    "Market-valued wealth": ("market_wealth", "coins + priced goods, in coins"),
    "Coin balances": ("cash", "coins held by living residents"),
    "Coin spending": ("coin_spending", "coins paid for goods / day"),
    "Coin inequality": ("cash_gini", "Gini coefficient"),
    "Births": ("births", "births / day"),
    "Dependent children": ("children", "living children"),
    "Founder survival": ("founder_survival", "share of founding residents alive"),
    "Average reputation": ("reputation", "points per living resident"),
}
NETWORK = {
    "Density": "density",
    "Cross-village edges": "cross_edges",
    "Communities": "communities",
    "Village assortativity": "village_assortativity",
}
USAGE = {
    "Provider attempts": ("calls", "attempts, cumulative"),
    "Estimated cost": ("estimated_usd", "USD, cumulative"),
    "Input tokens": ("input_tokens", "tokens, cumulative"),
    "Output tokens": ("output_tokens", "tokens, cumulative"),
}


@dataclass
class Series:
    name: str
    color: str
    values: list[float | None]


def series(title: str, days: list[dict], layer_filter: str = "All layers") -> tuple[str, list[Series]]:
    if title == "Population":
        return "living residents", [
            Series(v, color, [d["population"].get(v, 0) for d in days]) for v, color in VILLAGE.items()
        ]
    if title in REGIONAL:
        key, unit = REGIONAL[title]
        result = []
        for village, color in VILLAGE.items():
            values = []
            for day in days:
                row = day["villages"].get(village)
                if key == "production":
                    value = sum(day["production_by_region"][village].values())
                elif row is None:
                    value = None
                elif key in ("food", "water"):
                    value = row["inventory"].get(key, 0)
                else:
                    value = row.get(key)
                values.append(value)
            result.append(Series(village, color, values))
        return unit, result
    if title in NETWORK:
        field = NETWORK[title]
        if layer_filter != "All layers":
            layer = layer_filter.lower()
            if field == "village_assortativity":
                return "whole-network coefficient", [
                    Series(layer_filter, GOLD, [d["networks"][layer][field] for d in days])
                ]
            unit = {
                "density": "within-village density",
                "cross_edges": "outgoing cross-village edges",
                "communities": "communities with a village member",
            }[field]
            return unit, [
                Series(
                    v,
                    c,
                    [d["villages"].get(v, {}).get("networks", {}).get(layer, {}).get(field) for d in days],
                )
                for v, c in VILLAGE.items()
            ]
        result = []
        for layer, color in (("social", GREEN), ("economic", GOLD), ("information", BLUE)):
            values = [d["networks"][layer][field] for d in days]
            if field == "communities":
                values = [len(value) for value in values]
            result.append(Series(layer.title(), color, values))
        return ("coefficient" if field in ("density", "village_assortativity") else "count"), result
    if title == "Cross-village interactions":
        return "events / day", [
            Series("Both villages", GOLD, [d["cross_village_interactions"] for d in days])
        ]
    field, unit = USAGE[title]
    by_village = [
        Series(v, c, [d["villages"].get(v, {}).get("llm", {}).get(field) for d in days])
        for v, c in VILLAGE.items()
    ]
    return unit, [Series("Run total", GOLD, [d["llm"][field] for d in days]), *by_village]


def number(value: float | None) -> str:
    if value is None:
        return "N/A"
    if value == 0:
        return "0"
    if abs(value) < 0.001:
        return f"{value:.2g}"
    if abs(value) >= 10000:
        return f"{value:,.0f}"
    return f"{value:.3f}".rstrip("0").rstrip(".")


class AnalyticsScreen:
    def __init__(self) -> None:
        self.group = "Villages"
        self.layer_filter = "All layers"
        self.cache_key: tuple = ()
        self.charts: dict[str, tuple[str, list[Series]]] = {}
        self.timeline = pg.Rect(0, 0, 0, 0)
        self.target: int | None = None

    def draw(self, c: Canvas, r: pg.Rect, v: View) -> None:
        history = v.values["history"]
        key = (v.frame.run_id, len(history), v.past, self.group, self.layer_filter)
        if key != self.cache_key:
            self.charts = {title: series(title, history, self.layer_filter) for title in GROUPS[self.group]}
            self.cache_key = key
        x = r.x
        for title in GROUPS:
            w = max(77, len(title) * 8 + 20)
            c.button(pg.Rect(x, r.y, w, 30), title, "group/" + title, self.group == title)
            x += w + 5
        chart_offset = 42
        if self.group == "Networks":
            c.button(pg.Rect(r.x, r.y + 38, 152, 28), self.layer_filter + "  ›", "chart_layer")
            chart_offset = 76
        if not v.past:
            c.button(pg.Rect(r.right - 308, r.y, 116, 30), "Export Recap", "recap")
            c.button(pg.Rect(r.right - 186, r.y, 90, 30), "Export CSV", "csv")
            c.button(pg.Rect(r.right - 90, r.y, 90, 30), "Export JSON", "json")
        w = (r.w - 12) // 2
        h = (r.h - 78 - chart_offset) // 2
        hover = []
        for j, (title, (unit, lines)) in enumerate(self.charts.items()):
            box = pg.Rect(r.x + (j % 2) * (w + 12), r.y + chart_offset + (j // 2) * (h + 10), w, h)
            hover += self._chart(c, box, title, unit, lines, history)
        bar = pg.Rect(r.x, r.bottom - 55, r.w, 55)
        c.panel(bar)
        c.label("Recorded timeline", bar.x + 13, bar.y + 7)
        c.text(f"Tick {v.frame.tick} of {v.frame.live_tick}", bar.x + 13, bar.y + 25, 13, MUTED)
        self.timeline = pg.Rect(bar.x + 164, bar.y + 12, bar.w - 455, 32)
        mid = self.timeline.centery
        pg.draw.line(c.s, BORDER, (self.timeline.x, mid), (self.timeline.right, mid), 3)
        selected = self.target if self.target is not None else v.frame.tick
        selected = min(v.frame.live_tick, selected)
        pos = self.timeline.x + int(self.timeline.w * selected / max(1, v.frame.live_tick))
        pg.draw.line(c.s, GOLD, (self.timeline.x, mid), (pos, mid), 3)
        pg.draw.circle(c.s, GOLD, (pos, mid), 6)
        c.button(pg.Rect(bar.right - 260, mid - 15, 154, 30), f"Inspect tick {selected}", "inspect_time")
        c.button(pg.Rect(bar.right - 100, mid - 15, 86, 30), "Live state", "live", not v.past)
        if self.timeline.collidepoint(c.mouse):
            hover = [f"Tick {self._tick(c.mouse[0], v)}"]
        c.tooltip(hover)

    def _tick(self, x: int, v: View) -> int:
        return round(max(0, min(1, (x - self.timeline.x) / max(1, self.timeline.w))) * v.frame.live_tick)

    def _chart(
        self, c: Canvas, r: pg.Rect, title: str, unit: str, lines: list[Series], history: list[dict]
    ) -> list[str]:
        c.panel(r)
        c.text(title, r.x + 16, r.y + 11, 21, TEXT, "serif")
        c.text(unit, r.x + 17, r.y + 40, 13, MUTED)
        legend_x = r.x + 18
        for line in lines:
            pg.draw.line(c.s, line.color, (legend_x, r.bottom - 20), (legend_x + 13, r.bottom - 20), 3)
            c.text(line.name, legend_x + 18, r.bottom - 30, 13, MUTED)
            legend_x += len(line.name) * 7 + 31
        values = [val for line in lines for val in line.values if val is not None]
        if not values:
            c.text(
                "Available after the first completed day."
                if not history
                else "Unavailable for these checkpoints.",
                r.x + 17,
                r.centery,
                15,
                MUTED,
            )
            return []
        chart = pg.Rect(r.x + 67, r.y + 68, r.w - 93, max(25, r.h - 126))
        low = min(0.0, min(values))
        high = max(values)
        if title == "Village assortativity":
            low, high = -1.0, 1.0
        elif title in ("Density", "Inventory inequality"):
            low, high = 0.0, 1.0
        elif high == low:
            high = low + 1
        for j in range(3):
            y = chart.bottom - j * chart.h // 2
            c.rule(chart.x, y, chart.w)
            c.text(number(low + (high - low) * j / 2), r.x + 9, y - 8, 12, MUTED, "mono", width=55)

        def point(j: int, val: float) -> tuple[int, int]:
            return (
                chart.x + round(chart.w * j / max(1, len(history) - 1)),
                chart.bottom - round(chart.h * (val - low) / (high - low)),
            )

        for index, line in enumerate(lines):
            last = None
            for j, val in enumerate(line.values):
                if val is None or not math.isfinite(val):
                    last = None
                    continue
                pt = point(j, val)
                if last:
                    pg.draw.line(c.s, line.color, last, pt, 2)
                if len(history) < 70:
                    pg.draw.circle(c.s, line.color, pt, 4 - index)
                last = pt
        c.text(f"Day {history[0]['day']}", chart.x, chart.bottom + 3, 12, MUTED)
        if len(history) > 1:
            c.text(f"Day {history[-1]['day']}", chart.right - 43, chart.bottom + 3, 12, MUTED)
        if chart.collidepoint(c.mouse):
            j = round((c.mouse[0] - chart.x) / chart.w * (len(history) - 1))
            px = point(j, low)[0]
            pg.draw.line(c.s, MUTED, (px, chart.y), (px, chart.bottom))
            return [
                f"Day {history[j]['day']} · {unit}",
                *[f"{s.name}   {number(s.values[j])}" for s in lines],
            ]
        return []

    def action(self, key: str, v: View) -> None:
        if key == "chart_layer":
            layers = ("All layers", "Social", "Economic", "Information")
            self.layer_filter = layers[(layers.index(self.layer_filter) + 1) % len(layers)]
        elif key.startswith("group/"):
            self.group = key.split("/")[1]

    def event(self, e: pg.event.Event, pos: tuple[int, int], v: View) -> None:
        if e.type == pg.MOUSEBUTTONDOWN and e.button == 1 and self.timeline.collidepoint(pos):
            self.target = self._tick(pos[0], v)
