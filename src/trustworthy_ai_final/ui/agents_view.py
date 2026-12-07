"""Searchable resident directory, recorded intentions and personal history."""

import math

import pygame as pg

from .pixels import resident_art
from .theme import BORDER, DEEP, GOLD, MUTED, TEXT, VILLAGE, Canvas, wrapped
from .view import View, description

SECTIONS = ("Status", "Intentions", "Memory", "Knowledge", "Relations", "Exchange", "Messages")


class AgentsScreen:
    def __init__(self) -> None:
        self.query = ""
        self.typing = False
        self.section = "Status"
        self.directory = pg.Rect(0, 0, 0, 0)
        self.detail = pg.Rect(0, 0, 0, 0)
        self.offset = self.scroll = 0

    def draw(self, c: Canvas, r: pg.Rect, v: View) -> None:
        w = min(280, r.w // 4)
        self.directory = pg.Rect(r.x, r.y, w, r.h)
        c.panel(self.directory)
        x, y = r.x + 14, r.y + 13
        c.text("Resident directory", x, y, 22, TEXT, "serif")
        c.button(
            pg.Rect(x, y + 38, w - 28, 32),
            (self.query + "|" if self.typing else self.query) or "Search by name…",
            "search",
            self.typing,
        )
        rows: list[tuple[str, dict | None]] = []
        for village in VILLAGE:
            residents = [
                a
                for a in v.residents.values()
                if a["home"] == village and self.query.casefold() in a["name"].casefold()
            ]
            if residents:
                rows.append((village, None))
                rows.extend((village, a) for a in residents)
        visible = (r.h - 100) // 30
        self.offset = max(0, min(self.offset, len(rows) - visible))
        for j, (village, a) in enumerate(rows[self.offset : self.offset + visible]):
            top = y + 85 + j * 30
            if not a:
                c.text(village.upper(), x, top, 13, VILLAGE[village], "bold")
                continue
            box = pg.Rect(x - 4, top - 2, w - 20, 28)
            if a["id"] == v.selected:
                pg.draw.rect(c.s, BORDER, box, border_radius=3)
            c.s.blit(resident_art(a["id"], village, 24), (x + 2, top))
            c.text(a["name"], x + 29, top, 15)
            if not a["health"]:
                c.text("Died", box.right - 42, top, 13, MUTED)
            c.hit(box, f"select/{a['id']}")
        if not rows:
            c.text("No matching residents.", x, y + 88, 15, MUTED)
        profile = pg.Rect(self.directory.right + 12, r.y, r.w - w - 12, r.h)
        c.panel(profile)
        if v.selected is None:
            c.text("Select a resident", profile.x + 24, profile.y + 22, 26, TEXT, "serif")
            c.text(
                "Choose a name to inspect their state and recorded history.",
                profile.x + 24,
                profile.y + 65,
                15,
                MUTED,
            )
            return
        a = v.residents[v.selected]
        x, y = profile.x + 18, profile.y + 16
        portrait = pg.Rect(x, y, 60, 62)
        c.panel(portrait, DEEP)
        art = resident_art(a["id"], a["home"], 55)
        c.s.blit(art, art.get_rect(center=portrait.center))
        c.text(a["name"], x + 76, y - 2, 30, TEXT, "serif")
        c.text(
            f"{a['home']}    ·    Tile ({a['x']}, {a['y']})    ·    "
            + ("Living" if a["health"] else "Deceased"),
            x + 77,
            y + 38,
            15,
            VILLAGE[a["home"]],
        )
        c.button(pg.Rect(profile.right - 174, y, 153, 28), "Locate on map", "locate")
        c.button(pg.Rect(profile.right - 174, y + 34, 153, 28), "Inspect network", "network")
        y += 82
        step = (profile.w - 34) // len(SECTIONS)
        for j, section in enumerate(SECTIONS):
            c.button(
                pg.Rect(x + j * step, y, step - 4, 30), section, "section/" + section, section == self.section
            )
        y += 48
        self.detail = pg.Rect(x, y, profile.w - 36, profile.bottom - y - 13)
        if self.section == "Status":
            self._status(c, v, a)
            return
        c.text(self.section, x, y, 23, TEXT, "serif")
        y += 37
        if self.section == "Relations":
            height = min(145, self.detail.h // 3)
            self._ego(c, pg.Rect(x, y, self.detail.w, height), v, a["id"])
            y += height + 15
        lines = self._records(v, a)
        width = self.detail.w - 8
        chunks = [part for line in lines for part in wrapped(line, width, 15)]
        visible = max(1, (self.detail.bottom - y) // 23)
        self.scroll = max(0, min(self.scroll, len(chunks) - visible))
        for j, line in enumerate(chunks[self.scroll : self.scroll + visible]):
            c.text(line, x, y + j * 23, 15)

    def _status(self, c: Canvas, v: View, a: dict) -> None:
        r = self.detail
        x, y = r.x, r.y
        col = r.w // 2
        c.label("Condition", x, y)
        c.label("Big Five personality", x + col, y)
        for origin, values, ceiling in (
            (x, {k: a[k] for k in ("health", "hunger", "thirst", "energy")}, 100),
            (x + col, a["traits"], 1),
        ):
            for j, (name, value) in enumerate(values.items()):
                py = y + 25 + j * 31
                c.text(name.title(), origin, py, 14)
                length = max(32, col - 194)
                bar = pg.Rect(origin + 116, py + 8, length, 5)
                pg.draw.rect(c.s, BORDER, bar)
                pg.draw.rect(c.s, VILLAGE[a["home"]], (bar.x, bar.y, round(bar.w * value / ceiling), bar.h))
                c.text(f"{value:g}", bar.right + 8, py, 13, MUTED, "mono")
        y += 191
        c.rule(x, y, r.w)
        c.label("Inventory", x, y + 15)
        c.text(
            "   ·   ".join(f"{k.title()}  {n}" for k, n in a["inventory"].items()) or "Empty",
            x,
            y + 39,
            15,
            width=r.w,
        )
        c.label("Last committed action", x, y + 78)
        c.text(
            description(a["action"]) if "action" in a else "No action recorded at this tick.",
            x,
            y + 102,
            15,
            width=r.w,
        )
        if y + 160 < r.bottom:
            c.label("Social neighbors", x, y + 146)
            self._ego(c, pg.Rect(x, y + 170, r.w, max(20, r.bottom - y - 170)), v, a["id"])

    @staticmethod
    def _ego(c: Canvas, r: pg.Rect, v: View, i: int) -> None:
        edges = [(s, t) for s, t, _ in v.values["edges"]["social"] if i in (s, t)]
        ids = sorted({n for pair in edges for n in pair if n != i})
        if not ids:
            c.text("No recorded relationships.", r.x, r.y, 14, MUTED)
            return
        mid = pg.Vector2(r.center)
        points = {i: mid}
        for j, node in enumerate(ids):
            angle = math.tau * j / len(ids)
            points[node] = mid + pg.Vector2(
                math.cos(angle) * r.w * 0.37, math.sin(angle) * max(0, r.h * 0.34)
            )
        with c.clip(r):
            for s, t in edges:
                p, q = points[s], points[t]
                pg.draw.line(c.s, BORDER, p, q, 2)
                if p != q:
                    u = (p - q).normalize()
                    tip = q + u * 7
                    d = pg.Vector2(-u.y, u.x) * 3
                    pg.draw.polygon(c.s, GOLD, [tip, tip + u * 6 + d, tip + u * 6 - d])
            for n, p in points.items():
                pg.draw.circle(c.s, VILLAGE[v.residents[n]["home"]], p, 7)
                c.text(v.name(n), int(p.x) + 11, int(p.y) - 10, 13, width=min(125, r.w // 3))
                c.hit(pg.Rect(int(p.x) - 8, int(p.y) - 12, 95, 24), f"select/{n}")

    def _records(self, v: View, a: dict) -> list[str]:
        i = a["id"]
        if self.section == "Intentions":
            return [
                *([f"Ambition · {a['ambition']}"] if a["ambition"] else []),
                *([f"Shelter · {tuple(a['shelter'])}"] if "shelter" in a else []),
                f"Short-term goal · {a['short_goal']}",
                f"Long-term goal · {a['long_goal']}",
                "Remaining plan",
                *(
                    [f"{j + 1}. {description(action)}" for j, action in enumerate(a["plan"])]
                    or ["No pending actions."]
                ),
            ]
        if self.section == "Memory":
            return [
                f"T{r['tick']}   {r['kind'].title()}   ·   {r['content']}"
                for r in v.values["memories"]
                if r["agent"] == i and r["kind"] != "trade_price"
            ] or ["No recorded memories or reflections."]
        if self.section == "Knowledge":
            result = []
            for rec in v.values["knowledge"]:
                if rec["agent"] == i:
                    tile = rec["observation"]
                    stock = ", ".join(f"{k} {n}" for k, n in tile["resources"].items()) or "no deposits"
                    result.append(
                        f"T{rec['tick']}   ({tile['x']}, {tile['y']})   {tile['terrain']} · {stock}"
                    )
            return result or ["No last-seen tiles recorded."]
        if self.section == "Relations":
            return [
                f"{v.name(s)} → {v.name(t)}   ·   Trust {e['trust']:+.2f}   ·   {e['weight']} interactions   ·   Last tick {e['last_tick']}"
                for s, t, e in v.values["edges"]["social"]
                if i in (s, t)
            ] or ["No recorded relationships."]
        records = v.values["messages" if self.section == "Messages" else "transfers"]
        lines = []
        if self.section == "Exchange":
            lines.append("Recent barter rates this resident observed")
            prices = a.get("trade_prices", [])[:5]
            for price in prices:
                given, wanted = price["offered"], price["received"]
                lines.append(
                    f"T{price['tick']}   {given[0]} {given[1]} for {wanted[0]} {wanted[1]}"
                    f"   ·   {price['from_village'].title()} / {price['to_village'].title()}"
                )
            if not prices:
                lines.append("No completed barter observed.")
            lines.append("Personal transfers")
        before = len(lines)
        for row in records:
            if i in (row["sender"], row["recipient"]):
                detail = (
                    row["text"]
                    if self.section == "Messages"
                    else f"{row['quantity']} {row['item']} · "
                    + ("gift" if row["proposal"] is None else f"trade {row['proposal']}")
                )
                lines.append(
                    f"T{row['tick']}   {v.name(row['sender'])} → {v.name(row['recipient'])}   ·   {detail}"
                )
        if len(lines) == before:
            lines.append("No matching records.")
        return lines

    def action(self, key: str, v: View) -> None:
        self.typing = key == "search"
        if key.startswith("select/"):
            v.selected = int(key.split("/")[1])
        elif key.startswith("section/"):
            self.section = key.split("/")[1]
        elif key == "locate":
            v.tab = "World"
        elif key == "network":
            v.tab = "Networks"
        self.scroll = 0

    def event(self, e: pg.event.Event, pos: tuple[int, int], v: View) -> None:
        if e.type == pg.MOUSEWHEEL:
            if self.directory.collidepoint(pos):
                self.offset -= 3 * e.y
            elif self.detail.collidepoint(pos):
                self.scroll -= 3 * e.y
        elif self.typing and e.type == pg.TEXTINPUT:
            self.query = (self.query + e.text)[:64]
            self.offset = 0
        elif self.typing and e.type == pg.KEYDOWN:
            if e.key == pg.K_BACKSPACE:
                self.query = self.query[:-1]
            if e.key in (pg.K_ESCAPE, pg.K_RETURN):
                self.typing = False
