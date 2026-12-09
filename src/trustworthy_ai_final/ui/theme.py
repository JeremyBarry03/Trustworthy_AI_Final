"""Palette, type, navigation symbols and hit-tested Pygame controls."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import pygame as pg

BG = "#15191D"
PANEL = "#20262C"
DEEP = "#192024"
BORDER = "#343D45"
TEXT = "#E8E6DF"
MUTED = "#A4AFB5"
GOLD = "#D8B778"
GREEN = "#91B783"
BLUE = "#91ADCA"
RED = "#C47E73"
INK = "#161D1F"
VILLAGE = {"Buryport": GREEN, "Greylock": BLUE}
RESOURCES = {
    "food": "#E4BF6B",
    "water": "#75BFCB",
    "timber": "#AA865F",
    "stone": "#B6B7AE",
    "iron": "#B9806D",
    "clay": "#D88971",
    "reeds": "#A5C77F",
    "copper": "#EC9D58",
}


@lru_cache(maxsize=64)
def font(size: int, face: str = "sans") -> pg.font.Font:
    if os.name == "nt":
        names = {"sans": "segoeui.ttf", "bold": "segoeuib.ttf", "serif": "georgia.ttf", "mono": "consola.ttf"}
        path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / names[face]
        if path.is_file():
            return pg.font.Font(path, size)
    family = {
        "sans": "segoeui,dejavusans,arial",
        "bold": "segoeui,dejavusans,arial",
        "serif": "georgia,dejavuserif,timesnewroman",
        "mono": "consolas,dejavusansmono,couriernew",
    }[face]
    return pg.font.SysFont(family, size, bold=face == "bold")


@lru_cache(maxsize=4096)
def glyph(value: str, size: int, color: str, face: str) -> pg.Surface:
    return font(size, face).render(value, True, color)


def fit(value: str, width: int, size: int, face: str) -> str:
    f = font(size, face)
    if f.size(value)[0] <= width:
        return value
    lo, hi = 0, len(value)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if f.size(value[:mid] + "…")[0] <= width:
            lo = mid
        else:
            hi = mid - 1
    return value[:lo] + "…"


def wrapped(value: str, width: int, size: int = 15) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in value.split():
        chunk = (line + " " + word).strip()
        if line and font(size).size(chunk)[0] > width:
            lines.append(line)
            line = word
        else:
            line = chunk
        while len(line) > 1 and font(size).size(line)[0] > width:
            cut = max(1, len(fit(line, width, size, "sans")) - 1)
            lines.append(line[:cut])
            line = line[cut:]
    return lines + ([line] if line else [])


def icon(s: pg.Surface, name: str, x: int, y: int, color: str) -> None:
    def line(points: list[tuple[int, int]]) -> None:
        pg.draw.lines(s, color, False, [(x + a, y + b) for a, b in points], 2)

    if name == "World":
        line([(0, 3), (5, 1), (11, 4), (17, 1), (17, 14), (11, 17), (5, 14), (0, 16), (0, 3)])
        line([(5, 1), (5, 14)])
        line([(11, 4), (11, 17)])
    elif name == "Networks":
        line([(2, 13), (8, 2), (16, 12), (2, 13)])
        for a, b in ((2, 13), (8, 2), (16, 12)):
            pg.draw.circle(s, color, (x + a, y + b), 3)
    elif name == "Agents":
        for a, b in ((5, 5), (13, 4)):
            pg.draw.circle(s, color, (x + a, y + b), 3)
            pg.draw.arc(s, color, (x + a - 5, y + b + 4, 10, 11), 0, 3.14, 2)
    elif name == "Analytics":
        for a, h in ((1, 7), (7, 13), (13, 17)):
            pg.draw.rect(s, color, (x + a, y + 17 - h, 4, h))
    else:
        line([(0, 15), (7, 3), (11, 10), (14, 6), (21, 15), (0, 15)])
        line([(4, 10), (7, 8), (9, 10)])


class Canvas:
    def __init__(self, surface: pg.Surface, mouse: tuple[int, int]):
        self.s = surface
        self.mouse = mouse
        self.hits: list[tuple[pg.Rect, str]] = []

    def text(
        self,
        value: object,
        x: int,
        y: int,
        size: int = 15,
        color: str = TEXT,
        face: str = "sans",
        width: int = 0,
    ) -> None:
        string = str(value)
        if width:
            string = fit(string, width, size, face)
        self.s.blit(glyph(string, size, color, face), (x, y))

    def label(self, value: str, x: int, y: int) -> None:
        self.text(value.upper(), x, y, 12, MUTED, "bold")

    def panel(self, rect: pg.Rect, color: str = PANEL) -> None:
        pg.draw.rect(self.s, color, rect, border_radius=4)
        pg.draw.rect(self.s, BORDER, rect, 1, border_radius=4)

    def rule(self, x: int, y: int, w: int) -> None:
        pg.draw.line(self.s, BORDER, (x, y), (x + w, y))

    def hit(self, rect: pg.Rect, action: str) -> None:
        visible = rect.clip(self.s.get_clip())
        if visible.w and visible.h:
            self.hits.append((visible, action))

    def button(
        self,
        rect: pg.Rect,
        label: str,
        action: str,
        active: bool = False,
        *,
        primary: bool = False,
        enabled: bool = True,
    ) -> None:
        hover = enabled and rect.collidepoint(self.mouse)
        primary = primary and enabled
        pg.draw.rect(
            self.s,
            GOLD if primary else "#37443F" if active else "#354047" if hover else DEEP,
            rect,
            border_radius=4,
        )
        pg.draw.rect(self.s, GOLD if active or primary else BORDER, rect, 1, border_radius=4)
        face = "bold" if primary else "sans"
        color = INK if primary else GOLD if active else TEXT if enabled else "#738088"
        value = fit(label, rect.w - 10, 14, face)
        surf = glyph(value, 14, color, face)
        self.s.blit(surf, surf.get_rect(center=rect.center))
        if enabled:
            self.hit(rect, action)

    @contextmanager
    def clip(self, rect: pg.Rect) -> Iterator[None]:
        old = self.s.get_clip()
        self.s.set_clip(old.clip(rect))
        try:
            yield
        finally:
            self.s.set_clip(old)

    def tooltip(self, lines: list[str]) -> None:
        if not lines:
            return
        w = min(365, max(font(14).size(t)[0] for t in lines) + 24)
        lines = [chunk for t in lines for chunk in wrapped(t, w - 20, 14)]
        r = pg.Rect(self.mouse[0] + 14, self.mouse[1] + 16, w, len(lines) * 19 + 14)
        r.clamp_ip(self.s.get_rect().inflate(-8, -8))
        self.panel(r, INK)
        for i, line in enumerate(lines):
            self.text(line, r.x + 10, r.y + 5 + i * 19, 14, GOLD if i == 0 else TEXT)
