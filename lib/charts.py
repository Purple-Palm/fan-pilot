"""What only Fan Pilot draws out of cells: big digits, bars, charts. Everything else on its screens comes from draw.py, the fans from
rotor.py. Nothing here knows where the numbers come from.
"""

from draw import BG, TRACK, WHITE, Ramp, lerp, pal

CYAN, BLUE, VIOLET = pal("#00d2ff", "#4f7bff", "#8b5cff")
CORE = pal("#00f5c4", "#4f7bff", "#ff5ca8", "#ffc457")  # the cores of the processor, everywhere the same
WARMTH, SPEEDY = pal("#ff9f43", "#6d7bff")  # temperature and fan on the charts; the load is CYAN
# every mode has its gradient
IDLE = Ramp("#4f7bff", "#8b5cff", "#4f7bff", "#00d2ff")
REST = Ramp("#3d8bff", "#00d2ff", "#4f7bff", "#00d2ff")
CHARGE = Ramp("#3ddc84", "#00f5c4", "#7cffb2", "#00f5c4")
DRAIN = Ramp("#ff9f43", "#ffd166", "#ff7a59", "#ff5ca8")
LEVEL = Ramp("#8b5cff", "#00d2ff", "#d65cff", "#4f7bff")


def heat(t):
    """The colour of a temperature: the same everywhere."""
    for (a, p), (b, q) in zip(HEAT, HEAT[1:]):
        if t <= b:
            return lerp(p, q, (t - a) / (b - a))
    return HEAT[-1][1]


HEAT = tuple(zip((35, 50, 62, 73, 84), pal("#00d2ff", "#00f5c4", "#3ddc84", "#ffc457", "#ff5c7a")))


# ── bars ──
def level(c, x, y, w, part, color):
    """A bar like the one in draw.py, but `color` is asked for the colour of every column."""
    full = min(1, max(0, part)) * w
    for i in range(w):
        k = full - i
        c.put(x + i, y, "█" if k >= 1 else " ▏▎▍▌▋▊▉"[int(k * 8)] if k > 0 else " ", color(i), TRACK)


def line(c, x, y, w, part, col):
    """The same as a thin line, for lists: full bars one below the other would run together."""
    full = min(1, max(0, part)) * w
    for i in range(w):
        c.put(x + i, y, "━", lerp(TRACK, col, full - i))


def solid(c, x, y, w, h):
    """Keeps the stars and the waves out of a place that is empty on purpose, such as a chart: sky() goes by identity."""
    own = (*BG,)
    for j in range(max(0, y), min(c.h, y + h)):
        c.bg[j][x : x + w] = [own if v is BG else v for v in c.bg[j][x : x + w]]


# ── big digits, 6x8 pixels ──
FONT = {
    "0": ".####.##..####..####..####..####..####..##.####.",
    "1": "..##...###....##....##....##....##....##..######",
    "2": ".####.##..##....##...##...##...##...##....######",
    "3": ".####.##..##....##..###.....##....####..##.####.",
    "4": "...##...###..####.##.##.##.##.######...##....##.",
    "5": "########....##....#####.....##....####..##.####.",
    "6": ".####.##..####....#####.##..####..####..##.####.",
    "7": "######....##...##....##...##....##....##....##..",
    "8": ".####.##..####..##.####.##..####..####..##.####.",
    "9": ".####.##..####..##.#####....##....####..##.####.",
}


def big(c, x, y, text, ramp, t=0):
    """Draws digits and ':' four rows high; returns the column after them."""
    for ch in text:
        if ch == ":":
            m, w = ["..", "..", "##", "##", "..", "##", "##", ".."], 2
        else:
            g = FONT[ch]
            m, w = [g[i : i + 6] for i in range(0, 48, 6)], 6
        c.pixels(
            x,
            y,
            [
                [
                    lerp(ramp((x + i) / 70 - t), WHITE, 0.34 - 0.06 * j) if p == "#" else None
                    for i, p in enumerate(r)
                ]
                for j, r in enumerate(m)
            ],
        )
        x += w + 1
    return x


# ── charts ──
DOT = ((1, 8), (2, 16), (4, 32), (64, 128))


