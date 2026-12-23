"""Screen art: drawings and handwriting that appear directly over any open app.

Pure planner (no Qt, no AI calls): turns a request such as "draw a cat on my screen", "make a drawing randomly"
or "write Pancho is a real boss on the screen" into a resolution-independent scene that ``artoverlay.ArtOverlay``
renders on a click-through, always-on-top transparent window. Colours are bright with a dark halo so strokes and
letters stay readable over both light and dark apps.
"""
from __future__ import annotations

import math
import os
import random
import re
import threading
from collections import deque

# ------------------------------------------------------------------ emitter
_LOCK = threading.Lock()
_SINK = None
_ASPECT = 16.0 / 9.0
_RECENT_BOXES: deque = deque(maxlen=14)
_SCENE_COUNT = 0

MAX_TEXT = 240
_SIZE_SCALE = {"tiny": 0.68, "small": 0.82, "normal": 1.0, "medium": 1.0, "big": 1.3, "large": 1.35,
               "huge": 1.75, "giant": 2.0}


def configure(sink=None, aspect: float | None = None) -> None:
    """Called by the tray app: deliver overlay payloads on the Qt bridge (None disables delivery)."""
    global _SINK, _ASPECT, _SCENE_COUNT
    with _LOCK:
        if sink is not _SINK:
            _SCENE_COUNT = 0
            _RECENT_BOXES.clear()
        _SINK = sink
        if aspect and aspect > 0.2:
            _ASPECT = float(aspect)


def sink_configured() -> bool:
    return _SINK is not None


def _emit(payload: dict) -> bool:
    sink = _SINK
    if sink is None:
        return False
    try:
        sink(payload)
        return True
    except Exception as e:  # never let a closed window break commands
        print(f"[art] emit failed: {type(e).__name__}: {str(e)[:120]}")
        return False


def request_scene(scene: dict, wait: float = 0.0) -> bool:
    global _SCENE_COUNT
    if _emit({"op": "show", "scene": scene}):
        _SCENE_COUNT += 1
        return True
    return False


def clear() -> bool:
    """Erase everything currently drawn/written on the overlay."""
    global _SCENE_COUNT
    _RECENT_BOXES.clear()
    if _emit({"op": "clear"}):
        _SCENE_COUNT = 0
        return True
    return False


def clear_last() -> bool:
    """Remove the most recent drawing / note / annotation (Skydive-style 'get rid of that')."""
    global _SCENE_COUNT
    if _SCENE_COUNT <= 0:
        return False
    if _emit({"op": "clear_last"}):
        _SCENE_COUNT = max(0, _SCENE_COUNT - 1)
        return True
    return False


def restyle_last(color=None, background=None, scale: float | None = None) -> bool:
    """Change the colour / background bubble / size of the most recent text on the overlay."""
    if _SCENE_COUNT <= 0 or (color is None and background is None and scale is None):
        return False
    bg = None
    if background is True:
        bg = "#0B1220"
    elif background:
        bg = parse_color(background) or "#0B1220"
    payload = {"op": "restyle", "color": parse_color(color) if color else None, "background": bg,
               "scale": float(scale) if scale else None}
    return _emit(payload)


def has_scenes() -> bool:
    return _SCENE_COUNT > 0


# ------------------------------------------------------------------ geometry helpers (local 0..100 box)
def _ell_pts(cx, cy, rx, ry, n=28, rot=0.0, a0=0.0, a1=360.0):
    full = abs((a1 - a0) - 360.0) < 1e-6
    steps = n if full else n + 1
    cr, sr = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    pts = []
    for i in range(steps):
        a = math.radians(a0 + (a1 - a0) * i / n)
        x, y = rx * math.cos(a), ry * math.sin(a)
        pts.append((round(cx + x * cr - y * sr, 2), round(cy + x * sr + y * cr, 2)))
    return pts


def _S(pts, c="main", w=5.0, closed=False, fill=False):
    return {"pts": [(round(x, 2), round(y, 2)) for x, y in pts], "c": c, "w": w, "closed": closed, "fill": fill}


def _oval(cx, cy, rx, ry, c="main", w=5.0, fill=False, rot=0.0, n=28):
    return _S(_ell_pts(cx, cy, rx, ry, n=n, rot=rot), c=c, w=w, closed=True, fill=fill)


def _arc(cx, cy, rx, ry, a0, a1, c="main", w=4.0, n=14):
    return _S(_ell_pts(cx, cy, rx, ry, n=n, a0=a0, a1=a1), c=c, w=w)


def _line(x1, y1, x2, y2, c="main", w=5.0):
    return _S([(x1, y1), (x2, y2)], c=c, w=w)


def _poly(pts, c="main", w=5.0, closed=True, fill=False):
    return _S(pts, c=c, w=w, closed=closed, fill=fill)


def _dot(x, y, r=2.6, c="accent"):
    return _oval(x, y, r, r, c=c, w=2.0, fill=True, n=12)


def _bez(p0, p1, p2, p3, n=16):
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def _star_pts(cx, cy, r1, r2, points=5, rot=-90):
    pts = []
    for i in range(points * 2):
        r = r1 if i % 2 == 0 else r2
        a = math.radians(rot + i * 180.0 / points)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _heart_pts(cx, cy, s):
    pts = []
    for i in range(40):
        t = 2 * math.pi * i / 40
        x = 16 * math.sin(t) ** 3
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + x * s, cy + y * s))
    return pts


# ------------------------------------------------------------------ built-in sketches
def _sk_cat():
    return [
        _poly([(22, 44), (17, 12), (44, 30)], c="main", w=5, closed=True, fill=True),
        _poly([(78, 44), (83, 12), (56, 30)], c="main", w=5, closed=True, fill=True),
        _oval(50, 57, 31, 26, c="main", w=5),
        _dot(39, 53, 3.0, "accent"), _dot(61, 53, 3.0, "accent"),
        _poly([(45, 63), (55, 63), (50, 69)], c="accent", w=3, closed=True, fill=True),
        _arc(50, 70, 9, 7, 15, 165, c="accent", w=3),
        _line(50, 68, 50, 72, c="accent", w=3),
        _line(9, 57, 30, 61, c="main", w=3), _line(7, 69, 30, 66, c="main", w=3),
        _line(91, 57, 70, 61, c="main", w=3), _line(93, 69, 70, 66, c="main", w=3),
    ]


