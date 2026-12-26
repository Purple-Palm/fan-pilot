"""Draws a fan out of pixels: the blades of its model, a hub, and a dial for the speed around it. Needs Qt; models.py knows the shapes
and how large the pixels have to be.
"""

import array, functools, math
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor, QImage, QPainter
from draw import BG, PANEL2, TRACK, WHITE, lerp
import models

OPEN = 0.25  # the part of the circle at the bottom that the dial leaves free
TONES = 4  # how many a blade has, from its bright front edge to the dark back
FAST = QImage.Format.Format_ARGB32_Premultiplied  # Qt enlarges pictures in this format several times faster than others
color = lambda c: QColor(*c).rgba()


@functools.lru_cache(32)
def places(name, side, radius):
    """What does not change while the blades turn: [(number of the pixel, [(where it is between two blades, width of a blade), ...]), ...]"""
    _, _, n, _, lead, trail = models.model(name)
    hub = models.core(name, radius)
    edge = []
    for i in range(65):
        u = i / 64
        a, b = models.smooth(lead, u), models.smooth(trail, u)
        least = min(2.6, math.pi * radius / n) / (hub + (radius - hub) * u)  # a thin blade is still about three pixels wide
        edge.append((a * n / 360, max(math.radians(b - a), least) * n / math.tau))
    parts = 3 if side < 60 else 2  # every pixel is looked at in several places
    out = []
    for y in range(side):
        for x in range(side):
            spots = []
            for i in range(parts * parts):
                dx, dy = x + (i % parts + 0.5) / parts - side / 2, y + (i // parts + 0.5) / parts - side / 2
                u = (math.hypot(dx, dy) - hub) / (radius - hub)
                if 0 < u <= 1:
                    a, w = edge[int(u * 64)]
                    spots.append((math.atan2(dx, -dy) / math.tau * n - a, w))
            if 2 * len(spots) >= parts * parts:
                out.append((y * side + x, spots))
    return parts * parts / 2, out


@functools.lru_cache(512)
def blades(name, side, radius, step, steps):
    """The blades in one of their positions, every pixel as the number of a tone: 0 is nothing, 1 the darkest one."""
    out = bytearray(side * side)
    shift = step / steps
    half, all_ = places(name, side, radius)
    for i, spots in all_:
        on = light = 0
        for a, w in spots:
            v = (a + shift) % 1  # behind the front edge, as a part of the way to the next blade
            if v < w:
                on += 1
                light += 1 - (v / w) ** 0.8
        if on >= half:
            out[i] = 1 + min(TONES - 1, int(light / on * TONES))
    return QImage(bytes(out), side, side, side, QImage.Format.Format_Indexed8).copy()


@functools.lru_cache(64)
def tones(col):
    """The colours of the blades."""
    ramp = lambda v: lerp(lerp(BG, col, 0.34), col, v / 0.67) if v <= 0.67 else lerp(col, WHITE, (v - 0.67) * 1.2)
    return [0] + [color(ramp(i / (TONES - 1))) for i in range(TONES)]


@functools.lru_cache(64)
def still(name, side, radius, thick, col, part, mark, ramp):
    """What does not turn: the dial, lit up to `part`, with a white mark; the hub; the ring that joins the tips of some models."""
    hub = models.core(name, radius)
    near = 0.7 / (math.tau * (1 - OPEN) * (side / 2 - thick)) if thick else 0
    ring = color(lerp(BG, col, 0.6)) if name in models.RINGS else 0
    out = array.array("I", bytes(4 * side * side))
    for y in range(side):
        for x in range(side):
            dx, dy = x + 0.5 - side / 2, y + 0.5 - side / 2
            r = math.hypot(dx, dy)
            if r <= hub:
                out[y * side + x] = color(PANEL2)
            elif thick and side / 2 - thick - 0.1 < r < side / 2:
                p = ((math.atan2(dx, -dy) / math.tau - 0.5) % 1 - OPEN / 2) / (1 - OPEN)
                if 0 <= p <= 1:
                    white = mark is not None and abs(p - mark) <= near
                    out[y * side + x] = color(WHITE if white else ramp(p * 0.5) if p <= part else TRACK)
            elif ring and radius - 1 < r <= radius:
                out[y * side + x] = ring
    return QImage(out.tobytes(), side, side, 4 * side, FAST).copy()


def fan(q, w, h, name, turn, col, rows, k=1, part=None, mark=None, ramp=None, size=1):
    """turn: how far it has turned, in turns; col: the colour of the blades; rows: how high the picture is in cells; k: pixels to a
    column, see models.fine(); part: the place on the dial (0..1), None: no dial; mark: a second place, in white; ramp: the colours of
    the dial; size: how much of the room inside of the dial the blades take."""
    side, thick, radius = models.sizes(rows, k, part is not None, size)
    steps = models.steps(name, radius)
    img = blades(name, side, radius, int(turn * models.model(name)[2] * steps) % steps, steps)
    img.setColorTable(tones(col))
    img = img.convertToFormat(FAST)
    part, mark = (None if v is None else round(min(1, max(0, v)) * 200) / 200 for v in (part or 0, mark))
    p = QPainter(img)
    p.drawImage(0, 0, still(name, side, radius, thick, col, part, mark, ramp))
    p.end()
    q.drawImage(QRectF(0, 0, w, h), img)
