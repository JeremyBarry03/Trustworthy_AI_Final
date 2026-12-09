"""Original 32-pixel tiles and resident sprites, drawn locally from committed terrain."""

import random
from functools import lru_cache

import pygame as pg

from .theme import BLUE, GREEN

COLORS = {
    "grassland": "#779456",
    "farmland": "#A49A58",
    "riverbank": "#649691",
    "pines": "#466F52",
    "ridge": "#797F79",
    "cliff": "#656E75",
    "pass": "#B6A17D",
}


def _pine(s: pg.Surface, x: int, y: int, h: int, highland: bool) -> None:
    w = max(3, h // 3)
    pg.draw.ellipse(s, "#455743", (x - w + 2, y - 3, 2 * w, 5))
    pg.draw.rect(s, "#554B37", (x - 1, y - 6, 3, 8))
    shadow, green, light = (
        ("#203C36", "#396C4F", "#779D67") if highland else ("#304B31", "#567F39", "#99B35F")
    )
    for height, width in ((h // 2, w), (h * 3 // 4, w - 1), (h, w - 2)):
        top = y - height - 1
        base = top + h // 2
        pg.draw.polygon(s, shadow, [(x, top), (x + width + 1, base), (x + 1, base + 2), (x - width, base)])
        pg.draw.polygon(s, green, [(x, top), (x + 1, base), (x - width, base)])
        pg.draw.line(s, light, (x - 1, top + 3), (x - width + 1, base - 1))


def _crag(s: pg.Surface, x: int, y: int, w: int, h: int, cliff: bool) -> None:
    peak = x + w // 2
    pg.draw.polygon(
        s, "#4F585E", [(x, y), (peak - 1, y - h + 2), (peak + 2, y - h), (x + w, y - 3), (x + w - 2, y + 1)]
    )
    pg.draw.polygon(
        s,
        "#858A84",
        [(x, y - 1), (peak - 1, y - h + 2), (peak + 2, y - h), (peak + 1, y - h // 2), (peak - 3, y - 5)],
    )
    pg.draw.polygon(
        s, "#687174", [(peak + 2, y - h), (peak + 4, y - h // 2), (x + w - 1, y - 2), (peak - 2, y - 3)]
    )
    pg.draw.lines(
        s,
        "#D2D2BD" if cliff else "#B5B5A3",
        False,
        [(x + 2, y - 4), (peak - 1, y - h + 3), (peak + 2, y - h), (peak + 4, y - h + 5)],
    )
    pg.draw.line(s, "#A0A29A", (peak - 2, y - 7), (peak - 6, y - 3))


def _water(s: pg.Surface, variant: int, connections: int, rng: random.Random) -> None:
    center = (15 + variant % 4, 17 - variant % 3)
    # Join adjacent banks at shared edges and corners. Isolated banks have a pool.
    ends = [(0, 16), (32, 16), (16, 0), (16, 32), (0, 0), (32, 0), (0, 32), (32, 32)]
    for color, radius in (("#687A48", 8), ("#CABD83", 7), ("#83B8AE", 6), ("#427F91", 5)):
        pg.draw.ellipse(
            s, color, (center[0] - radius - 1, center[1] - radius, 2 * radius + 4, 2 * radius + 1)
        )
        for bit, end in enumerate(ends):
            if connections & (1 << bit):
                mid = ((center[0] + end[0]) // 2, (center[1] + end[1]) // 2 + variant % 3 - 1)
                pg.draw.lines(s, color, False, [center, mid, end], 2 * radius)
    for _ in range(12):
        x, y = rng.randrange(2, 29), rng.randrange(2, 29)
        if s.get_at((x, y))[:3] == (66, 127, 145):
            pg.draw.line(s, "#95CBC3", (x, y), (x + 2, y))


@lru_cache(maxsize=1536)
def tile_art(terrain: str, highland: bool, variant: int, size: int, connections: int = 0) -> pg.Surface:
    rng = random.Random(variant + 31)
    s = pg.Surface((32, 32))
    base = "#78876A" if highland else "#89A05B"
    s.fill(base)
    for _ in range(58):
        x, y = rng.randrange(32), rng.randrange(32)
        c = rng.choice(("#7F8D70", "#6B8061", "#90A17B") if highland else ("#91A569", "#788E56", "#9AAC75"))
        pg.draw.line(s, c, (x, y), (x + rng.randrange(1, 4), y))
    if terrain == "farmland":
        for row in range(4):
            y = 9 + row * 6
            pg.draw.line(s, "#7E7443", (2, y), (29, y - 4), 2)
            for x in range(4, 30, 3):
                tip = y - x // 8 - rng.choice((0, 0, 1))
                pg.draw.line(s, "#A18638", (x, tip), (x + 1, tip - 5), 2)
                pg.draw.line(s, "#DFBD60", (x, tip - 2), (x - 1, tip - 4))
                s.set_at((x + 1, tip - 5), "#EFE094")
    elif terrain == "pines":
        for x, y, h in ((7, 15, 13), (22, 18, 16), (14, 25, 19), (4, 30, 12), (26, 31, 18)):
            _pine(s, x + rng.randint(-2, 2), y + rng.randint(-1, 1), h + variant % 3, highland)
    elif terrain in ("ridge", "cliff"):
        if terrain == "cliff":
            s.fill("#697378")
            _crag(s, -3, 20, 26, 22, True)
            _crag(s, 8, 31, 26, 26, True)
            pg.draw.polygon(s, "#D9DCCF", [(17, 12), (20, 6), (23, 4), (26, 10), (23, 9), (21, 12), (20, 9)])
        else:
            for x, y, w, h in ((-1, 17, 19, 13), (13, 20, 19, 15), (4, 30, 23, 17)):
                _crag(s, x + rng.randint(-2, 2), y, w, h + variant % 3, False)
    elif terrain == "riverbank":
        _water(s, variant, connections, rng)
    elif terrain == "pass":
        rim = [(0, 8), (7, 9), (16, 7 + variant % 3), (25, 9), (31, 8)]
        pg.draw.polygon(s, "#AF9E74", [*rim, (31, 26), (23, 25), (15, 27), (6, 24), (0, 26)])
        pg.draw.lines(s, "#C4B587", False, rim)
        for _ in range(35):
            x, y = rng.randrange(31), rng.randrange(11, 24)
            pg.draw.line(s, rng.choice(("#BFB08A", "#8D826A", "#CBB990")), (x, y), (x + 2, y))
    else:
        for _ in range(8):
            x, y = rng.randrange(30), rng.randrange(30)
            pg.draw.lines(s, "#627C47", False, [(x, y), (x + 1, y + 2), (x + 3, y - 1)])
    return pg.transform.scale(s, (size, size))


@lru_cache(maxsize=512)
def resident_art(agent: int, village: str, size: int) -> pg.Surface:
    s = pg.Surface((14, 20), pg.SRCALPHA)
    palette = {
        "#": "#353B37",
        "h": ("#574432", "#806248", "#443B37", "#AA8964")[agent % 4],
        "s": ("#C09570", "#DFB88C", "#A7795E", "#B78E67")[agent % 4],
        "t": GREEN if village == "Buryport" else BLUE,
        "l": "#D5D1B2",
        "b": "#574B42",
    }
    pattern = (
        "    #####",
        "   #hhhhh#",
        "   #hhhhhh#",
        "   #hssss#",
        "   #ss#ss#",
        "    #sss#",
        "    #ll#",
        "  ##tttt##",
        " #stttttts#",
        " #sttlttts#",
        "  #tttttt#",
        "   #bbbb#",
        "   #bb#b#",
        "   #bb#bb#",
        "   ### ###",
    )
    pg.draw.ellipse(s, (31, 41, 36, 115), (2, 15, 11, 4))
    for y, row in enumerate(pattern):
        for x, char in enumerate(row):
            if char != " ":
                s.set_at((x + 1, y + 2), palette[char])
    return pg.transform.scale(s, (max(5, size * 14 // 20), size))


@lru_cache(maxsize=128)
def building_art(kind: str, highland: bool, size: int) -> pg.Surface:
    p = pg.Surface((24, 24), pg.SRCALPHA)
    if kind == "shelter":
        pg.draw.ellipse(p, (36, 42, 35, 95), (2, 16, 22, 7))
        pg.draw.polygon(p, "#51483C", [(3, 10), (19, 10), (21, 13), (21, 21), (16, 23), (3, 21)])
        pg.draw.rect(p, "#A3A698" if highland else "#D3B17B", (4, 11, 12, 10))
        pg.draw.polygon(p, "#737D75" if highland else "#957347", [(16, 11), (20, 13), (20, 20), (16, 22)])
        if highland:
            for y in (14, 17, 20):
                for x in range(4 + y % 2, 16, 4):
                    pg.draw.line(p, "#B9BBA9", (x, y), (x + 2, y))
        else:
            for x in (4, 10, 15):
                pg.draw.line(p, "#75573A", (x, 12), (x, 20))
            pg.draw.line(p, "#947143", (4, 17), (15, 17))
        pg.draw.rect(p, "#514637", (10, 15, 4, 7))
        pg.draw.rect(p, "#D5AC67", (5, 15, 3, 3))
        p.set_at((5, 15), "#F3D789")
        pg.draw.rect(p, "#6A675A", (16, 3, 3, 6))
        pg.draw.rect(p, "#B1A48C", (15, 2, 4, 2))
        pg.draw.polygon(p, "#454442", [(1, 12), (7, 3), (17, 4), (23, 13), (17, 15)])
        pg.draw.polygon(p, "#75818A" if highland else "#A16A49", [(2, 11), (7, 4), (15, 5), (16, 12)])
        for y in (7, 9, 11):
            x = 10 - y // 2
            pg.draw.line(p, "#94A2A5" if highland else "#C58A5D", (x, y), (x + 4, y))
            pg.draw.line(p, "#52616B" if highland else "#83563C", (x + 6, y + 1), (x + 8, y + 1))
        pg.draw.line(p, "#A29B82", (3, 21), (16, 22))
    elif kind == "garden":
        pg.draw.polygon(p, "#806549", [(1, 5), (20, 3), (23, 20), (3, 23)])
        for y in (7, 13, 19):
            pg.draw.line(p, "#554E34", (3, y + 2), (21, y - 1), 2)
            for x in (4, 9, 14, 19):
                base = y - x // 8
                pg.draw.line(p, "#6F913F", (x, base + 1), (x - 2, base - 3), 2)
                pg.draw.line(p, "#B8CA68", (x, base), (x + 1, base - 3))
                p.set_at((x - 1, base - 1), "#D2AC5B")
    elif kind == "well":
        pg.draw.ellipse(p, "#5F675F", (2, 12, 20, 11))
        pg.draw.ellipse(p, "#B7B6A0", (2, 9, 20, 11))
        pg.draw.ellipse(p, "#477A88", (5, 11, 14, 6))
        pg.draw.line(p, "#604531", (5, 3), (5, 13), 2)
        pg.draw.line(p, "#604531", (18, 3), (18, 13), 2)
        pg.draw.line(p, "#B58C59", (4, 3), (19, 3), 2)
        pg.draw.line(p, "#E1C59A", (12, 4), (12, 13))
    elif kind == "workshop":
        pg.draw.rect(p, "#805A48", (3, 8, 18, 14))
        pg.draw.rect(p, "#4C443D", (6, 12, 11, 9))
        pg.draw.rect(p, "#C79A60", (1, 7, 22, 4))
        pg.draw.rect(p, "#BD8251", (5, 15, 14, 3))
        pg.draw.line(p, "#A9B9B1", (9, 14), (15, 14), 2)
        pg.draw.circle(p, "#E4AF63", (19, 13), 2)
    return pg.transform.scale(p, (size, size))