def _sk_dog():
    return [
        _oval(50, 56, 27, 27, c="main", w=5),
        _oval(21, 48, 12, 24, c="accent", w=5, rot=-18),
        _oval(79, 48, 12, 24, c="accent", w=5, rot=18),
        _dot(40, 50, 3.0), _dot(60, 50, 3.0),
        _oval(50, 62, 8, 5.5, c="accent", w=3, fill=True),
        _arc(50, 66, 11, 10, 15, 165, c="main", w=3.5),
        _oval(50, 82, 6, 9, c="accent2", w=3.5, fill=True),
        _line(50, 67, 50, 76, c="main", w=3),
    ]


def _sk_house():
    return [
        _poly([(22, 82), (22, 45), (78, 45), (78, 82)], c="main", w=5, closed=True),
        _poly([(12, 47), (50, 14), (88, 47)], c="accent", w=6, closed=True, fill=True),
        _poly([(42, 82), (42, 60), (58, 60), (58, 82)], c="accent2", w=4, closed=True, fill=True),
        _dot(55, 72, 1.8, "main"),
        _poly([(28, 52), (40, 52), (40, 62), (28, 62)], c="accent2", w=3, closed=True),
        _line(34, 52, 34, 62, c="accent2", w=3), _line(28, 57, 40, 57, c="accent2", w=3),
        _poly([(66, 30), (66, 16), (74, 16), (74, 37)], c="accent2", w=4, closed=False),
        _arc(80, 10, 5, 5, 120, 340, c="accent2", w=3),
    ]


def _sk_sun():
    strokes = [_oval(50, 50, 20, 20, c="accent", w=6, fill=True), _dot(43, 46, 2.4, "dark"), _dot(57, 46, 2.4, "dark"),
               _arc(50, 52, 10, 9, 20, 160, c="dark", w=3.5)]
    for i in range(12):
        a = math.radians(i * 30)
        r1, r2 = (29, 42) if i % 2 == 0 else (30, 37)
        strokes.append(_line(50 + r1 * math.cos(a), 50 + r1 * math.sin(a), 50 + r2 * math.cos(a), 50 + r2 * math.sin(a),
                             c="main", w=4.5))
    return strokes


def _sk_flower():
    strokes = []
    for i in range(6):
        a = math.radians(i * 60 - 90)
        strokes.append(_oval(50 + 19 * math.cos(a), 38 + 19 * math.sin(a), 11, 16, c="main" if i % 2 else "accent",
                             w=4.5, rot=math.degrees(a) + 90, n=20))
    strokes += [
        _oval(50, 38, 9, 9, c="accent2", w=4, fill=True),
        _line(50, 47, 50, 90, c="accent2", w=5),
        _arc(50, 66, 16, 8, 180, 320, c="accent2", w=4.5),
        _arc(50, 78, 16, 8, 220, 360, c="accent2", w=4.5),
    ]
    return strokes


def _sk_star():
    return [_poly(_star_pts(50, 52, 42, 17), c="accent", w=6, closed=True, fill=True),
            _dot(43, 46, 2.2, "dark"), _dot(57, 46, 2.2, "dark")]


def _sk_heart():
    return [_poly(_heart_pts(50, 46, 2.35), c="main", w=6, closed=True, fill=True),
            _arc(36, 34, 7, 5, 190, 260, c="accent2", w=4)]


def _sk_smiley():
    return [
        _oval(50, 50, 40, 40, c="accent", w=6, fill=True),
        _dot(36, 40, 4.0, "dark"), _dot(64, 40, 4.0, "dark"),
        _arc(50, 52, 24, 22, 25, 155, c="dark", w=5),
    ]


def _sk_tree():
    return [
        _poly([(44, 88), (44, 58), (56, 58), (56, 88)], c="accent2", w=5, closed=True, fill=True),
        _oval(50, 36, 24, 24, c="main", w=5, fill=True),
        _oval(32, 46, 18, 18, c="main", w=5, fill=True),
        _oval(68, 46, 18, 18, c="main", w=5, fill=True),
        _line(44, 84, 36, 92, c="accent2", w=4), _line(56, 84, 64, 92, c="accent2", w=4),
    ]


def _sk_car():
    return [
        _poly([(10, 66), (16, 52), (32, 52), (42, 34), (66, 34), (76, 52), (90, 56), (90, 72), (10, 72)],
              c="main", w=5, closed=True, fill=True),
        _poly([(36, 50), (44, 39), (54, 39), (54, 50)], c="accent2", w=3, closed=True),
        _poly([(58, 50), (58, 39), (64, 39), (72, 50)], c="accent2", w=3, closed=True),
        _oval(28, 74, 11, 11, c="accent2", w=5, fill=True), _oval(72, 74, 11, 11, c="accent2", w=5, fill=True),
        _dot(28, 74, 3, "main"), _dot(72, 74, 3, "main"),
        _dot(86, 62, 2.5, "accent"), _line(4, 86, 96, 86, c="accent", w=3),
    ]


def _sk_rocket():
    return [
        _poly([(50, 8), (66, 34), (64, 72), (36, 72), (34, 34)], c="main", w=5, closed=True, fill=True),
        _oval(50, 42, 8, 8, c="accent2", w=4, fill=True),
        _poly([(36, 54), (20, 76), (36, 70)], c="accent", w=5, closed=True, fill=True),
        _poly([(64, 54), (80, 76), (64, 70)], c="accent", w=5, closed=True, fill=True),
        _poly([(43, 72), (57, 72), (50, 92)], c="accent2", w=4, closed=True),
        _poly([(44, 74), (50, 98), (56, 74)], c="accent2", w=4, closed=False),
        _dot(20, 22, 2.2), _dot(80, 16, 2.8), _dot(88, 38, 1.8),
    ]


def _sk_fish():
    return [
        _poly([(12, 50), (50, 24), (78, 50), (50, 76)], c="main", w=5, closed=True, fill=True),
        _poly([(78, 50), (94, 32), (90, 50), (94, 68)], c="accent", w=5, closed=True, fill=True),
        _dot(30, 44, 3.0, "accent2"),
        _arc(44, 50, 10, 20, -60, 60, c="accent2", w=3.5),
        _arc(52, 32, 10, 8, 190, 350, c="accent", w=4),
        _oval(12, 22, 4, 4, c="accent2", w=2.5), _oval(22, 12, 3, 3, c="accent2", w=2.5),
    ]


def _sk_butterfly():
    return [
        _oval(50, 54, 4, 22, c="accent2", w=4, fill=True),
        _oval(32, 36, 16, 18, c="main", w=5, fill=True, rot=-25),
        _oval(68, 36, 16, 18, c="main", w=5, fill=True, rot=25),
        _oval(34, 68, 12, 13, c="accent", w=5, fill=True, rot=20),
        _oval(66, 68, 12, 13, c="accent", w=5, fill=True, rot=-20),
        _arc(50, 30, 8, 10, 200, 260, c="accent2", w=3), _arc(50, 30, 8, 10, 280, 340, c="accent2", w=3),
        _dot(25, 34, 4.5, "accent2"), _dot(75, 34, 4.5, "accent2"),
    ]


