"""Drawing in the terminal: colours, a canvas of cells, half-cell pixels, charts, the fan itself.
Nothing here knows where the numbers come from.

A cell is about twice as tall as wide, so '▀' with two colours gives two nearly square pixels: the big digits are made of them.
The fan is made of quarters of a cell ('▘▝▖▗▌▞' ...) in two colours each, chosen from a finer picture: that keeps its edges smooth.
"""

import math


# ── colours: the palette of Arch Update ──
def rgb(h):
    return tuple(int(h[i : i + 2], 16) for i in (1, 3, 5))


def pal(*c):
    return [rgb(x) for x in c]


BG, PANEL, PANEL2, TRACK, FAINT, MUTED, DIM, TEXT, WHITE = pal(
    "#0b0e17", "#121829", "#1a2238", "#1a2034", "#2a3147", "#56617f", "#7c87a6", "#c9d1e3", "#ffffff"
)
GOOD, WARN, BAD, PINK, CYAN, BLUE, VIOLET = pal(
    "#3ddc84", "#ffc457", "#ff5c7a", "#ff5ca8", "#00d2ff", "#4f7bff", "#8b5cff"
)
CORE = pal("#00f5c4", "#4f7bff", "#ff5ca8", "#ffc457")  # the cores of the processor, everywhere the same


def lerp(a, b, t):
    if t <= 0:
        return a
    if t >= 1:
        return b
    return (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t), int(a[2] + (b[2] - a[2]) * t))


def ease(t):
    return 1 - (1 - min(1, max(0, t))) ** 3


class Ramp:
    """A closed ring of colours, looked up instead of computed: ramp(0.37)."""

    N = 192

    def __init__(self, *c):
        p = pal(*c)
        n = len(p)
        self.c = [
            lerp(p[int(i * n / self.N)], p[(int(i * n / self.N) + 1) % n], i * n / self.N % 1)
            for i in range(self.N)
        ]
        self.main = p[0]
        self.bright = p[1 % n]

    def __call__(self, x):
        return self.c[int(x * self.N) % self.N]


ARCH = Ramp("#1793d1", "#4f7bff", "#8b5cff", "#d65cff", "#ff5ca8", "#8b5cff", "#4f7bff")
CHARGE = Ramp("#3ddc84", "#00f5c4", "#7cffb2", "#00f5c4")
REST = Ramp("#3d8bff", "#00d2ff", "#4f7bff", "#00d2ff")
DRAIN = Ramp("#ff9f43", "#ffd166", "#ff7a59", "#ff5ca8")
LEVEL = Ramp("#8b5cff", "#00d2ff", "#d65cff", "#4f7bff")
IDLE = Ramp("#4f7bff", "#8b5cff", "#4f7bff", "#00d2ff")
ALONE = Ramp("#ffc457", "#ff9f43", "#ffd166", "#ff9f43")
HOT = Ramp("#ff5c7a", "#ff8f5c", "#ff3d6e", "#ff8f5c")


