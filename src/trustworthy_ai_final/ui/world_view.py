"""Tile atlas, village balances and the committed event ledger."""

import math
import time
from collections import defaultdict

import pygame as pg

from .pixels import COLORS, building_art, resident_art, tile_art
from .theme import (
    BLUE,
    BORDER,
    DEEP,
    GOLD,
    GREEN,
    INK,
    MUTED,
    RED,
    RESOURCES,
    TEXT,
    VILLAGE,
    Canvas,
    font,
    wrapped,
)
from .view import View, clock_text, description, event_text

EVENT_GROUPS = {
    "Exchange": {
        "give",
        "accept_trade",
        "offer_trade",
        "propose_trade",
        "reject_trade",
        "post_job",
        "post_supply_job",
        "accept_job",
        "deliver_job",
        "job_refunded",
        "job_reopened",
    },
    "Messages": {
        "communicate",
        "propose_agreement",
        "accept_agreement",
        "organize_meeting",
        "schedule_meeting",
        "join_meeting",
        "speak_meeting",
        "leave_meeting",
    },
    "Harvest": {"gather", "consume", "craft", "build"},
    "Travel": {"move"},
    "Survival": {"rejected", "death", "environmental_shock", "harm"},
}
EVENT_COLORS = {"Exchange": GOLD, "Messages": BLUE, "Harvest": GREEN, "Travel": MUTED, "Survival": RED}