def _sk_rainbow():
    strokes = []
    for i, c in enumerate(("accent2", "accent", "main", "accent2")):
        strokes.append(_arc(50, 78, 44 - i * 7, 44 - i * 7, 180, 360, c=c, w=7))
    strokes += [
        _oval(19, 78, 14, 9, c="main", w=4, fill=True), _oval(31, 78, 11, 8, c="main", w=4, fill=True),
        _oval(69, 78, 11, 8, c="main", w=4, fill=True), _oval(81, 78, 14, 9, c="main", w=4, fill=True),
        _line(8, 88, 92, 88, c="main", w=3),
    ]
    return strokes


def _sk_cloud():
    return [
        _oval(34, 58, 20, 16, c="main", w=5, fill=True),
        _oval(52, 44, 22, 18, c="main", w=5, fill=True),
        _oval(70, 58, 18, 15, c="main", w=5, fill=True),
        _line(22, 70, 80, 70, c="main", w=5),
        _line(36, 82, 40, 88, c="accent", w=3.5), _line(52, 82, 52, 92, c="accent", w=3.5),
        _line(68, 82, 64, 88, c="accent", w=3.5),
    ]


def _sk_moon():
    return [
        _S(_ell_pts(48, 50, 34, 34, n=30, a0=55, a1=305), c="accent", w=6, closed=True, fill=True),
        _poly(_star_pts(78, 26, 9, 4), c="main", w=3, closed=True, fill=True),
        _poly(_star_pts(84, 58, 6, 2.8), c="main", w=3, closed=True, fill=True),
        _poly(_star_pts(66, 82, 5, 2.3), c="main", w=3, closed=True, fill=True),
    ]


def _sk_mountain():
    return [
        _poly([(6, 84), (36, 32), (56, 64), (70, 44), (94, 84)], c="main", w=5, closed=True, fill=True),
        _poly([(27, 48), (36, 32), (46, 48), (40, 44), (36, 50), (32, 44)], c="accent2", w=4, closed=True, fill=True),
        _poly([(62, 56), (70, 44), (79, 58), (74, 54), (70, 59), (66, 54)], c="accent2", w=3.5, closed=True, fill=True),
        _oval(80, 20, 10, 10, c="accent", w=4, fill=True),
        _line(4, 88, 96, 88, c="accent", w=3),
    ]


def _sk_robot():
    return [
        _poly([(24, 30), (76, 30), (76, 64), (24, 64)], c="main", w=5, closed=True, fill=True),
        _dot(38, 44, 5, "accent2"), _dot(62, 44, 5, "accent2"),
        _line(36, 55, 64, 55, c="accent2", w=4),
        _poly([(36, 64), (36, 84), (64, 84), (64, 64)], c="accent", w=5, closed=True),
        _line(36, 72, 16, 80, c="main", w=5), _line(64, 72, 84, 80, c="main", w=5),
        _line(50, 30, 50, 16, c="main", w=4), _dot(50, 12, 4, "accent2"),
        _line(42, 84, 42, 94, c="accent", w=5), _line(58, 84, 58, 94, c="accent", w=5),
    ]


def _sk_bird():
    return [
        _S(_bez((18, 52), (34, 30), (62, 30), (80, 48), 18), c="main", w=5),
        _S(_bez((80, 48), (64, 68), (36, 68), (18, 52), 18), c="main", w=5),
        _arc(50, 48, 18, 14, 200, 340, c="accent", w=4.5),
        _poly([(80, 46), (94, 52), (80, 56)], c="accent2", w=4, closed=True, fill=True),
        _dot(30, 46, 2.8, "dark"),
        _line(44, 66, 40, 82, c="accent2", w=4), _line(54, 66, 58, 82, c="accent2", w=4),
    ]


def _sk_icecream():
    return [
        _poly([(30, 46), (70, 46), (50, 94)], c="accent", w=5, closed=True, fill=True),
        _line(38, 58, 56, 78, c="accent2", w=2.5), _line(62, 58, 44, 78, c="accent2", w=2.5),
        _arc(50, 42, 22, 20, 180, 360, c="main", w=5),
        _arc(50, 42, 22, 16, 0, 180, c="main", w=5),
        _oval(50, 16, 5, 5, c="accent2", w=3, fill=True),
    ]


def _sk_pizza():
    return [
        _poly([(50, 10), (86, 84), (14, 84)], c="accent", w=5, closed=True, fill=True),
        _line(18, 84, 82, 84, c="accent2", w=9),
        _oval(50, 54, 6, 6, c="main", w=3.5, fill=True),
        _oval(38, 72, 5, 5, c="main", w=3.5, fill=True), _oval(62, 70, 5, 5, c="main", w=3.5, fill=True),
        _oval(50, 30, 4.5, 4.5, c="main", w=3, fill=True),
    ]


def _sk_boat():
    return [
        _poly([(12, 64), (88, 64), (76, 84), (24, 84)], c="main", w=5, closed=True, fill=True),
        _line(50, 64, 50, 16, c="accent", w=4),
        _poly([(54, 22), (54, 58), (82, 58)], c="accent2", w=4, closed=True, fill=True),
        _poly([(46, 30), (46, 58), (22, 58)], c="accent", w=4, closed=True, fill=True),
        _arc(24, 90, 12, 4, 180, 360, c="accent2", w=3), _arc(52, 90, 12, 4, 180, 360, c="accent2", w=3),
        _arc(80, 90, 10, 4, 180, 360, c="accent2", w=3),
    ]


def _sk_balloon():
    return [
        _oval(50, 36, 24, 30, c="main", w=5, fill=True),
        _poly([(45, 66), (55, 66), (50, 74)], c="main", w=4, closed=True),
        _S(_bez((50, 74), (38, 82), (62, 88), (48, 96), 16), c="accent", w=3.5),
        _arc(40, 30, 8, 12, 170, 250, c="accent2", w=4),
    ]


def _sk_crown():
    return [
        _poly([(14, 78), (10, 32), (32, 52), (50, 20), (68, 52), (90, 32), (86, 78)], c="accent", w=5, closed=True, fill=True),
        _line(16, 78, 84, 78, c="main", w=6),
        _dot(50, 34, 4.5, "accent2"), _dot(28, 66, 4, "main"), _dot(50, 66, 4, "main"), _dot(72, 66, 4, "main"),
    ]