def plot(c, x, y, w, h, series, lo, hi, x0, x1):
    """Lines out of braille dots, 2x4 per cell; series of (points, colour); a point with None breaks the line."""
    if hi <= lo or x1 <= x0 or w < 2:
        return
    kx = (w * 2 - 1) / (x1 - x0)
    ky = (h * 4 - 1) / (hi - lo)
    dots = {}
    for pts, col in series:
        last = None
        for px, py in pts:
            if py is None:
                last = None
                continue
            a = (px - x0) * kx
            b = min(h * 4 - 1, max(0, (hi - py) * ky))
            if a < -2 or a > w * 2 + 1:
                last = None
                continue
            n = int(max(abs(a - last[0]), abs(b - last[1]))) + 1 if last else 1
            u0, v0 = last or (a, b)
            for i in range(1 if last else 0, n + 1):
                u = int(u0 + (a - u0) * i / n + 0.5)
                v = int(v0 + (b - v0) * i / n + 0.5)
                q = (u >> 1, v >> 2)
                dots[q] = (dots.get(q, (0,))[0] | DOT[v & 3][u & 1], col)
            last = (a, b)
    for (i, j), (m, col) in dots.items():
        if 0 <= i < w:
            c.put(x + i, y + j, chr(0x2800 + m), col)


def bins(pts, x0, x1, n):
    """Averages many (x, y) into at most n points; a hole in the data stays a hole."""
    if len(pts) <= n:
        return pts
    k = n / (x1 - x0)
    out = []
    cur = None
    sx = sy = m = 0
    for px, py in pts:
        b = int((px - x0) * k)
        if py is None or b != cur:
            if m:
                out.append((sx / m, sy / m))
            sx = sy = m = 0
            cur = b
            if py is None:
                out.append((px, None))
                continue
        sx += px
        sy += py
        m += 1
    if m:
        out.append((sx / m, sy / m))
    return out


def spark(c, x, y, w, vals, col):
    """A tiny line without axes, one row high."""
    if len(vals) > 1:
        lo, hi = min(vals), max(vals)
        pad = max((hi - lo) * 0.1, abs(hi) * 0.002, 1e-6)
        pts = bins(list(enumerate(vals)), 0, len(vals), w * 2)
        plot(c, x, y, w, 1, [(pts, col)], lo - pad, hi + pad, 0, len(vals) - 1)


def under(c, x, y, w, h, pts, col, lo, hi, x0, x1, k=0.30):
    """A soft glow below a line: the closer to the line, the brighter. Free cells show two shades, one above the other."""
    if len(pts) < 2:
        return
    j = 0
    for i in range(w):
        q = x0 + (x1 - x0) * (i + 0.5) / w
        while j < len(pts) - 2 and pts[j + 1][0] < q:
            j += 1
        (ax, ay), (bx, by) = pts[j], pts[j + 1]
        if ay is None or by is None or q < ax or q > bx:
            continue
        v = ay + (by - ay) * (q - ax) / ((bx - ax) or 1)
        r = max(0, (hi - v) / (hi - lo) * h) * 2  # in halves of a row
        n = h * 2
        tint = [k * min(1, q + 1 - r) * max(0, 1 - max(0, q - r) / (n - r + 1)) ** 1.6 if q + 1 > r else 0 for q in range(n)]
        X = x + i
        for q in range(int(r) // 2, h):
            Y = y + q
            p, u = tint[q * 2], tint[q * 2 + 1]
            if c.ch[Y][X] in " ▀":
                above = c.fg[Y][X] if c.ch[Y][X] == "▀" else c.bg[Y][X]
                c.ch[Y][X], c.fg[Y][X] = "▀", lerp(above, col, p)
                c.bg[Y][X] = lerp(c.bg[Y][X], col, u)
            else:
                c.bg[Y][X] = lerp(c.bg[Y][X], col, (p + u) / 2)


# ── smooth edges ──
QUARTER = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"  # by the quarters that are filled: 1 and 2 above, 4 and 8 below


def quarters(q):
    """Four brightnesses, two above and two below, as (sign, brightness of its ink, brightness behind it): a cell has only two
    colours, so the pair that comes closest is taken."""
    if max(q) - min(q) < 0.06:
        return " ", 0, sum(q) / 4
    best = None
    for m in range(1, 8):  # the other masks are the same ones with ink and background swapped
        ink = [v for k, v in enumerate(q) if m >> k & 1]
        rest = [v for k, v in enumerate(q) if not m >> k & 1]
        a, b = sum(ink) / len(ink), sum(rest) / len(rest)
        off = sum((v - a) ** 2 for v in ink) + sum((v - b) ** 2 for v in rest)
        if best is None or off < best[0] - 1e-9:
            best = off, m, a, b
    _, m, a, b = best
    return (QUARTER[m], a, b) if a > b else (QUARTER[15 - m], b, a)
