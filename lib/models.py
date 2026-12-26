"""The fans whose blades are known: how many there are, how big they are and how they are bent, measured on photos of the makers.

A computer tells how fast a fan turns, never which one it is. A laptop is recognized by its board, so its fan is known as well; for
the fans of a desktop their owner chooses the model once.

A model: name, size of the frame in millimetres (0: made for one laptop), blades, radius of the hub as a part of the radius of the
rotor, and both edges of one blade as degrees at five places from the hub to the tip, clockwise, looking at the side where the air
goes in. Seen from there these fans turn to the left. BLOWERS throw the air outwards and have many thin blades; RINGS join the tips.
"""

import math

MODELS = {
    "arctic-p8": ("Arctic P8", 80, 5, 0.42, (0, -31, -52, -69, -87), (45, 17, -1, -16, -34)),
    "arctic-p12": ("Arctic P12", 120, 5, 0.33, (0, -23, -41, -57, -76), (62, 33, 13, -5, -28)),
    "arctic-p12-max": ("Arctic P12 Max", 120, 5, 0.33, (0, -23, -41, -57, -76), (62, 33, 13, -5, -28)),
    "arctic-p12-pro": ("Arctic P12 Pro", 120, 7, 0.45, (0, -14, -28, -42, -57), (46, 32, 18, 4, -11)),
    "arctic-p14": ("Arctic P14", 140, 5, 0.33, (0, -23, -41, -57, -76), (62, 33, 13, -5, -28)),
    "arctic-p14-slim": ("Arctic P14 Slim", 140, 7, 0.33, (0, -25, -44, -63, -86), (40, 12, -9, -29, -53)),
    "arctic-f12": ("Arctic F12", 120, 9, 0.33, (0, -10, -19, -27, -35), (33, 16, 5, -5, -14)),
    "arctic-bionix-f120": ("Arctic BioniX F120", 120, 9, 0.30, (0, -12, -21, -29, -37), (35, 17, 4, -5, -14)),
    "arctic-bionix-f140": ("Arctic BioniX F140", 140, 9, 0.25, (0, -19, -34, -45, -57), (32, 10, -4, -16, -30)),
    "arctic-bionix-p120": ("Arctic BioniX P120", 120, 5, 0.33, (0, -23, -42, -59, -81), (59, 31, 11, -9, -35)),
    "bequiet-light-wings-120": ("be quiet! Light Wings 120", 120, 7, 0.36, (0, -12, -21, -28, -35), (26, 17, 9, 3, -4)),
    "bequiet-light-wings-140": ("be quiet! Light Wings 140", 140, 7, 0.35, (0, -12, -21, -28, -35), (26, 17, 9, 3, -4)),
    "bequiet-pure-wings-3-120": ("be quiet! Pure Wings 3 120", 120, 7, 0.35, (0, -9, -18, -26, -32), (27, 20, 12, 4, -4)),
    "bequiet-pure-wings-3-140": ("be quiet! Pure Wings 3 140", 140, 7, 0.34, (0, -9, -18, -26, -32), (27, 20, 12, 4, -4)),
    "bequiet-silent-wings-4-120": ("be quiet! Silent Wings 4 120", 120, 9, 0.42, (0, -16, -29, -41, -53), (22, 7, -6, -17, -28)),
    "bequiet-silent-wings-4-140": ("be quiet! Silent Wings 4 140", 140, 7, 0.38, (0, -18, -31, -43, -56), (26, 9, -5, -17, -28)),
    "bequiet-silent-wings-pro-4-120": ("be quiet! Silent Wings Pro 4 120", 120, 9, 0.42, (0, -16, -29, -41, -53), (22, 7, -6, -17, -28)),
    "bequiet-silent-wings-pro-4-140": ("be quiet! Silent Wings Pro 4 140", 140, 7, 0.38, (0, -18, -31, -43, -56), (26, 9, -5, -17, -28)),
    "gelid-silent-9": ("GELID Silent 9", 92, 7, 0.36, (0, -8, -15, -21, -25), (37, 29, 22, 16, 9)),
    "gelid-silent-12": ("GELID Silent 12", 120, 7, 0.35, (0, -1, -3, -6, -10), (38, 38, 34, 27, 20)),
    "hp-925012-001": ("HP 925012-001", 0, 31, 0.53, (0, 8, 14, 18, 22), (6, 13, 18, 22, 26)),
    "noctua-nf-a8": ("Noctua NF-A8", 80, 7, 0.38, (0, 3, 1, -3, -2), (46, 47, 43, 36, 27)),
    "noctua-nf-a9": ("Noctua NF-A9", 92, 7, 0.33, (0, 9, 10, 8, 7), (45, 49, 46, 38, 31)),
    "noctua-nf-a12x15": ("Noctua NF-A12x15", 120, 7, 0.40, (0, -11, -19, -27, -34), (27, 14, 4, -4, -11)),
    "noctua-nf-a12x25": ("Noctua NF-A12x25", 120, 9, 0.36, (0, -12, -24, -34, -42), (24, 15, 5, -7, -18)),
    "noctua-nf-a12x25-g2": ("Noctua NF-A12x25 G2", 120, 9, 0.33, (0, -8, -20, -34, -50), (32, 24, 12, -6, -34)),
    "noctua-nf-a14": ("Noctua NF-A14", 140, 7, 0.30, (0, 2, 0, -4, -7), (47, 42, 37, 31, 24)),
    "noctua-nf-a14x25-g2": ("Noctua NF-A14x25 G2", 140, 9, 0.30, (0, -8, -20, -34, -50), (32, 24, 12, -6, -34)),
    "noctua-nf-a15": ("Noctua NF-A15", 140, 7, 0.30, (0, 3, 0, -4, -7), (48, 41, 36, 30, 22)),
    "noctua-nf-f12": ("Noctua NF-F12", 120, 7, 0.33, (0, 4, 4, 3, 2), (46, 44, 42, 40, 38)),
    "noctua-nf-p12-redux": ("Noctua NF-P12 redux", 120, 9, 0.33, (0, -3, -7, -11, -15), (35, 32, 28, 24, 21)),
    "noctua-nf-s12a": ("Noctua NF-S12A", 120, 7, 0.33, (0, 2, 2, 1, 1), (29, 26, 23, 18, 11)),
}
BLOWERS = {"hp-925012-001"}
RINGS = {"arctic-p12-max", "arctic-p12-pro"}
# maker and board of a laptop, as DMI names them: the models of its fans in the order in which the kernel counts them
LAPTOPS = {("HP", "8332"): ("hp-925012-001",)}
AXIAL, RADIAL = (2, 13), (17, 99)  # how many blades a fan without a model may have