def _sk_ghost():
    pts = _ell_pts(50, 44, 30, 30, n=20, a0=180, a1=360)
    pts += [(80, 86), (68, 76), (58, 86), (50, 76), (42, 86), (32, 76), (20, 86)]
    return [
        _poly(pts, c="main", w=5, closed=True, fill=True),
        _dot(38, 46, 4.5, "dark"), _dot(62, 46, 4.5, "dark"),
        _oval(50, 60, 6, 8, c="dark", w=3.5),
    ]


def _sk_note():
    return [
        _oval(28, 74, 11, 8, c="main", w=4, fill=True, rot=-20),
        _oval(68, 66, 11, 8, c="main", w=4, fill=True, rot=-20),
        _line(38, 72, 38, 24, c="main", w=6), _line(78, 64, 78, 16, c="main", w=6),
        _poly([(38, 24), (78, 16), (78, 30), (38, 38)], c="accent", w=5, closed=True, fill=True),
    ]


def _sk_lightning():
    return [_poly([(56, 6), (24, 52), (46, 52), (36, 94), (78, 40), (54, 40), (70, 6)],
                  c="accent", w=5, closed=True, fill=True)]


def _sk_spiral():
    strokes = []
    for k, c in enumerate(("main", "accent", "accent2")):
        pts = []
        for i in range(70):
            a = i / 70 * 4.6 * math.pi
            r = 2 + i * 0.55
            pts.append((50 + r * math.cos(a + k * 1.1) * 0.95, 50 + r * math.sin(a + k * 1.1) * 0.9))
        strokes.append(_S(pts, c=c, w=5 - k))
    return strokes


SKETCHES = {
    "cat": _sk_cat, "dog": _sk_dog, "house": _sk_house, "sun": _sk_sun, "flower": _sk_flower,
    "star": _sk_star, "heart": _sk_heart, "smiley": _sk_smiley, "tree": _sk_tree, "car": _sk_car,
    "rocket": _sk_rocket, "fish": _sk_fish, "butterfly": _sk_butterfly, "rainbow": _sk_rainbow,
    "cloud": _sk_cloud, "moon": _sk_moon, "mountain": _sk_mountain, "robot": _sk_robot,
    "bird": _sk_bird, "ice cream": _sk_icecream, "pizza": _sk_pizza, "boat": _sk_boat,
    "balloon": _sk_balloon, "crown": _sk_crown, "ghost": _sk_ghost, "music note": _sk_note,
    "lightning": _sk_lightning, "spiral": _sk_spiral,
}

SUBJECT_ALIASES = {
    "kitty": "cat", "pussycat": "cat", "billi": "cat", "billa": "cat",
    "puppy": "dog", "kutta": "dog", "kutte": "dog", "home": "house", "ghar": "house",
    "sunshine": "sun", "suraj": "sun", "phool": "flower", "phul": "flower", "tara": "star", "sitara": "star",
    "dil": "heart", "happy face": "smiley", "smile": "smiley", "smile face": "smiley", "face": "smiley",
    "tree": "tree", "ped": "tree", "automobile": "car", "gaadi": "car", "gadi": "car",
    "ship": "boat", "nauka": "boat", "icecream": "ice cream", "ice-cream": "ice cream", "cone": "ice cream",
    "musical note": "music note", "music note": "music note", "lightning bolt": "lightning",
    "bolt": "lightning", "crescent": "moon", "chand": "moon", "badal": "cloud", "pahad": "mountain",
    "parrot": "bird", "chidiya": "bird", "machli": "fish", "titli": "butterfly", "gubbara": "balloon",
    "taj": "crown", "mukut": "crown", "bhoot": "ghost", "jinn": "ghost", "robot": "robot", "bot": "robot",
    "pizza slice": "pizza", "garden": "flower", "flower pot": "flower", "sunflower": "flower",
    "rainbow": "rainbow", "rocket ship": "rocket", "spaceship": "rocket", "star fish": "star",
    "random": "random", "anything": "random", "something": "random", "surprise": "random", "doodle": "random",
    "drawing": "random", "sketch": "random", "picture": "random", "art": "random", "artwork": "random",
    "painting": "random", "illustration": "random", "randomly": "random", "whatever": "random",
}

_ALIAS_KEYS: dict[str, str] = {}


def _norm_subject_key(s: str) -> str:
    return " ".join(re.sub(r"[^a-z\s]+", " ", (s or "").lower()).split())


for _name in SKETCHES:
    _ALIAS_KEYS[_norm_subject_key(_name)] = _name
for _alias, _name in SUBJECT_ALIASES.items():
    _ALIAS_KEYS.setdefault(_norm_subject_key(_alias), _name)


def exact_subject(text: str) -> str | None:
    """True only when the whole phrase is just a subject name ('a cat', 'house', 'something random')."""
    raw = (text or "").lower().strip().strip(" .!")
    raw = re.sub(r"^(?:me\s+|for\s+me\s+)?(?:a\s+|an\s+|the\s+|some\s+|one\s+)?", "", raw).strip()
    return _ALIAS_KEYS.get(_norm_subject_key(raw))


SUBJECT_NAMES = list(SKETCHES) + ["random"]


def subjects_text() -> str:
    return ", ".join(SUBJECT_NAMES)


COLORS = ["#FF5A5F", "#FF9F1C", "#FFD60A", "#34D399", "#22D3EE", "#38BDF8", "#818CF8", "#C084FC", "#F472B6",
          "#FB7185", "#FDBA74", "#A3E635"]
TEXT_COLORS = ["#FF5A5F", "#FF9F1C", "#FFD60A", "#34D399", "#22D3EE", "#60A5FA", "#C084FC", "#F472B6", "#FFFFFF"]
COLOR_NAMES = {
    "red": "#FF4D4F", "laal": "#FF4D4F", "orange": "#FF9F1C", "yellow": "#FFD60A", "green": "#34D399",
    "hara": "#34D399", "blue": "#38BDF8", "neela": "#38BDF8", "cyan": "#22D3EE", "teal": "#14B8A6",
    "purple": "#C084FC", "violet": "#A78BFA", "baingani": "#C084FC", "pink": "#F472B6", "gulabi": "#F472B6",
    "white": "#FFFFFF", "safed": "#FFFFFF", "black": "#111827", "kala": "#111827", "gold": "#FBBF24",
    "golden": "#FBBF24", "magenta": "#E879F9", "indigo": "#818CF8",
}


def parse_color(value) -> str | None:
    if not value:
        return None
    s = str(value).strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s.upper()
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return "#" + "".join(ch * 2 for ch in s[1:]).upper()
    return COLOR_NAMES.get(s)


