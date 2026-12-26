"""Paints a fan as it is: with the blades of its model, a hub and a dial for the speed around it. Needs Qt; models.py knows the shapes."""

import functools, math
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QConicalGradient, QLinearGradient, QPainterPath, QPen, QPixmap, QPainter, QRadialGradient
from draw import BG, FAINT, PANEL, PANEL2, TRACK, WHITE, lerp
import models

OPEN = 90  # degrees at the bottom that the dial leaves free
color = lambda c, k=1.0: QColor(*c, round(255 * k))


@functools.lru_cache(64)
def shape(name, radius):
    """One blade in pixels: its outline, and where the light falls on it."""
    points = [QPointF(x * radius, y * radius) for x, y in models.outline(name)]
    p = QPainterPath(points[0])
    for a in points[1:]:
        p.lineTo(a)
    p.closeSubpath()
    _, _, n, hub, lead, trail = models.model(name)
    r = radius * (1 + hub) / 2
    a, b = (math.radians(models.smooth(v, 0.5)) for v in (lead, trail))
    front = QPainterPath(points[0])
    for v in points[1:11]:
        front.lineTo(v)
    return n, p, front, QPointF(r * math.sin(a), -r * math.cos(a)), QPointF(r * math.sin(b), -r * math.cos(b))


def rotor(q, name, radius, col, k=1.0):
    """The blades around the middle, the first one upwards."""
    n, path, front, a, b = shape(name, radius)
    many = n >= models.RADIAL[0]
    g = QLinearGradient(a, b)
    g.setColorAt(0, color(lerp(col, WHITE, 0.3)))
    g.setColorAt(0.35, color(col))
    g.setColorAt(1, color(lerp(BG, col, 0.62 if many else 0.3)))
    q.setPen(Qt.PenStyle.NoPen)
    q.setBrush(QBrush(g))
    pen = QPen(color(lerp(col, WHITE, 0.55), 0.8), max(1.0, radius / 110))
    for i in range(n):
        q.save()
        q.rotate(360 / n * i)
        q.drawPath(path)
        if not many:
            q.strokePath(front, pen)
        q.restore()


@functools.lru_cache(400)
def still(name, radius, col, step, steps):
    """Many thin blades take a while to paint, so every position is painted once."""
    side = 2 * math.ceil(radius + 2)
    px = QPixmap(side, side)
    px.fill(Qt.GlobalColor.transparent)
    q = QPainter(px)
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.translate(side / 2, side / 2)
    q.rotate(-step / steps * 360 / models.model(name)[2])
    rotor(q, name, radius, col)
    q.end()
    return px


@functools.lru_cache(24)
def around(w, h, name, col, part, mark, ramp, size):
    """What does not turn, painted once: the dial and the dark well below the blades, the hub above them; and the radius of the rotor."""
    s = min(w, h)
    thick = max(3.0, s / 34)
    R = s / 2 - 1
    layers = []
    for _ in range(2):
        px = QPixmap(w, h)
        px.fill(Qt.GlobalColor.transparent)
        layers.append(px)
    q = QPainter(layers[0])
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.translate(w / 2, h / 2)
    if part is not None:
        dial(q, R - thick / 2, thick, part, mark, ramp)
        R = (R - thick * 2.1) * size
    q.setPen(QPen(color(FAINT), max(1.0, s / 260)))
    g = QRadialGradient(QPointF(0, 0), R)
    g.setColorAt(0, color(PANEL))
    g.setColorAt(0.8, color(lerp(BG, PANEL, 0.6)))
    g.setColorAt(1, color(BG))
    q.setBrush(QBrush(g))
    q.drawEllipse(QPointF(0, 0), R - 0.5, R - 0.5)
    q.end()
    r = round((R - max(1.5, s / 90)) * 2) / 2
    q = QPainter(layers[1])
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.translate(w / 2, h / 2)
    if name in models.RINGS:
        q.setBrush(Qt.BrushStyle.NoBrush)
        q.setPen(QPen(color(lerp(BG, col, 0.75)), max(1.5, s / 70)))
        q.drawEllipse(QPointF(0, 0), r, r)
    c = r * models.model(name)[3]
    g = QRadialGradient(QPointF(-c * 0.3, -c * 0.4), c * 1.5)
    g.setColorAt(0, color(lerp(PANEL2, WHITE, 0.10)))
    g.setColorAt(1, color(lerp(BG, PANEL2, 0.75)))
    q.setBrush(QBrush(g))
    q.setPen(QPen(color(lerp(BG, col, 0.7)), max(1.0, s / 200)))
    q.drawEllipse(QPointF(0, 0), c, c)
    q.end()
    return *layers, r


def fan(q, w, h, name, turn, col, part=None, mark=None, ramp=None, size=1):
    """turn: how far it has turned, in turns; col: the colour of the blades; part: the place on the dial (0..1), None: no dial; mark:
    a second place, in white; ramp: the colours of the dial; size: how much of the room inside of the dial the fan takes."""
    if part is not None:
        part = round(min(1, max(0, part)) * 400) / 400
    below, above, r = around(w, h, name, col, part, mark, ramp, size)
    q.drawPixmap(0, 0, below)
    q.translate(w / 2, h / 2)
    n = models.model(name)[2]
    if n >= models.RADIAL[0]:
        steps = max(4, min(14, round(math.tau * r / n / 2.5)))
        px = still(name, r, col, int(turn * n * steps) % steps, steps)
        q.drawPixmap(QPointF(-px.width() / 2, -px.height() / 2), px)
    else:
        q.save()
        q.rotate(-turn * 360 % 360)
        rotor(q, name, r, col)
        q.restore()
    q.drawPixmap(QPointF(-w / 2, -h / 2), above)


def dial(q, r, thick, part, mark, ramp):
    """An arc from the lower left to the lower right, lit up to `part`."""
    box = QRectF(-r, -r, 2 * r, 2 * r)
    first, span = 270 - OPEN / 2, OPEN - 360  # Qt counts from the right to the left, in sixteenths of a degree
    round_ = Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
    q.setBrush(Qt.BrushStyle.NoBrush)
    q.setPen(QPen(color(TRACK), thick, *round_))
    q.drawArc(box, round(first * 16), round(span * 16))
    if part > 0.004:
        g = QConicalGradient(QPointF(0, 0), 270)
        for i in range(13):  # it begins at the bottom and goes to the left round
            t = min(1, max(0, (i / 12 * 360 - OPEN / 2) / (360 - OPEN)))
            g.setColorAt(1 - i / 12, color(ramp(t * 0.5)))
        q.setPen(QPen(QBrush(g), thick, *round_))
        q.drawArc(box, round(first * 16), round(span * part * 16))
    if mark is not None:
        a = math.radians(first + span * min(1, max(0, mark)))
        q.setPen(QPen(color(WHITE), max(2.0, thick / 2.6), *round_))
        q.drawLine(*(QPointF(math.cos(a) * v, -math.sin(a) * v) for v in (r - thick * 0.75, r + thick * 0.45)))
