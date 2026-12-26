"""All fans of the computer: what they are called, which models they are, their pictures, and the list to choose a model from."""

from charts import heat, solid
from draw import *
from fan import TOP, num
import models

GRAPHICS = ("amdgpu", "radeon", "nouveau", "xe", "i915")  # chips on a graphics card
LABELS = (  # what the driver of a chip calls a fan; the first that fits
    ("gpu", "Видеокарта"), ("video", "Видеокарта"), ("pump", "Помпа"), ("aio", "Помпа"), ("water", "Помпа"), ("cpu", "Процессор"),
    ("proc", "Процессор"), ("psu", "Блок питания"), ("power", "Блок питания"), ("cha", "Корпус"), ("sys", "Корпус"), ("case", "Корпус"),
)  # fmt: skip
SLOWER = 400  # on the screen a fan turns this many times slower than the real one, otherwise nobody could see it turn
USUAL = 1800, 5000  # the highest speed of a fan, and of a blower, as long as nothing better is known
LEAST = 5  # rows a picture needs
WORDS = 3  # rows below it


def cut(text, w):
    return text if len(text) <= w else text[: max(0, w - 1)] + "…"


def names(fans):
    """What the fans are called on the screen; those that would be called the same get numbers."""
    out = []
    for f in fans:
        label = f["label"].lower()
        known = "Кулер" if f["id"] == "own" else "Видеокарта" if f["chip"] in GRAPHICS else "Блок питания" if "psu" in f["chip"] else ""
        out.append(known or next((name for part, name in LABELS if part in label), "") or cut(f["label"], 18) or "Вентилятор")
    return [n if out.count(n) == 1 else f"{n} {out[: i + 1].count(n)}" for i, n in enumerate(out)]