def resolve_subject(subject: str) -> str | None:
    """Map free text ('a cute kitty', 'zero kata' is not here) to a built-in subject or 'random'."""
    raw = (subject or "").lower().strip()
    if not raw:
        return None
    raw = re.sub(r"\b(?:on|across|over)\s+(?:the\s+|my\s+)?(?:whole\s+)?screen\b", " ", raw)
    raw = re.sub(r"\b(?:randomly|anywhere|right now|please|for me|on screen)\b", " ", raw)
    raw = re.sub(r"[^a-z\s-]+", " ", raw)
    raw = " ".join(raw.split())
    if not raw:
        return None
    # direct / alias phrases (longest first, whole words)
    for key in sorted(list(SKETCHES) + list(SUBJECT_ALIASES), key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(key)}(?![a-z])", raw):
            return SUBJECT_ALIASES.get(key, key)
    return None


# ------------------------------------------------------------------ random doodles and palette
def _random_doodle(rng: random.Random):
    """Unique playful abstract doodle: spiral/loops, a poly-star/blob, waves and dots."""
    strokes = []
    # 1. big loopy scribble / spiral
    pts = []
    turns = rng.uniform(2.4, 4.6)
    direction = rng.choice((-1, 1))
    rot = rng.uniform(0, 2 * math.pi)
    cx, cy = rng.uniform(36, 64), rng.uniform(38, 62)
    scale = rng.uniform(24, 38)
    for i in range(60):
        t = i / 59
        a = direction * t * turns * 2 * math.pi + rot
        r = scale * (0.18 + 0.82 * t) * (1 + 0.08 * math.sin(a * 3))
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a) * 0.92))
    strokes.append(_S(pts, c="main", w=5.5))
    # 2. closed star / blob
    k = rng.choice((5, 6, 7, 8))
    star = _star_pts(rng.uniform(30, 70), rng.uniform(30, 70), rng.uniform(14, 24), rng.uniform(6, 11),
                     points=k, rot=rng.uniform(-90, 90))
    strokes.append(_poly(star, c="accent", w=4.5, closed=True, fill=True))
    # 3. wave / zigzag
    wave = []
    x0 = rng.uniform(8, 22)
    y0 = rng.uniform(72, 88)
    length = rng.uniform(55, 76)
    amp = rng.uniform(4, 10)
    freq = rng.uniform(2.5, 5.5)
    for i in range(26):
        x = x0 + length * i / 25
        wave.append((x, y0 + amp * math.sin(i / 25 * freq * 2 * math.pi)))
    strokes.append(_S(wave, c="accent2", w=4.5))
    # 4. scattered little shapes
    for _ in range(rng.randint(3, 5)):
        x, y = rng.uniform(10, 90), rng.uniform(12, 88)
        kind = rng.choice(("dot", "ring", "star", "loop"))
        col = rng.choice(("main", "accent", "accent2"))
        if kind == "dot":
            strokes.append(_dot(x, y, rng.uniform(2.2, 4.2), col))
        elif kind == "ring":
            r = rng.uniform(4, 8)
            strokes.append(_oval(x, y, r, r, c=col, w=4, n=16))
        elif kind == "star":
            strokes.append(_poly(_star_pts(x, y, rng.uniform(6, 10), rng.uniform(2.5, 4.5), 5), c=col, w=3.5,
                                closed=True))
        else:
            strokes.append(_oval(x, y, rng.uniform(8, 14), rng.uniform(4, 8), c=col, w=4, rot=rng.uniform(0, 180), n=16))
    return strokes


def _palette(rng: random.Random, color: str | None):
    main = parse_color(color) if color else None
    if not main:
        main = rng.choice(COLORS)
    rest = [c for c in COLORS if c != main]
    rng.shuffle(rest)
    return {"main": main, "accent": rest[0], "accent2": rest[1], "dark": "#111827"}


# ------------------------------------------------------------------ placement + scenes
def _position_xy(position: str) -> tuple[float, float] | None:
    p = (position or "").lower().strip()
    p = re.sub(r"\b(?:at|in|on|the|of)\b", " ", p)
    p = " ".join(p.split())
    if not p or p in ("random", "anywhere", "any place", "somewhere", "randomly", "somewhere random"):
        return None
    table = {
        "top left": (0.24, 0.24), "upper left": (0.24, 0.24), "top left corner": (0.24, 0.24),
        "top right": (0.76, 0.24), "upper right": (0.76, 0.24), "top right corner": (0.76, 0.24),
        "top center": (0.5, 0.2), "top centre": (0.5, 0.2), "top": (0.5, 0.2), "top middle": (0.5, 0.2),
        "center": (0.5, 0.48), "centre": (0.5, 0.48), "middle": (0.5, 0.48), "middle of the screen": (0.5, 0.48),
        "middle center": (0.5, 0.48), "middle centre": (0.5, 0.48), "beech": (0.5, 0.48), "beech mein": (0.5, 0.48),
        "bottom left": (0.25, 0.78), "lower left": (0.25, 0.78), "bottom left corner": (0.25, 0.78),
        "bottom right": (0.75, 0.78), "lower right": (0.75, 0.78), "bottom right corner": (0.75, 0.78),
        "bottom center": (0.5, 0.8), "bottom centre": (0.5, 0.8), "bottom": (0.5, 0.8), "bottom middle": (0.5, 0.8),
        "left": (0.22, 0.48), "left side": (0.22, 0.48), "middle left": (0.22, 0.48),
        "right": (0.78, 0.48), "right side": (0.78, 0.48), "middle right": (0.78, 0.48),
        "left corner": (0.24, 0.24), "right corner": (0.76, 0.24),
    }
    return table.get(p)


def _pick_center(rng: random.Random, half_w: float, half_h: float, position: str):
    explicit = _position_xy(position)
    mx, my = 0.035, 0.045
    if explicit:
        x = min(1 - mx - half_w, max(mx + half_w, explicit[0]))
        y = min(1 - my - half_h, max(my + half_h, explicit[1]))
        cx, cy = x, y
    else:
        best, best_score = None, -1.0
        lo_x, hi_x = mx + half_w, 1 - mx - half_w
        lo_y, hi_y = my + half_h, 1 - my - half_h
        if hi_x < lo_x:
            lo_x = hi_x = 0.5
        if hi_y < lo_y:
            lo_y = hi_y = 0.5
        for _ in range(26):
            cx, cy = rng.uniform(lo_x, hi_x), rng.uniform(lo_y, hi_y)
            score = 9.0
            for bx, by, bw, bh in list(_RECENT_BOXES):
                # normalized distance between box centres relative to sizes
                dx = abs(cx - bx) / max(0.05, (bw + 2 * half_w) * 0.5)
                dy = abs(cy - by) / max(0.05, (bh + 2 * half_h) * 0.5)
                score = min(score, max(dx, dy))
            score += rng.random() * 0.25
            if score > best_score:
                best, best_score = (cx, cy), score
        cx, cy = best
    _RECENT_BOXES.append((round(cx, 3), round(cy, 3), round(half_w * 2, 3), round(half_h * 2, 3)))
    return round(cx, 4), round(cy, 4)