def plain(n):
    """A fan of which only the number of blades is known: an ordinary shape."""
    step = 360 / n
    if n >= RADIAL[0]:
        lead = 0, 8, 14, 18, 22
        return f"Радиальный, {blades(n)}", 0, n, 0.53, lead, tuple(v + step * k for v, k in zip(lead, (0.52, 0.45, 0.4, 0.36, 0.33)))
    bend = min(40, step * 0.62)
    lead = tuple(-bend * k for k in (0, 0.3, 0.56, 0.8, 1))
    return f"Осевой, {blades(n)}", 0, n, 0.36, lead, tuple(v + min(78, step * k) for v, k in zip(lead, (0.66, 0.68, 0.7, 0.71, 0.7)))


def model(name):
    """A model by its name in the list, or by a number of blades."""
    return plain(name) if type(name) is int else MODELS.get(name) or plain(7)


def known(name):
    """Is this something a fan can be: one of the list, or a possible number of blades?"""
    if type(name) is int:
        return AXIAL[0] <= name <= AXIAL[1] or RADIAL[0] <= name <= RADIAL[1]
    return name in MODELS


def blower(name):
    return name >= RADIAL[0] if type(name) is int else name in BLOWERS


def blades(n):
    """7 лопастей, 31 лопасть"""
    return f"{n} " + ("лопастей" if n % 100 in range(11, 15) or n % 10 not in (1, 2, 3, 4) else "лопасть" if n % 10 == 1 else "лопасти")


def smooth(v, u):
    """Between five measured places a curve without corners."""
    i = min(3, int(u * 4))
    t = u * 4 - i
    a, b = v[i], v[i + 1]
    left = (b - v[i - 1]) / 2 if i else b - a
    right = (v[i + 2] - a) / 2 if i < 3 else b - a
    return a + t * (left + t * (3 * (b - a) - 2 * left - right + t * (left + right - 2 * (b - a))))


def outline(name, fine=10):
    """One blade as points around the middle; the tip lies on the circle with the radius 1, the first blade points upwards."""
    _, _, _, hub, lead, trail = model(name)
    out = []
    for edge, way in ((lead, 1), (trail, -1)):
        for k in range(fine + 1)[::way]:
            u = k / fine
            r, a = hub + (1 - hub) * u, math.radians(smooth(edge, u))
            out.append((r * math.sin(a), -r * math.cos(a)))
        if way == 1:  # along the tip, not straight across
            n = max(6, round((trail[4] - lead[4]) / 4))
            for k in range(1, n):
                a = math.radians(lead[4] + (trail[4] - lead[4]) * k / n)
                out.append((math.sin(a), -math.cos(a)))
    return out


def own(machine):
    """The models of the fans of this laptop, if it is a known one."""
    return LAPTOPS.get((machine.get("vendor"), machine.get("board")), ())