class Canvas:
    """A frame of cells; `changes` gives only what differs from the previous frame: (row, column, text) for each row."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.old = [None] * h
        self.clear()

    def clear(self):
        w = self.w
        self.ch = [[" "] * w for _ in range(self.h)]
        self.fg = [[TEXT] * w for _ in range(self.h)]
        self.bg = [[BG] * w for _ in range(self.h)]
        self.bd = [[False] * w for _ in range(self.h)]
        self.hits = []

    def snap(self):
        return [
            (a[:], b[:], c[:], d[:]) for a, b, c, d in zip(self.ch, self.fg, self.bg, self.bd)
        ], self.hits[:]

    def restore(self, k):
        self.ch, self.fg, self.bg, self.bd = ([r[i][:] for r in k[0]] for i in range(4))
        self.hits = k[1][:]

    def put(self, x, y, text, fg=TEXT, bg=None, bold=False):
        if not 0 <= y < self.h:
            return
        ch, f, b, d = self.ch[y], self.fg[y], self.bg[y], self.bd[y]
        for i, c in enumerate(text, x):
            if 0 <= i < self.w:
                ch[i] = c
                f[i] = fg
                d[i] = bold
                if bg:
                    b[i] = bg

    def center(self, y, text, fg=TEXT, x=0, w=None, **k):
        self.put(x + ((w or self.w) - len(text)) // 2, y, text, fg, **k)

    def right(self, x, y, text, fg=TEXT, **k):
        self.put(x - len(text), y, text, fg, **k)

    def sweep(self, x, y, text, ramp, t=0, span=60, bold=True, k=1):
        for i, c in enumerate(text):
            self.put(x + i, y, c, lerp(BG, ramp(i / span - t), k), bold=bold)

    def fill(self, x, y, w, h, col):
        for j in range(max(0, y), min(self.h, y + h)):
            for i in range(max(0, x), min(self.w, x + w)):
                self.ch[j][i] = " "
                self.bg[j][i] = col

    def window(self, x, y, w, h, title, edge, col=WHITE):
        """A popup: a thin rounded frame with its name in the upper edge."""
        self.fill(x, y, w, h, PANEL)
        self.put(x, y, "╭" + "─" * (w - 2) + "╮", edge, PANEL)
        for j in range(1, h - 1):
            self.put(x, y + j, "│", edge, PANEL)
            self.put(x + w - 1, y + j, "│", edge, PANEL)
        self.put(x, y + h - 1, "╰" + "─" * (w - 2) + "╯", edge, PANEL)
        self.put(x + 2, y, f" {title} ", col, PANEL, True)

    def badge(self, x, y, text, col, bg=None, k=0.24):
        """A pill; returns the column after it."""
        tint = bg or lerp(BG, col, k)
        self.put(x, y, "▐", tint)
        self.put(x + 1, y, text, col, tint, True)
        self.put(x + 1 + len(text), y, "▌", tint)
        return x + len(text) + 2

    def heading(self, x, y, w, text, note="", t=0):
        """The title of a section: capitals, then a thin rule up to its right edge; a quiet note may end the rule."""
        text = text.upper()
        self.sweep(x, y, text, ARCH, t, 60)
        end = x + w - (len(note) + 1 if note else 0)
        self.put(x + len(text) + 1, y, "─" * (end - x - len(text) - 1), FAINT)
        if note:
            self.put(end + 1, y, note, MUTED)

    def bar(self, x, y, w, part, color, track=TRACK):
        """A bar that ends exact to an eighth of a cell; `color` is asked for the colour of a column."""
        full = min(1, max(0, part)) * w
        for i in range(w):
            k = full - i
            self.put(x + i, y, "█" if k >= 1 else " ▏▎▍▌▋▊▉"[int(k * 8)] if k > 0 else " ", color(i), track)

    def line(self, x, y, w, part, col):
        """The same as a thin line, for lists: full bars one below the other would run together."""
        full = min(1, max(0, part)) * w
        for i in range(w):
            self.put(x + i, y, "━", lerp(TRACK, col, full - i))

    def band(self, x, y, w, color, edge):
        """The chosen line of a list: a bright edge, then colour that dissolves towards the right."""
        for i in range(w):
            k = min(1, (w - i) / 10) ** 1.5
            self.put(x + i, y, " ", bg=lerp(BG, color(i), 0.15 + 0.85 * k))
        self.put(x, y, "▌", edge)

    def hit(self, x, y, w, key, h=1):
        self.hits.append((x, y, w, h, key))

    def pixels(self, x, y, img):
        """img: rows of colours or None (transparent), two rows per cell."""
        for j in range(0, len(img) - 1, 2):
            yy = y + j // 2
            if not 0 <= yy < self.h:
                continue
            ch, f, b = self.ch[yy], self.fg[yy], self.bg[yy]
            for i, (p, q) in enumerate(zip(img[j], img[j + 1]), x):
                if p is None and q is None or not 0 <= i < self.w:
                    continue
                if p == q:
                    ch[i] = " "
                    b[i] = p
                elif p is None:
                    ch[i] = "▄"
                    f[i] = q
                elif q is None:
                    ch[i] = "▀"
                    f[i] = p
                else:
                    ch[i] = "▀"
                    f[i] = p
                    b[i] = q

    def dim(self, k, y0=0, y1=None):
        """Fades rows towards the background (screens appear this way)."""
        for j in range(y0, self.h if y1 is None else y1):
            self.fg[j] = [lerp(BG, c, k) for c in self.fg[j]]
            self.bg[j] = [c if c is BG else lerp(BG, c, k) for c in self.bg[j]]

    def changes(self):
        out = []
        for y, now in enumerate(zip(self.ch, self.fg, self.bg, self.bd)):
            if now == self.old[y]:
                continue
            old = self.old[y]
            self.old[y] = now
            lo = 0
            hi = self.w - 1
            if old:
                lo, hi = hi, 0
                for p, q in zip(now, old):
                    if p != q:
                        i = 0
                        j = self.w - 1
                        while p[i] == q[i]:
                            i += 1
                        while p[j] == q[j]:
                            j -= 1
                        lo = min(lo, i)
                        hi = max(hi, j)
            ch, fg, bg, bd = (v[lo : hi + 1] for v in now)
            o = []
            f = b = None
            d = False
            for c, cf, cb, cd in zip(ch, fg, bg, bd):
                if c == " ":
                    cf, cd = f, d
                if cd != d:
                    o.append("\x1b[1m" if cd else "\x1b[22m")
                    d = cd
                if cf != f:
                    o.append("\x1b[38;2;%d;%d;%dm" % cf)
                    f = cf
                if cb != b:
                    o.append("\x1b[48;2;%d;%d;%dm" % cb)
                    b = cb
                o.append(c)
            out.append((y, lo, "".join(o) + "\x1b[0m"))
        return out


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


# ── the fan ──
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


HALF_TURN = {QUARTER[m]: QUARTER[(m & 1) << 3 | (m & 2) << 1 | (m & 4) >> 1 | m >> 3] for m in range(16)}


class Fan:
    """The fan, `h` rows high and twice as many columns wide: blades, a hub, and a dial around them.
    A position of the blades is worked out when it is needed for the first time; after that a frame only copies it, so
    turning costs next to nothing.
    """

    BLADES = 7  # as many as in the icon; an odd number, see blades()
    STEPS = 30  # positions from one blade to the next
    GAP = 0.25  # the part of the circle at the bottom that the dial leaves open
    FINE = 3  # every quarter of a cell is looked at in 3 x 3 places
    SHADES = 20
    # how bright a blade is, from its front edge to the back
    TONE = [1 - 0.72 * ((i + 0.5) / 64) ** 0.75 for i in range(64)]

    def __init__(self, h):
        self.h, self.w = h, 2 * h
        R = float(h)  # lengths are in columns, a row is two of them
        self.rim = R - 1.95, R - 0.15
        self.tip = R - 2.9
        self.hub = max(3.6, R * 0.27)
        self.dial, self.core, self.spots = [], [], []
        self.turn = {}
        self.ink = self.mid = self.lit = None, []  # what the colours were worked out for, and the result
        n = self.FINE
        for y in range(h):
            for x in range(self.w):
                ring, mid, blade = [0] * 4, [0] * 4, [[], [], [], []]
                for k in range(4):
                    for i in range(n * n):
                        dx = x + 0.5 * (k & 1) + (i % n + 0.5) / n / 2 - R
                        dy = 2 * (y + 0.5 * (k >> 1)) + (i // n + 0.5) / n - R
                        r, a = math.hypot(dx, dy), math.atan2(dx, -dy) / math.tau  # turns, clockwise from the top
                        if self.rim[0] <= r <= self.rim[1]:
                            ring[k] += 0 <= self.along(a) <= 1
                        elif r <= self.hub:
                            mid[k] += 1
                        elif self.hub + 0.55 < r < self.tip:
                            u = (r - self.hub) / (self.tip - self.hub)
                            blade[k].append((a * self.BLADES + 1.05 * u, len(self.TONE) / (0.86 - 0.36 * u)))
                if any(ring):
                    p = self.along(math.atan2(x + 0.5 - R, R - 2 * (y + 0.5)) / math.tau)
                    self.dial.append((x, y, *quarters([v / n / n for v in ring]), min(1, max(0, p))))
                if any(mid):
                    self.core.append((x, y, *quarters([v / n / n for v in mid])))
                if any(blade):
                    self.spots.append((x, y, blade))

    def along(self, a):
        """Where on the dial an angle is: 0 where it begins, 1 where it ends."""
        return ((a - 0.5) % 1 - self.GAP / 2) / (1 - self.GAP)

    def blades(self, step):
        """[(x, y, sign, shade of its ink, shade behind it), ...]"""
        half = self.turn.get((step + self.STEPS // 2) % self.STEPS)
        if half:  # with an odd number of blades half a step further is the same picture upside down
            return [(self.w - 1 - x, self.h - 1 - y, HALF_TURN[ch], a, b) for x, y, ch, a, b in half]
        out = []
        shift = step / self.STEPS
        tone, n = self.TONE, len(self.TONE)
        for x, y, blade in self.spots:
            q = []
            for places in blade:
                light = 0.0
                for a, narrow in places:
                    i = int((shift - a) % 1 * narrow)  # 0 at the front edge, growing backwards
                    if i < n:
                        light += tone[i]
                q.append(light / self.FINE**2)
            if max(q) > 0.03:
                ch, a, b = quarters(q)
                out.append((x, y, ch, round(a * self.SHADES), round(b * self.SHADES)))
        return out

    def draw(self, c, x, y, turn, col, hub, k=1):
        """turn: how far the fan has turned, in turns; col: the colour of the blades; k: how much of it is there yet."""
        if self.ink[0] != (col, k):
            top, n = lerp(col, WHITE, 0.35), self.SHADES
            self.ink = (col, k), [
                lerp(BG, lerp(BG, col, i / n / 0.8) if i < n * 0.8 else lerp(col, top, (i / n - 0.8) / 0.2), k) for i in range(n + 1)
            ]
        ink = self.ink[1]
        step = int(turn * self.BLADES * self.STEPS) % self.STEPS
        if step not in self.turn:
            self.turn[step] = self.blades(step)
        for i, j, ch, a, b in self.turn[step]:
            c.put(x + i, y + j, ch, ink[a], ink[b])
        if self.mid[0] != hub:
            self.mid = hub, [(i, j, ch, lerp(BG, hub, a), lerp(BG, hub, b)) for i, j, ch, a, b in self.core]
        for i, j, ch, a, b in self.mid[1]:
            c.put(x + i, y + j, ch, a, b)

    def scale(self, c, x, y, part, ramp, mark=None, k=1):
        """The dial, lit up to `part` (0..1) in the colours of `ramp`; mark: a second value, in white."""
        part = round(part * 400) / 400
        if self.lit[0] != (part, ramp, mark, k):
            near = -1 if mark is None else min(abs(q[5] - mark) for q in self.dial) + 0.006
            out = []
            for i, j, ch, a, b, p in self.dial:
                col = WHITE if mark is not None and abs(p - mark) <= near else ramp(p * 0.5) if 0 < part >= p else TRACK
                out.append((i, j, ch, lerp(BG, col, a * k), lerp(BG, col, b * k)))
            self.lit = (part, ramp, mark, k), out
        for i, j, ch, a, b in self.lit[1]:
            c.put(x + i, y + j, ch, a, b)


def heat(t):
    """The colour of a temperature: the same everywhere."""
    for (a, p), (b, q) in zip(HEAT, HEAT[1:]):
        if t <= b:
            return lerp(p, q, (t - a) / (b - a))
    return HEAT[-1][1]


HEAT = tuple(zip((35, 50, 62, 73, 84), pal("#00d2ff", "#00f5c4", "#3ddc84", "#ffc457", "#ff5c7a")))


def sky(c, t, y0, y1, ramp=ARCH, waves=True, k=1.0, seed=7, n=70):
    """Quiet stars, and two thin waves along the bottom edge: only in places two columns away from anything drawn."""
    spots = []
    for i in range(n):
        q = math.sin(i * 127.1 + seed) * 43758.5453
        r = math.sin(i * 311.7 + seed) * 24634.6345
        sx = q - math.floor(q)
        sy = r - math.floor(r)
        x = int(((sx - t * (0.0012 + i % 5 * 0.0009)) % 1) * c.w) % c.w
        shine = (0.16 if i % 7 else 0.24) * (0.55 + 0.45 * math.sin(t * 1.3 + i))
        spots.append((x, y0 + int(sy * (y1 - y0)), "·" if i % 7 else "✦", lerp(BG, ARCH(sx), shine * k)))
    for j, (high, wide, pace) in enumerate(((1.3, 0.045, 0.28), (0.9, 0.07, -0.2)) if waves else ()):
        for x in range(c.w):
            v = math.sin(x * wide + t * pace + j * 2) * high + math.sin(x * wide * 0.37 - t * 0.15) * 0.6
            at = c.h - 4.5 - j - v  # in rows; the sign says in which third of the row
            col = ramp(int(x / c.w * 19) / 24 + t * 0.02 + j * 0.3)
            spots.append((x, int(at), "▔─▁"[int(at % 1 * 3)], lerp(BG, col, (0.17 + 0.07 * math.sin(x * 0.05 + t * 0.5)) * k)))
    free = lambda x, y: all(c.ch[y][i] == " " and c.bg[y][i] is BG for i in range(max(0, x - 2), min(c.w, x + 3)))
    for x, y, ch, col in [s for s in spots if y0 <= s[1] < y1 and free(s[0], s[1])]:
        c.put(x, y, ch, col)