def _place_sketch(strokes: list[dict], rng: random.Random, position: str, color: str | None, aspect: float):
    xs = [x for st in strokes for x, _ in st["pts"]]
    ys = [y for st in strokes for _, y in st["pts"]]
    # local bounding box
    bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
    bw, bh = max(1.0, bx1 - bx0), max(1.0, by1 - by0)
    # desired width fraction of the screen width (in pixels -> normalized x)
    width_frac = rng.uniform(0.30, 0.44)
    if bw > bh * 1.5:
        width_frac *= 0.92
    w_x = width_frac                         # normalized width (fraction of screen width)
    # pixel height = w_x * W * (bh/bw); as a fraction of screen height H that is w_x * aspect * (bh/bw)
    w_y = width_frac * aspect * (bh / bw)
    max_h = 0.78
    if w_y > max_h:
        w_y = max_h
        w_x = w_y / aspect * (bw / bh)
    half_w, half_h = w_x / 2, w_y / 2
    cx, cy = _pick_center(rng, half_w, half_h, position)
    pal = _palette(rng, color)
    out = []
    for st in strokes:
        col = pal.get(st.get("c", "main"), pal["main"])
        pts = []
        for x, y in st["pts"]:
            nx = cx + ((x - bx0) / bw - 0.5) * w_x
            ny = cy + ((y - by0) / bh - 0.5) * w_y
            pts.append([round(max(0.0, min(1.0, nx)), 4), round(max(0.0, min(1.0, ny)), 4)])
        out.append({"type": "stroke", "points": pts, "color": col, "width": round(float(st.get("w", 5.0)), 2),
                    "closed": bool(st.get("closed")), "fill": bool(st.get("fill"))})
    return out


def plan_drawing(subject: str, position: str = "random", color=None, rng: random.Random | None = None,
                 aspect: float | None = None, stay: bool = True, hold: float | None = None) -> dict | None:
    """Return a drawing scene for a built-in subject ('random' included), or None if unknown.

    Drawings stay on screen until "clear the screen"/"remove that" (stay=True, default); pass stay=False or
    hold=<seconds> for temporary art.
    """
    rng = rng or random.Random()
    aspect = float(aspect or _ASPECT or 16 / 9)
    if color is None:
        color = detect_color(subject or "")
    key = resolve_subject(subject or "random")
    if key is None:
        return None
    if key == "random":
        # mostly a recognisable sketch, often a unique procedural doodle
        if rng.random() < 0.45:
            strokes = _random_doodle(rng)
            title = "a random doodle"
        else:
            key = rng.choice(list(SKETCHES))
            strokes = SKETCHES[key]()
            title = f"a {key}"
    else:
        strokes = SKETCHES[key]()
        title = f"a {key}"
    elements = _place_sketch(strokes, rng, position or "random", color, aspect)
    total_pts = sum(len(e["points"]) for e in elements)
    if key == "random" and title == "a random doodle":
        pretty = "a random doodle"
    else:
        pretty = ("an " if key[:1].lower() in "aeiou" else "a ") + key
    hold_val = max(0.0, float(hold)) if hold is not None else (0.0 if stay else 22.0)
    return {"kind": "drawing", "title": pretty,
            "elements": elements,
            "draw_secs": round(min(4.2, max(1.5, total_pts * 0.012)), 2),
            "hold": hold_val, "fade": 1.0, "persistent": hold_val <= 0}


# positions discovered inside free text
_POS_WORDS = [
    ("top left", r"\b(?:top|upper)[\s-]+left(?:\s+corner)?\b"), ("top right", r"\b(?:top|upper)[\s-]+right(?:\s+corner)?\b"),
    ("bottom left", r"\b(?:bottom|lower)[\s-]+left(?:\s+corner)?\b"),
    ("bottom right", r"\b(?:bottom|lower)[\s-]+right(?:\s+corner)?\b"),
    ("top center", r"\btop[\s-]+(?:center|centre|middle)\b"), ("bottom center", r"\bbottom[\s-]+(?:center|centre|middle)\b"),
    ("middle left", r"\b(?:middle|centre|center)[\s-]+left\b"), ("middle right", r"\b(?:middle|centre|center)[\s-]+right\b"),
    ("top", r"(?:\b(?:at|on|near)\s+the\s+top\b|\btop\s+of\s+(?:the\s+)?screen\b)"),
    ("bottom", r"(?:\b(?:at|on|near)\s+the\s+bottom\b|\bbottom\s+of\s+(?:the\s+)?screen\b)"),
    ("left", r"(?:\b(?:on|at|to)\s+the\s+left(?:\s+side)?\b|\bleft\s+side\b)"),
    ("right", r"(?:\b(?:on|at|to)\s+the\s+right(?:\s+side)?\b|\bright\s+side\b)"),
    ("center", r"\b(?:center|centre|middle)(?:\s+of\s+(?:the\s+)?screen)?\b|\bbeech\s+mein\b"),
]


def detect_position(text: str) -> str:
    low = (text or "").lower()
    for name, pat in _POS_WORDS:
        if re.search(pat, low):
            return name
    if re.search(r"\b(?:random(?:ly)?|anywhere|somewhere)\b", low):
        return "random"
    return "random"


def detect_color(text: str) -> str | None:
    m = re.search(r"\b(?:in|with|using|of)?\s*(red|orange|yellow|green|blue|cyan|teal|purple|violet|pink|white|black|"
                  r"gold|golden|magenta|indigo|laal|hara|neela|baingani|gulabi|safed|kala)(?:\s+colou?r)?\b",
                  (text or "").lower())
    return m.group(1) if m else None