class WorldScreen:
    def __init__(self) -> None:
        self.labels = False
        self.activities = False
        self.overlay = False
        self.boundary = False
        self.follow = False
        self.scale = 36
        self.center = pg.Vector2()
        self.frame_key = ("", -1)
        self.previous: dict[int, pg.Vector2] = {}
        self.positions: dict[int, pg.Vector2] = {}
        self.changed = 0.0
        self.map_rect = pg.Rect(0, 0, 0, 0)
        self.feed_rect = pg.Rect(0, 0, 0, 0)
        self.feed_scroll = 0
        self.category = "All"
        self.board = ""
        self.drag: tuple[int, int] | None = None
        self.dragged = False
        self.targets: list[tuple[int, pg.Rect]] = []
        self.mini: pg.Surface | None = None
        self.mini_rect = pg.Rect(0, 0, 0, 0)
        self.background_key: tuple = ()
        self.background: pg.Surface | None = None
        self.feed_rows: list[dict] = []
        self.focus_requested = False

    def reset(self, v: View) -> None:
        a = v.frame.atlas
        self.center.update(
            sum(p[1] + 0.5 for p in a.centers) / len(a.centers),
            sum(p[2] + 0.5 for p in a.centers) / len(a.centers),
        )
        span = max(p[1] for p in a.centers) - min(p[1] for p in a.centers) + 10
        self.scale = max(8, min(46, self.map_rect.w // max(1, span)))
        self.follow = False

    def _update(self, v: View) -> None:
        key = v.frame.run_id, v.frame.tick
        if key == self.frame_key:
            return
        fresh = self.frame_key[0] != key[0]
        groups: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, a in v.residents.items():
            if a["health"]:
                groups[a["x"], a["y"]].append(i)
        points = {}
        for (x, y), ids in groups.items():
            cols = math.ceil(math.sqrt(len(ids)))
            rows = math.ceil(len(ids) / cols)
            for j, i in enumerate(ids):
                points[i] = pg.Vector2(x + (j % cols + 0.5) / cols, y + (j // cols + 0.5) / rows)
        self.previous = points.copy()
        if not fresh and self.frame_key[1] + 1 == key[1]:
            for i, point in points.items():
                old = self.positions.get(i)
                if old and (int(old.x), int(old.y)) != (int(point.x), int(point.y)):
                    self.previous[i] = old
        self.positions = points
        self.frame_key = key
        self.changed = time.monotonic()
        self.feed_rows = self._filtered(v)
        if fresh:
            self.reset(v)
            atlas = v.frame.atlas
            self.mini = pg.Surface((atlas.width, atlas.height))
            for i, tile in enumerate(atlas.tiles):
                self.mini.set_at((i % atlas.width, i // atlas.width), COLORS[tile.terrain])

    def _filtered(self, v: View) -> list[dict]:
        return [
            e for e in v.values["feed"] if self.category == "All" or e["kind"] in EVENT_GROUPS[self.category]
        ]

    def _pixel(self, point: pg.Vector2) -> pg.Vector2:
        return (point - self.center) * self.scale + self.map_rect.center

    def draw(self, c: Canvas, rect: pg.Rect, v: View) -> None:
        sidebar = min(310, rect.w // 4)
        left = pg.Rect(rect.x, rect.y, rect.w - sidebar - 12, rect.h)
        tools = pg.Rect(left.x, left.y, left.w, 40)
        feed_h = max(140, min(206, rect.h // 4))
        self.map_rect = pg.Rect(left.x, tools.bottom, left.w, left.h - tools.h - feed_h - 10)
        self.feed_rect = pg.Rect(left.x, self.map_rect.bottom + 10, left.w, feed_h)
        self._update(v)
        if self.focus_requested and v.selected in v.residents:
            agent = v.residents[v.selected]
            self.center.update(agent["x"] + 0.5, agent["y"] + 0.5)
            self.focus_requested = False
        c.panel(tools)
        c.label("Map layers", tools.x + 13, tools.y + 11)
        x = tools.x + 94
        for name, on, w in (
            ("Resources", self.overlay, 82),
            ("Boundaries", self.boundary, 88),
            ("Names", self.labels, 61),
            ("Activity", self.activities, 69),
        ):
            c.button(pg.Rect(x, tools.y + 6, w, 28), name, name, on)
            x += w + 5
        c.button(pg.Rect(tools.right - 89, tools.y + 6, 78, 28), "Recenter", "Recenter")
        self._map(c, v)
        self._feed(c, v)
        side = pg.Rect(left.right + 12, rect.y, sidebar, rect.h)
        if v.selected in v.residents:
            self._resident(c, side, v.residents[v.selected], v.name(v.selected))
        else:
            self._sidebar(c, side, v)
        if self.map_rect.collidepoint(c.mouse) and not self.drag and not self.mini_rect.collidepoint(c.mouse):
            for i, box in reversed(self.targets):
                if box.collidepoint(c.mouse):
                    agent = v.residents[i]
                    lines = [v.name(i), f"{agent['home']} · ({agent['x']}, {agent['y']})"]
                    if "action" in agent:
                        lines.append(description(agent["action"]))
                    c.tooltip(lines)
                    break

    def _map(self, c: Canvas, v: View) -> None:
        r, a = self.map_rect, v.frame.atlas
        elapsed = min(1, (time.monotonic() - self.changed) / 0.24)
        positions = {i: self.previous.get(i, p).lerp(p, elapsed) for i, p in self.positions.items()}
        if self.follow and v.selected in positions:
            self.center = positions[v.selected].copy()
        self.center.update(max(0, min(a.width, self.center.x)), max(0, min(a.height, self.center.y)))
        origin = self._pixel(pg.Vector2(0, 0))
        ox, oy = round(origin.x - r.x), round(origin.y - r.y)
        z = self.scale
        key = (v.frame.run_id, v.frame.tick, r.size, z, ox, oy)
        if key != self.background_key:
            self.background = pg.Surface(r.size)
            self.background.fill(DEEP)
            for y in range(max(0, -oy // z), min(a.height, (r.h - oy) // z + 1)):
                for x in range(max(0, -ox // z), min(a.width, (r.w - ox) // z + 1)):
                    tile = a.tiles[y * a.width + x]
                    mask = 0
                    if tile.terrain == "riverbank":
                        for bit, (dx, dy) in enumerate(
                            ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
                        ):
                            nx, ny = x + dx, y + dy
                            if (
                                0 <= nx < a.width
                                and 0 <= ny < a.height
                                and a.tiles[ny * a.width + nx].terrain == "riverbank"
                            ):
                                mask |= 1 << bit
                    terrain = tile.terrain
                    if terrain == "farmland":
                        stock = v.values["deposits"].get(str(y * a.width + x), {})
                        if stock.get("food", dict(tile.deposits).get("food", 0)) == 0:
                            terrain = "fallow"
                    art = tile_art(terrain, tile.village == "Greylock", (x * 7 + y * 11) % 6, z, mask)
                    self.background.blit(art, (ox + x * z, oy + y * z))
            self.background_key = key
        assert self.background
        c.s.blit(self.background, r)
        self.targets.clear()
        with c.clip(r):
            if self.overlay:
                for y in range(max(0, -oy // z), min(a.height, (r.h - oy) // z + 1)):
                    for x in range(max(0, -ox // z), min(a.width, (r.w - ox) // z + 1)):
                        index = y * a.width + x
                        deposits = dict(a.tiles[index].deposits) | v.values["deposits"].get(str(index), {})
                        for j, (name, amount) in enumerate(deposits.items()):
                            if amount > 0:
                                marker = (
                                    r.x + ox + x * z + 3 + j * max(3, z // 5),
                                    r.y + oy + (y + 1) * z - 4,
                                )
                                pg.draw.circle(c.s, INK, marker, max(2, z // 12) + 1)
                                pg.draw.circle(c.s, RESOURCES[name], marker, max(1, z // 12))
            for b in v.values["structures"]:
                x, y = b["x"], b["y"]
                box = pg.Rect(r.x + ox + x * z, r.y + oy + y * z, z, z)
                if box.colliderect(r):
                    c.s.blit(building_art(b["kind"], a.tiles[y * a.width + x].village == "Greylock", z), box)
            if self.boundary or not a.access:
                x = r.x + ox + (a.width // 2) * z
                for y in range(max(r.y, r.y + oy), min(r.bottom, r.y + oy + a.height * z), 12):
                    pg.draw.line(c.s, GOLD if a.access else RED, (x, y), (x, y + 6), 2)
            for i, point in sorted(positions.items(), key=lambda entry: entry[1].y):
                p = self._pixel(point)
                sprite = resident_art(i, v.residents[i]["home"], max(11, min(39, int(z * 0.8))))
                box = sprite.get_rect(center=(round(p.x), round(p.y)))
                if not box.colliderect(r):
                    continue
                if v.selected == i:
                    pg.draw.ellipse(c.s, GOLD, box.inflate(7, 4), 2)
                c.s.blit(sprite, box)
                self.targets.append((i, box))
                if self.labels or self.activities:
                    tags = [v.name(i)] if self.labels else []
                    if self.activities and "action" in v.residents[i]:
                        tags.append(v.residents[i]["action"]["kind"].replace("_", " "))
                    if tags:
                        self._tag(c, " · ".join(tags), box.centerx, box.top - 17, 12, TEXT)
            for village, x, y in a.centers:
                pos = self._pixel(pg.Vector2(x + 0.5, y - 1.55))
                self._tag(c, village, round(pos.x), round(pos.y) - 15, 16, VILLAGE[village])
            if a.meeting_place:
                mx, my = a.meeting_place
                pos = self._pixel(pg.Vector2(mx + 0.5, my + 1.15))
                self._tag(
                    c,
                    "Meeting place" if a.access else "Meeting place · crossing closed",
                    round(pos.x),
                    round(pos.y),
                    13,
                    GOLD,
                )
            if self.mini:
                mw = min(104, r.w // 7)
                mh = max(18, min(80, round(mw * a.height / a.width)))
                mini = pg.Rect(r.right - mw - 12, r.y + 12, mw, mh)
                self.mini_rect = mini
                pg.draw.rect(c.s, INK, mini.inflate(6, 6))
                c.s.blit(pg.transform.scale(self.mini, mini.size), mini)
                with c.clip(mini):
                    viewport = pg.Rect(
                        mini.x - ox / z / a.width * mw,
                        mini.y - oy / z / a.height * mh,
                        r.w / z / a.width * mw,
                        r.h / z / a.height * mh,
                    )
                    pg.draw.rect(c.s, TEXT, viewport, 1)
            self._tile_readout(c, v, ox, oy)
            units = max(1, 90 // z)
            scale_box = pg.Rect(r.right - units * z - 22, r.bottom - 36, units * z + 14, 28)
            pg.draw.rect(c.s, INK, scale_box, border_radius=2)
            c.text(f"{units} tile" + ("s" if units > 1 else ""), scale_box.x + 7, scale_box.y, 12, TEXT)
            pg.draw.line(
                c.s,
                TEXT,
                (scale_box.x + 7, scale_box.bottom - 6),
                (scale_box.right - 7, scale_box.bottom - 6),
                2,
            )
        pg.draw.rect(c.s, BORDER, r, 1)

    @staticmethod
    def _tag(c: Canvas, text: str, x: int, y: int, size: int, color: str) -> None:
        w, h = font(size, "bold").size(text)
        rect = pg.Rect(x - w // 2 - 7, y, w + 14, h + 3)
        pg.draw.rect(c.s, INK, rect, border_radius=2)
        c.text(text, rect.x + 7, y, size, color, "bold")

    def _tile_readout(self, c: Canvas, v: View, ox: int, oy: int) -> None:
        r, a = self.map_rect, v.frame.atlas
        x = (c.mouse[0] - r.x - ox) // self.scale
        y = (c.mouse[1] - r.y - oy) // self.scale
        line = "Drag to pan   ·   Wheel to zoom"
        if r.collidepoint(c.mouse) and 0 <= x < a.width and 0 <= y < a.height:
            index = y * a.width + x
            tile = a.tiles[index]
            amounts = v.values["deposits"].get(str(index), {})
            line = f"{x}, {y}   ·   {tile.terrain.title()}   ·   " + (
                "Blocked" if not tile.cost else f"Move cost {tile.cost}"
            )
            if self.overlay:
                line += "   ·   " + "  ".join(
                    f"{item} {amount}" for item, amount in (dict(tile.deposits) | amounts).items()
                )
        width = min(r.w - 16, font(13).size(line)[0] + 18)
        box = pg.Rect(r.x + 8, r.bottom - 29, width, 21)
        pg.draw.rect(c.s, INK, box, border_radius=2)
        c.text(line, box.x + 8, box.y + 1, 13, TEXT, width=width - 12)

    def _feed(self, c: Canvas, v: View) -> None:
        r = self.feed_rect
        c.panel(r)
        title = {"jobs": "Job board", "meetings": "Meeting calendar", "incidents": "Incident log"}.get(
            self.board, "Event ledger"
        )
        if self.board == "jobs" and (completed := v.values.get("completed_jobs")):
            title += f" · {completed} completed"
        c.text(title, r.x + 14, r.y + 7, 21, TEXT, "serif", width=max(1, r.w - 405))
        c.button(
            pg.Rect(r.right - 382, r.y + 6, 102, 26),
            "Incidents",
            "board/incidents",
            self.board == "incidents",
        )
        c.button(pg.Rect(r.right - 274, r.y + 6, 58, 26), "Jobs", "board/jobs", self.board == "jobs")
        c.button(
            pg.Rect(r.right - 210, r.y + 6, 82, 26), "Meetings", "board/meetings", self.board == "meetings"
        )
        c.button(
            pg.Rect(r.right - 122, r.y + 6, 110, 26),
            "Events" if self.board else self.category + "  ›",
            "category",
        )
        c.rule(r.x + 12, r.y + 38, r.w - 24)
        count = max(1, (r.h - 44) // 24)
        if self.board:
            self._board(c, v, count)
            return
        self.feed_scroll = max(0, min(self.feed_scroll, len(self.feed_rows) - count))
        for j, e in enumerate(self.feed_rows[self.feed_scroll : self.feed_scroll + count]):
            y = r.y + 43 + j * 24
            group = next((name for name, kinds in EVENT_GROUPS.items() if e["kind"] in kinds), "")
            pg.draw.circle(c.s, EVENT_COLORS.get(group, MUTED), (r.x + 17, y + 10), 3)
            c.text(f"T{e['tick']:04}", r.x + 30, y + 1, 13, MUTED, "mono")
            c.text(event_text(v, e), r.x + 90, y, 14, TEXT, width=r.w - 102)
            if e["actor"]:
                c.hit(pg.Rect(r.x, y, r.w, 24), f"agent/{e['actor']}")
        if not self.feed_rows:
            c.text("No matching events in the recent ledger.", r.x + 16, r.y + 50, 14, MUTED)

    def _board(self, c: Canvas, v: View, count: int) -> None:
        r = self.feed_rect
        jobs = self.board == "jobs"
        rows = v.values[self.board]
        self.feed_scroll = max(0, min(self.feed_scroll, len(rows) - count))
        for j, row in enumerate(rows[self.feed_scroll : self.feed_scroll + count]):
            y = r.y + 43 + j * 24
            if self.board == "incidents":
                x, site_y = row["detail"]["origin"]
                clock = clock_text(row["tick"], v.values["ticks_per_day"])
                witnesses = ", ".join(v.name(i) for i in row["detail"]["witnesses"])
                line = f"{clock} · {event_text(v, row)} · ({x}, {site_y})"
                if witnesses:
                    line += f" · {witnesses}"
                c.text(line, r.x + 16, y, 14, RED, width=r.w - 32)
                c.hit(pg.Rect(r.x, y, r.w, 24), f"site/{x}/{site_y}")
                continue
            tile = f"({row['x']}, {row['y']})"
            if jobs:
                status = v.name(row["worker"]) if row["worker"] else "Open"
                deadline = clock_text(row["expires_tick"], v.values["ticks_per_day"])
                work = (
                    f"Deliver {row['quantity']} {row['item'].replace('_', ' ')}"
                    if row["item"]
                    else f"Build {row['structure']}"
                )
                line = f"{status} · {row['reward']} coins · {work} {tile}"
                line += f" · due {deadline}"
            else:
                status = (
                    clock_text(row["start_tick"], v.values["ticks_per_day"])
                    if row["start_tick"] > v.frame.tick
                    else "In progress"
                )
                line = f"{status} · {tile} · {row['topic']}"
            c.text(line, r.x + 16, y, 14, TEXT, width=r.w - 32)
            c.hit(pg.Rect(r.x, y, r.w, 24), f"site/{row['x']}/{row['y']}")
        if not rows:
            empty = {
                "jobs": "No paid jobs currently posted.",
                "meetings": "No upcoming or active meetings.",
                "incidents": "No injuries between residents recorded.",
            }[self.board]
            c.text(empty, r.x + 16, r.y + 50, 14, MUTED, width=r.w - 32)

    def _resident(self, c: Canvas, r: pg.Rect, agent: dict, name: str) -> None:
        c.panel(r)
        x, y, w = r.x + 15, r.y + 14, r.w - 30
        c.label("Selected resident", x, y + 6)
        c.button(pg.Rect(r.right - 86, y, 70, 28), "Census", "census")
        y += 47
        portrait = pg.Rect(x, y, 52, 56)
        c.panel(portrait, DEEP)
        sprite = resident_art(agent["id"], agent["home"], 52)
        c.s.blit(sprite, sprite.get_rect(center=portrait.center))
        c.text(name, x + 62, y, 21, TEXT, "serif", width=w - 62)
        c.text(f"{agent['home']} · {agent['x']}, {agent['y']}", x + 62, y + 31, 14, VILLAGE[agent["home"]])
        y += 73
        for label, color in (("health", GREEN), ("hunger", GOLD), ("thirst", BLUE), ("energy", "#B59CC7")):
            value = agent[label]
            c.text(label.title(), x, y, 14)
            meter = pg.Rect(x + 60, y + 9, w - 110, 6)
            pg.draw.rect(c.s, BORDER, meter)
            pg.draw.rect(c.s, color, (meter.x, meter.y, meter.w * value // 100, meter.h))
            c.text(f"{value}%", meter.right + 8, y, 13, TEXT, "mono")
            y += 26
        c.rule(x, y + 5, w)
        y += 20
        records = [
            (
                "Last committed action",
                description(agent["action"]) if "action" in agent else "No action recorded at this tick.",
            ),
            (
                "Next planned action",
                description(agent["plan"][0]) if agent["plan"] else "No pending actions.",
            ),
            ("Short-term goal", agent["short_goal"]),
            ("Inventory", ", ".join(f"{item} {n}" for item, n in agent["inventory"].items()) or "Empty"),
        ]
        with c.clip(pg.Rect(x, y, w, max(1, r.bottom - 59 - y))):
            for heading, value in records:
                lines = wrapped(value, w, 14)[:3]
                if y + 22 + 20 * len(lines) > r.bottom - 54:
                    break
                c.label(heading, x, y)
                y += 22
                for line in lines:
                    c.text(line, x, y, 14)
                    y += 20
                y += 12
        c.button(pg.Rect(x, r.bottom - 44, w // 2 - 3, 30), "Open profile", "profile")
        c.button(
            pg.Rect(x + w // 2 + 3, r.bottom - 44, w // 2 - 3, 30),
            "Follow",
            "follow",
            self.follow,
            enabled=bool(agent["health"]),
        )

    def _sidebar(self, c: Canvas, r: pg.Rect, v: View) -> None:
        c.panel(r)
        x, y, w = r.x + 16, r.y + 12, r.w - 32
        c.text("Village census", x, y, 23, TEXT, "serif")
        y += 48
        for village, stats in v.values["villages"].items():
            color = VILLAGE[village]
            pg.draw.rect(c.s, color, (x, y + 4, 4, 19))
            c.text(village, x + 12, y - 3, 21, color, "serif")
            c.text(f"{stats['population']} living", r.right - 88, y, 14, TEXT)
            y += 28
            region = "Riverlands" if village == "Buryport" else "Highlands"
            available_units = v.values["remaining"].get(village, 0)
            c.text(f"{region}  ·  {available_units:,} deposit units", x, y, 13, MUTED, width=w)
            y += 29
            stock = stats["inventory"]
            c.text("Inventory", x, y, 14, MUTED)
            goods = {item: n for item, n in stock.items() if item != "coin"}
            c.text(f"{sum(goods.values())} units", x + w // 2, y, 14, TEXT, "bold")
            y += 22
            c.text(f"Food  {stock.get('food', 0)}     Water  {stock.get('water', 0)}", x, y, 14)
            y += 22
            total = sum(goods.values())
            start = float(x)
            for item, n in sorted(goods.items()):
                end = start + w * n / max(1, total)
                pg.draw.rect(
                    c.s,
                    RESOURCES.get(item, MUTED),
                    (round(start), y, max(0, round(end) - round(start) - 1), 4),
                )
                start = end
            y += 10
            c.text(
                f"Harvest  {stats['production']}    Used  {stats['consumption']}    Trades  {stats['trades']}",
                x,
                y,
                13,
                MUTED,
                width=w,
            )
            y += 30
            if "cash" in stats:
                c.text(
                    f"{stats['cash']} coins   ·   {stats['children']} children   ·   {stats['births']} recent births",
                    x,
                    y - 8,
                    13,
                    color,
                    width=w,
                )
                y += 14
            c.rule(x, y, w)
            y += 14
        c.text("Flows over the last simulated day", x, y, 12, MUTED)
        y += 30
        if y + 98 < r.bottom:
            c.label("Terrain key", x, y)
            for j, name in enumerate(("farmland", "pines", "ridge", "riverbank", "pass", "cliff")):
                px = x + j % 2 * (w // 2)
                py = y + 22 + (j // 2) * 25
                c.s.blit(tile_art(name, True, 2, 20), (px, py))
                c.text(name.title(), px + 27, py, 14)
        if self.overlay and r.bottom - y > 170:
            c.text("Deposits", x, r.bottom - 56, 13, MUTED)
            for j, (name, color) in enumerate(RESOURCES.items()):
                px = x + round(j * w / 5)
                pg.draw.circle(c.s, color, (px + 3, r.bottom - 23), 3)
                c.text(name, px + 9, r.bottom - 32, 11)

    def action(self, key: str, v: View) -> None:
        if key == "Resources":
            self.overlay = not self.overlay
        elif key == "Boundaries":
            self.boundary = not self.boundary
        elif key == "Names":
            self.labels = not self.labels
        elif key == "Activity":
            self.activities = not self.activities
        elif key == "census":
            v.selected = None
            self.follow = False
        elif key == "Recenter":
            self.reset(v)
        elif key == "follow":
            self.follow = not self.follow
        elif key == "profile":
            v.tab = "Agents"
        elif key.startswith("board/"):
            self.board = key.removeprefix("board/")
            self.feed_scroll = 0
        elif key == "category" and self.board:
            self.board = ""
            self.feed_scroll = 0
        elif key == "category":
            categories = ["All", *EVENT_GROUPS]
            self.category = categories[(categories.index(self.category) + 1) % len(categories)]
            self.feed_scroll = 0
            self.feed_rows = self._filtered(v)
        elif key.startswith("site/"):
            _, x, y = key.split("/")
            self.center.update(int(x) + 0.5, int(y) + 0.5)
            self.follow = False
        elif key.startswith("agent/"):
            v.selected = int(key.split("/")[1])
            self.focus_requested = True

    def event(self, e: pg.event.Event, pos: tuple[int, int], v: View) -> None:
        if e.type == pg.MOUSEWHEEL:
            if self.feed_rect.collidepoint(pos):
                self.feed_scroll -= e.y * 3
            elif self.map_rect.collidepoint(pos):
                delta = pg.Vector2(pos) - self.map_rect.center
                old = self.scale
                self.scale = max(6, min(96, round(old * 1.18 ** max(-8, min(8, e.y)))))
                self.center += delta * (1 / old - 1 / self.scale)
        elif e.type == pg.MOUSEBUTTONDOWN and e.button == 1 and self.mini_rect.collidepoint(pos):
            mini = self.mini_rect
            self.center.update(
                (pos[0] - mini.x) / mini.w * v.frame.atlas.width,
                (pos[1] - mini.y) / mini.h * v.frame.atlas.height,
            )
            self.follow = False
        elif e.type == pg.MOUSEBUTTONDOWN and e.button in (1, 2, 3) and self.map_rect.collidepoint(pos):
            self.drag, self.dragged = pos, False
        elif e.type == pg.MOUSEMOTION and self.drag:
            delta = pg.Vector2(pos) - self.drag
            if delta.length() > 2 or self.dragged:
                self.center -= delta / self.scale
                self.drag, self.dragged, self.follow = pos, True, False
        elif e.type == pg.MOUSEBUTTONUP and self.drag:
            if not self.dragged and e.button == 1:
                hits = [i for i, box in reversed(self.targets) if box.collidepoint(pos)]
                v.selected = (
                    hits[(hits.index(v.selected) + 1) % len(hits)]
                    if v.selected in hits
                    else (hits[0] if hits else None)
                )
                self.follow = self.follow and v.selected is not None
            self.drag = None