def layout(n, w, h):
    """How high n pictures can be, and how many of them stand side by side, so that they are as big as possible."""
    size = lambda cols: min((h + 1) // -(-n // cols) - WORDS - 1, (w // cols - 2) // 2, 27)
    cols = max(range(1, n + 1), key=lambda cols: (size(cols), -(-n // cols) * cols == n, cols))
    return size(cols), cols


class Fans:
    def __init__(self, app):
        self.app = app
        self.chosen = 0
        self.cols = 1  # how many stand side by side
        self.turning = {}  # id: how far it has turned, its speed on the screen, when that was
        self.most = {}  # id: the highest speed seen
        self.choice = None  # the list of models, while it is open

    # ── which fans there are ──
    @property
    def all(self):
        L = self.app.d.live or {}
        fans = L.get("fans")
        if not fans and L.get("steers", True):  # a service of an earlier version
            fans = [dict(id="own", chip="", label="", rpm=L.get("rpm", 0), top=TOP, empty=False)]
        return [f for f in fans or () if not f["empty"]]

    @property
    def machine(self):
        return (self.app.d.live or {}).get("machine") or {}

    def model(self, f):
        """The model of a fan, and whether it is really known."""
        mine = self.app.prefs["fans"].get(f["id"])
        return (mine, True) if mine else self.guess(f)

    def guess(self, f):
        """Without the owner's word: a known laptop, otherwise what such a computer usually has."""
        known = models.own(self.machine)
        at = next((i for i, v in enumerate(self.all) if v["id"] == f["id"]), 0)
        if at < len(known):
            return known[at], True
        return 37 if self.machine.get("portable") else 11 if f["chip"] in GRAPHICS else 7, False

    def about(self, f):
        """The model in words."""
        m, known = self.model(f)
        return models.model(m)[0] if known else "Модель не выбрана"

    def top(self, f):
        """The highest speed of a fan. Most of them do not tell it: then it is the highest one seen so far."""
        usual = f["top"] or USUAL[models.blower(self.model(f)[0])]
        self.most[f["id"]] = max(self.most.get(f["id"], 0), f["rpm"] or 0)
        return max(usual, self.most[f["id"]])

    # ── pictures ──
    def turn(self, f, now):
        """How far it has turned by now, and how fast it is on the screen: a new speed is reached smoothly."""
        s = self.turning.setdefault(f["id"], [0.0, f["rpm"] or 0, now])
        dt, s[2] = min(0.5, max(0, now - s[2])), now
        real = (f["rpm"] or 0) if self.app.d.on else 0
        s[1] = s[1] + (real - s[1]) * min(1, dt * 3) if self.app.lively else real
        if self.app.lively:
            s[0] = (s[0] + s[1] / 60 / SLOWER * dt) % 1
        return s[:2]

    def pace(self, name, radius, speed, most):
        """Pictures a second for a fan that turns: more than there are positions of its blades would show nothing new."""
        moves = speed / 60 / SLOWER * models.model(name)[2] * models.steps(name, radius)
        return min(most, max(5, round(moves))) if self.app.lively and speed > 30 else 0

    def paint(self, c, x, y, h, f, ramp=ARCH, mark=None, fps=25, size=1, k=None):
        """A fan with its dial, h rows high and twice as many columns wide. mark: a speed to show in white; size: how big it is
        compared with the others; k: how fine its pixels are, all fans on a screen have the same."""
        L = self.app.d.live or {}
        temp = (L.get("gpu") or {}).get("temp") if f["chip"] in GRAPHICS else L.get("temp")
        col = heat(temp) if temp is not None and self.app.d.on and f["rpm"] else MUTED
        name, top = self.model(f)[0], self.top(f)
        k = k or models.fine(name, h, True, size)

        def draw(q, wide, high, now):
            import rotor  # needs Qt, which the tests of the screens do without

            turn, speed = self.turn(f, now)
            rotor.fan(q, wide, high, name, turn, col, h, k, speed / top, mark and mark / top, ramp, size)

        solid(c, x, y, 2 * h, h)
        speed = max(f["rpm"] or 0, self.turning.get(f["id"], (0, 0))[1])
        fps = self.pace(name, models.sizes(h, k, True, size)[2], speed, fps)
        c.paint(x, y, 2 * h, h, draw, (name, col, f["rpm"], top, mark, ramp, size, k, self.app.d.on), fps)

    def grid(self, c, x, y, w, h):
        """All fans, as big as they can be, with their names, speeds and models."""
        fans = self.all
        n = len(fans)
        if not n:
            self.none(c, x, y, w, h)
            return
        self.chosen = min(self.chosen, n - 1)
        k, cols = layout(n, w, h)
        first, shown = 0, n
        if k < LEAST:  # not all of them fit: a page with the chosen one
            cols, rows = w // (2 * LEAST + 6), max(1, (h + 1) // (LEAST + WORDS + 1))
            k, shown = min((h + 1) // rows - WORDS - 1, (w // cols - 2) // 2), cols * rows
            first = self.chosen // shown * shown
        called, page = names(fans)[first : first + shown], fans[first : first + shown]
        self.cols = cols
        rows = -(-len(page) // cols)
        gap = min(3, max(1, (h - rows * (k + WORDS)) // (rows + 1)))
        top = y + max(0, (h - rows * (k + WORDS) - (rows - 1) * gap) // 2)
        kinds = [self.model(f)[0] for f in fans]
        sizes = [models.model(m)[1] for m in kinds]
        sizes = [(s or max(sizes)) / (max(sizes) or 1) or 1 for s in sizes]  # a smaller fan is smaller here too
        fine = max(models.fine(m, k, True, s) for m, s in zip(kinds, sizes))
        fps = 20 if n < 3 else 15 if n < 7 else 10
        for i, (f, name) in enumerate(zip(page, called)):
            side = min(cols, len(page) - i // cols * cols)  # the last row may be a shorter one
            wide = min(w // side, max(w // cols, 46))
            left = x + (w - wide * side) // 2 + i % cols * wide
            self.tile(c, left, top + i // cols * (k + WORDS + gap), wide, k, f, first + i, name, fps, sizes[first + i], fine)
        if shown < n:
            c.right(x + w, y + h, f"вентиляторы {first + 1}–{first + len(page)} из {n}", DIM)

    def tile(self, c, x, y, w, h, f, n, name, fps, size, fine):
        on = n == self.chosen and len(self.all) > 1
        hot = self.app.hover == f"fan{n}"
        self.paint(c, x + (w - 2 * h) // 2, y, h, f, fps=fps, size=size, k=fine)
        c.hit(x, y, w, f"fan{n}", h + WORDS)
        y += h
        name = cut(name, w - 4)
        if on:  # as the chosen mode of a fan that can be steered
            c.badge(x + (w - len(name)) // 2 - 1, y, name, BG, ARCH.bright)
        else:
            c.center(y, name, WHITE if hot else TEXT, x, w, bold=True)
        speed = "нет данных" if f["rpm"] is None else f"{num(f['rpm'])} об/мин" if f["rpm"] else "остановлен"
        c.center(y + 1, speed, (WHITE if on or hot else TEXT) if f["rpm"] else DIM, x, w)
        c.center(y + 2, cut(self.about(f), w - 2), TEXT if hot else DIM if self.model(f)[1] else MUTED, x, w)

    def none(self, c, x, y, w, h):
        text = wrap(
            "Контроллер этого ноутбука не передаёт скорость вентилятора ядру Linux. Температура и нагрузка доступны."
            if self.machine.get("portable")
            else "Ядро Linux не получает скорость от датчиков материнской платы: для неё может требоваться отдельный модуль ядра.",
            min(72, w),
        )
        y += (h - len(text) - 2) // 2
        c.center(y, "Датчики скорости вентиляторов не найдены", WHITE, x, w, bold=True)
        for i, l in enumerate(text):
            c.center(y + 2 + i, l, DIM, x, w)

    def facts(self, f):
        """(name, value, colour) of everything known about a fan."""
        m, known = self.model(f)
        _, size, n, *_ = models.model(m)
        out = [("Модель", self.about(f) if known else "не выбрана", TEXT if known else DIM)]
        if known:
            out.append(("Лопасти", f"{n}" + (f", размер {size} мм" if size else ""), TEXT))
        if f["chip"]:
            out.append(("Датчик", f["chip"] + (f", {f['label']}" if f["label"] else ""), DIM))
        return out

    # ── the list of models ──
    def open(self, n):
        fans = self.all
        if n < len(fans):
            self.chosen = n
            mine = self.app.prefs["fans"].get(fans[n]["id"])
            self.choice = dict(id=fans[n]["id"], at=0, first=0, text="", count=models.model(self.model(fans[n])[0])[2])
            keys = [k for k, *_ in self.lines()]
            self.choice["at"] = keys.index(mine) if mine in keys else 1 if mine else 0

    def lines(self):
        """(what is kept for it, the name, a note)"""
        words = self.choice["text"].lower().split()
        out = [("auto", "Определять автоматически", ""), ("count", "По числу лопастей", f"◂ {self.choice['count']} ▸")]
        found = [(k, m[0], str(m[2])) for k, m in models.MODELS.items() if all(v in m[0].lower() for v in words)]
        return found if words else out + found

    def popup(self, c, t):
        """Over the faded rest: the list on the left, the chosen model turning on the right."""
        o = self.choice
        at = next((i for i, f in enumerate(self.all) if f["id"] == o["id"]), None)
        if at is None:  # a graphics card may switch itself off
            self.choice = None
            return
        f, rows = self.all[at], self.lines()
        o["at"] = max(0, min(len(rows) - 1, o["at"]))
        w, h = min(c.w - 4, 92), min(c.h - 4, 28)
        for a in c.art:
            a[6] = 0  # what lies below stands still
        name = names(self.all)[at]
        x, y = popup(c, w, h, "Модель кулера" if name == "Кулер" else "Модель вентилятора" + (f": {name}" if len(self.all) > 1 else ""))
        c.hit(0, 3, c.w, "esc", c.h - 3)
        c.hit(x, y, w, "", h)
        side = min(34, w - 46)
        left, room = w - side - 5, h - 7
        c.put(x + 4, y + 2, "Поиск:", DIM)
        c.put(x + 11, y + 2, cut(o["text"], left - 20) or "введите название", WHITE if o["text"] else MUTED)
        c.right(x + 1 + left, y + 2, "лопасти", MUTED)
        o["first"] = max(0, min(o["first"], o["at"], len(rows) - room), o["at"] - room + 1)
        for i, (key, name, note) in enumerate(rows[o["first"] : o["first"] + room], o["first"]):
            r = y + 4 + i - o["first"]
            on, hot = i == o["at"], self.app.hover == f"line{i}"
            if on:  # as in the settings
                for q in range(left):
                    c.put(x + 2 + q, r, " ", bg=lerp(POPUP, ARCH(q / 130 + 0.02), 0.26))
                c.put(x + 2, r, "▌", PINK)
            c.put(x + 4, r, cut(name, left - 10), WHITE if on or hot else TEXT, bold=on)
            c.hit(x + 2, r, left, f"line{i}")
            end = x + 1 + left
            c.right(end, r, note, WHITE if on else DIM)
            if key == "count":
                c.hit(end - len(note) - 1, r, 3, "fewer")
                c.hit(end - 2, r, 3, "more")
        if len(rows) > room:
            here = round(o["at"] / (len(rows) - 1) * (room - 1))
            for i in range(room):
                c.put(x + left + 3, y + 4 + i, "┃" if i == here else "│", DIM if i == here else FAINT)
        if rows:
            key = rows[o["at"]][0]
            shown = self.guess(f)[0] if key == "auto" else o["count"] if key == "count" else key
        else:
            c.put(x + 4, y + 4, "Ничего не найдено", DIM)
            key, shown = None, self.model(f)[0]
        self.sample(c, x + w - side - 1, y + 2, side, h - 4, shown, key == "auto" and not self.guess(f)[1], f)
        keys = [("↑↓", "выбор", ""), ("Enter", "применить", "enter"), ("Esc", "отмена", "esc")]
        if key == "count":
            keys.insert(1, ("←→", "лопасти", ""))
        wide = sum(len(a) + len(b) + 4 for a, b, _ in keys) - 3
        q = x + (w - wide) // 2
        for a, b, act in keys:
            hot = act and self.app.hover == act + "#hint"
            c.put(q, y + h - 2, a, WHITE if hot else TEXT)
            c.put(q + len(a) + 1, y + h - 2, b, TEXT if hot else DIM)
            if act:
                c.hit(q - 1, y + h - 2, len(a) + len(b) + 3, act + "#hint")
            q += len(a) + len(b) + 4

    def sample(self, c, x, y, w, h, name, unknown, f):
        """The model under the cursor, as it would look."""
        title, size, n, *_ = models.model(name)
        text = wrap("Модель неизвестна, показан обычный вид" if unknown else title.split(",")[0], w - 2)[:2]
        k = min(w // 2 - 1, h - len(text) - 2)
        left = x + (w - 2 * k) // 2
        top = y + (h - k - len(text) - 2) // 2
        c.fill(left, top, 2 * k, k, BG)
        col = heat((self.app.d.live or {}).get("temp") or 40)
        spin = dict(id="sample", rpm=f["rpm"] or 1200)

        fine = models.fine(name, k, False)

        def draw(q, wide, high, now):
            import rotor

            q.fillRect(0, 0, wide, high, rotor.QColor(*POPUP))
            rotor.fan(q, wide, high, name, self.turn(spin, now)[0], col, k, fine)

        c.paint(left, top, 2 * k, k, draw, (name, col), self.pace(name, models.sizes(k, fine, False)[2], spin["rpm"], 25))
        for i, l in enumerate(text):
            c.center(top + k + 1 + i, l, DIM if unknown else WHITE, x, w, bold=not unknown)
        if not unknown:
            c.center(top + k + 1 + len(text), models.blades(n) + (f", {size} мм" if size else ""), DIM, x, w)

    def key(self, k):
        """While the list is open it gets every key."""
        o, rows = self.choice, self.lines()
        step = dict(up=-1, down=1, pgup=-10, pgdn=10, wheelup=-3, wheeldown=3).get(k)
        if step:
            o["at"] = max(0, min(len(rows) - 1, o["at"] + step))
        elif k in ("home", "end"):
            o["at"] = 0 if k == "home" else len(rows) - 1
        elif k in ("left", "right", "fewer", "more") and not o["text"]:
            all_ = [*range(models.AXIAL[0], models.AXIAL[1] + 1), *range(models.RADIAL[0], models.RADIAL[1] + 1)]
            i = min(range(len(all_)), key=lambda i: abs(all_[i] - o["count"])) + (1 if k in ("right", "more") else -1)
            o["count"], o["at"] = all_[max(0, min(len(all_) - 1, i))], 1
        elif k[:4] == "line":
            if int(k[4:]) == o["at"]:
                self.key("enter")
            else:
                o["at"] = int(k[4:])
        elif k == "enter" and rows:
            key = rows[o["at"]][0]
            mine = {a: b for a, b in self.app.prefs["fans"].items() if a != o["id"]}
            if key != "auto":
                mine[o["id"]] = o["count"] if key == "count" else key
            self.app.keep(fans=mine)
            self.choice = None
        elif k == "esc":
            self.choice = None
        elif k == "backspace":
            o["text"], o["at"] = o["text"][:-1], 0
        elif k == "space" and o["text"]:
            o["text"] += " "
        elif len(k) == 1 and k.isprintable() and len(o["text"]) < 24:
            o["text"], o["at"] = o["text"] + k, 0