def _wrap_text(text: str, size: float, aspect: float) -> list[str]:
    """Wrap into balanced lines that fit ~72% of the screen width at this font size."""
    max_w = 0.72
    char_w = 0.56 * size / max(aspect, 0.3)   # approximate character width as fraction of screen width
    max_chars = max(6, int(max_w / char_w))
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in str(text).splitlines()]
    paragraphs = [p for p in paragraphs if p]
    lines: list[str] = []
    for para in paragraphs:
        if len(para) <= max_chars:
            lines.append(para)
            continue
        words = para.split(" ")
        cur = ""
        for w in words:
            if len(w) > max_chars:
                if cur:
                    lines.append(cur)
                    cur = ""
                for i in range(0, len(w), max_chars):
                    lines.append(w[i:i + max_chars])
                continue
            cand = (cur + " " + w).strip()
            if len(cand) <= max_chars:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines or [""]


def _size_fraction(n: int, size=None) -> float:
    base = max(0.038, min(0.092, 0.075 * (22.0 / max(22.0, n)) ** 0.28))
    if isinstance(size, bool) or size is None:
        return base
    if isinstance(size, (int, float)):
        return max(0.026, min(0.17, float(size)))
    if isinstance(size, str):
        key = size.strip().lower()
        if key in _SIZE_SCALE:
            return max(0.026, min(0.17, base * _SIZE_SCALE[key]))
        try:
            return max(0.026, min(0.17, float(key)))
        except ValueError:
            return base
    return base


def _background_color(background) -> str | None:
    if background is None or background is False:
        return None
    if isinstance(background, str):
        b = background.strip().lower()
        if not b or b in ("none", "no", "transparent", "off"):
            return None
        return parse_color(b) or "#0B1220"
    return "#0B1220"


def plan_text(text: str, position: str = "random", color=None, rng: random.Random | None = None,
              aspect: float | None = None, avoid: bool = True, size=None, background=None,
              stay: bool = True, hold: float | None = None) -> dict | None:
    """Handwriting-style (or bubble) text on screen: exact words, punctuation and Unicode preserved.

    The text stays until cleared by default (Skydive-style); pass stay=False or hold=<seconds> for temporary
    notes. `size` can be 'small'/'medium'/'large'/'huge' or a font-height fraction; `background` adds a coloured
    rounded text bubble ('dark', 'blue', '#112233' or True for the default dark bubble).
    """
    rng = rng or random.Random()
    aspect = float(aspect or _ASPECT or 16 / 9)
    if text is None:
        return None
    t = str(text).strip()
    if not t or len(t) > MAX_TEXT:
        return None
    # strip surrounding matching quotes only
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"“'‘":
        t = t[1:-1].strip()
    if not t:
        return None
    # choose font size to fit up to 4 lines
    n = len(t)
    size = _size_fraction(n, size)
    floor = min(0.032, size)
    lines = _wrap_text(t, size, aspect)
    for _ in range(12):
        if len(lines) <= 4:
            break
        size = max(floor, size * 0.88)
        lines = _wrap_text(t, size, aspect)
        if size <= floor:
            break
    char_w = 0.56 * size / max(aspect, 0.3)
    max_len = max(len(ln) for ln in lines)
    half_w = min(0.47, max(0.08, max_len * char_w / 2 + 0.028))
    half_h = min(0.45, (len(lines) * size * 1.18 * aspect) / 2 + 0.028)
    # half_h is in normalized y: size*aspect is line height as fraction of width -> convert to height fraction by /aspect
    half_h = min(0.45, (len(lines) * size * 1.2) / 2 + 0.03)
    explicit = _position_xy(position)
    if explicit:
        cx = min(1 - 0.025 - half_w, max(0.025 + half_w, explicit[0]))
        cy = min(1 - 0.03 - half_h, max(0.03 + half_h, explicit[1]))
        _RECENT_BOXES.append((round(cx, 3), round(cy, 3), round(half_w * 2, 3), round(half_h * 2, 3)))
    elif avoid:
        cx, cy = _pick_center(rng, half_w, half_h, position)
    else:
        cx, cy = 0.5, 0.48
    pos_known = explicit is not None
    rotation = round(rng.uniform(-3, 3), 1) if pos_known else round(rng.uniform(-9, 9), 1)
    col = parse_color(color) if color else None
    if not col or col.upper() == "#111827":
        col = rng.choice(TEXT_COLORS)
    bg = _background_color(background)
    element = {"type": "text", "text": t, "lines": lines, "x": cx, "y": cy, "size": round(size, 4),
               "rotation": rotation, "color": col, "underline": rng.random() < 0.55 and not pos_known,
               "weight": rng.choice((600, 700))}
    if bg:
        element["background"] = bg
    draw_secs = round(min(2.6, max(0.7, 0.45 + len(t) * 0.035)), 2)
    if hold is not None:
        hold_val = max(0.0, float(hold))
    elif stay is False:
        hold_val = round(max(11.0, min(26.0, 8.0 + len(t) * 0.14)), 1)
    else:
        hold_val = 0.0
    return {"kind": "text", "title": "writing", "elements": [element], "draw_secs": draw_secs,
            "hold": hold_val, "fade": 0.9, "persistent": hold_val <= 0}


def plan_write(text: str, position: str = "random", color=None, rng: random.Random | None = None,
               size=None, background=None, stay: bool = True, hold: float | None = None) -> dict | None:
    return plan_text(text, position=position, color=color, rng=rng, size=size, background=background,
                     stay=stay, hold=hold)


# ------------------------------------------------------------------ annotations (arrows, circles, bubbles)
def _ann_stroke(pts, color: str, width: float = 6.0, closed: bool = False, fill: bool = False) -> dict:
    return {"type": "stroke", "points": [[round(max(0.0, min(1.0, x)), 4), round(max(0.0, min(1.0, y)), 4)]
                                        for x, y in pts],
            "color": color, "width": width, "closed": closed, "fill": fill}


def plan_annotation(box: tuple[float, float, float, float], label: str = "", style: str = "circle",
                    color=None, background=None, aspect: float | None = None, stay: bool = True) -> dict:
    """Point at a screen area: circle/box/highlight/underline an element or draw an arrow + text bubble.

    `box` is (x, y, w, h) in normalized screen coordinates (0..1, y is the fraction of screen height).
    """
    rng = random.Random(7)
    aspect = float(aspect or _ASPECT or 16 / 9)
    x, y, w, h = (float(v) for v in box)
    w, h = max(0.004, w), max(0.004, h)
    cx, cy = x + w / 2, y + h / 2
    style = (style or "circle").strip().lower()
    style = {"point": "pointer", "arrow": "arrow", "circle": "circle", "ellipse": "circle", "oval": "circle",
             "box": "box", "rectangle": "box", "rect": "box", "highlight": "highlight", "underline": "underline",
             "pointer": "pointer"}.get(style, "circle")
    col = parse_color(color) if color else None
    if not col or col.upper() == "#111827":
        col = "#38BDF8"
    pad_x, pad_y = 0.018, 0.018
    strokes: list[dict] = []
    label_xy: tuple[float, float] | None = None
    if style == "circle":
        rx, ry = w / 2 + pad_x, h / 2 + pad_y
        pts = [(cx + rx * math.cos(2 * math.pi * i / 40), cy + ry * math.sin(2 * math.pi * i / 40) + 0.004 * math.sin(i * 0.9))
               for i in range(40)]
        strokes.append(_ann_stroke(pts, col, 6.5, closed=True))
        label_xy = (cx, max(0.06, y - 0.075))
    elif style in ("box", "highlight"):
        x0, y0, x1, y1 = x - pad_x, y - pad_y, x + w + pad_x, y + h + pad_y
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if style == "highlight":
            strokes.append(_ann_stroke(pts, col, 2.5, closed=True, fill=True))
        else:
            strokes.append(_ann_stroke(pts, col, 6.0, closed=True))
        label_xy = (cx, max(0.06, y - 0.075))
    elif style == "underline":
        pts = []
        n = 22
        for i in range(n + 1):
            t = i / n
            pts.append((x - 0.015 + (w + 0.03) * t, y + h + 0.014 + 0.006 * math.sin(t * 9.0)))
        strokes.append(_ann_stroke(pts, col, 6.0))
        label_xy = (cx, min(0.94, y + h + 0.062))
    elif style == "arrow":
        ry_box = h / 2 + pad_y
        if cy > 0.30:
            sx, sy = max(0.08, min(0.92, cx - max(0.10, w * 0.55) - 0.06)), max(0.06, y - max(0.11, h * 1.7) - 0.05)
            ex, ey = max(0.04, x - pad_x * 0.4), min(0.97, cy)
            if abs(sx - ex) < 0.04:      # start almost straight above -> point down to the top edge
                ex, ey = cx, max(0.03, y - pad_y)
        else:
            sx, sy = max(0.08, min(0.92, cx + max(0.10, w * 0.55) + 0.06)), min(0.93, y + h + max(0.11, h * 1.7) + 0.05)
            ex, ey = min(0.96, x + w + pad_x * 0.4), max(0.03, min(0.97, cy))
        # curved shaft with a slight bow
        mx, my = (sx + ex) / 2, (sy + ey) / 2
        dx, dy = ex - sx, ey - sy
        norm = math.hypot(dx, dy) or 1.0
        bow = 0.035 if style == "arrow" else 0.0
        qx, qy = mx + (-dy / norm) * bow, my + (dx / norm) * bow
        pts = []
        for i in range(19):
            t = i / 18
            u = 1 - t
            pts.append((u * u * sx + 2 * u * t * qx + t * t * ex, u * u * sy + 2 * u * t * qy + t * t * ey))
        strokes.append(_ann_stroke(pts, col, 6.5))
        # arrowhead pointing along the final direction of the curve
        tx, ty = ex - qx, ey - qy
        tn = math.hypot(tx, ty) or 1.0
        tx, ty = tx / tn, ty / tn
        head = 0.026
        for side in (-1, 1):
            ang = math.radians(28) * side
            hx = -(tx * math.cos(ang) - ty * math.sin(ang)) * head
            hy = -(tx * math.sin(ang) + ty * math.cos(ang)) * head
            strokes.append(_ann_stroke([(ex, ey), (ex + hx, ey + hy)], col, 6.5))
        label_xy = (min(0.75, max(0.25, sx)), max(0.07, sy - 0.065))
    else:  # pointer: target ring + bright dot + short tick arrow
        rx, ry = w / 2 + pad_x, h / 2 + pad_y
        pts = [(cx + rx * math.cos(2 * math.pi * i / 36), cy + ry * math.sin(2 * math.pi * i / 36)) for i in range(36)]
        strokes.append(_ann_stroke(pts, col, 4.5, closed=True))
        dot = [(cx + 0.012 * math.cos(2 * math.pi * i / 18), cy + 0.012 * aspect * 0.6 * math.sin(2 * math.pi * i / 18))
               for i in range(18)]
        strokes.append(_ann_stroke(dot, col, 2.0, closed=True, fill=True))
        # little arrow pointing at the target from above-left
        sx, sy = max(0.06, x - 0.035), max(0.05, y - 0.07)
        ex, ey = max(0.03, x - 0.006), max(0.03, y - 0.010)
        strokes.append(_ann_stroke([(sx, sy), (ex, ey)], col, 5.5))
        ddx, ddy = ex - sx, ey - sy
        dn = math.hypot(ddx, ddy) or 1.0
        ddx, ddy = ddx / dn, ddy / dn
        for side in (-1, 1):
            ang = math.radians(30) * side
            hx = -(ddx * math.cos(ang) - ddy * math.sin(ang)) * 0.022
            hy = -(ddx * math.sin(ang) + ddy * math.cos(ang)) * 0.022
            strokes.append(_ann_stroke([(ex, ey), (ex + hx, ey + hy)], col, 5.0))
        label_xy = (min(0.75, max(0.26, sx + 0.06)), max(0.07, sy - 0.04))
    elements = list(strokes)
    if label and str(label).strip():
        lab = " ".join(str(label).split())[:140]
        lx, ly = label_xy or (cx, max(0.07, y - 0.08))
        lsize = 0.040
        lines = _wrap_text(lab, lsize, aspect)
        if len(lines) > 3:
            lsize = 0.032
            lines = _wrap_text(lab, lsize, aspect)
        max_len = max(len(ln) for ln in lines)
        half_w = min(0.46, max(0.06, max_len * 0.56 * lsize / max(aspect, 0.3) / 2 + 0.025))
        half_h = min(0.25, len(lines) * lsize * 1.25 / 2 + 0.02)
        lx = min(1 - 0.02 - half_w, max(0.02 + half_w, lx))
        ly = min(1 - 0.03 - half_h, max(0.03 + half_h, ly))
        bg = _background_color(background if background is not None else "#0B1220")
        elements.append({"type": "text", "text": lab, "lines": lines, "x": round(lx, 4), "y": round(ly, 4),
                         "size": round(lsize, 4), "rotation": 0.0, "color": "#FFFFFF", "underline": False,
                         "weight": 700, "background": bg or "#0B1220"})
    hold_val = 0.0 if stay else 12.0
    title = {"arrow": "arrow", "circle": "circle", "box": "box", "highlight": "highlight", "underline": "underline",
             "pointer": "pointer"}.get(style, "annotation")
    return {"kind": "annotation", "title": title, "elements": elements, "draw_secs": 0.75,
            "hold": hold_val, "fade": 0.8, "persistent": hold_val <= 0}
