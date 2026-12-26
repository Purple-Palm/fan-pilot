#!/usr/bin/env python3
"""fan-pilot-ui: the window of Fan Pilot, drawn in the terminal in the colours of Arch Update (by Cactus).

It shows what the service writes into /run/fan-pilot and sends it wishes. The service steers the fan in the background and
does not notice whether this window is open, hidden in the tray or closed.
    ui.py                normal use (fan-pilot-app opens it in its own Konsole; any other terminal will do too)
    ui.py --self-test    draws every screen off-screen in many sizes; --text N [W H] prints screen N
"""

import bisect, glob, json, math, os, re, select, signal, subprocess, sys, termios, threading, time, tty

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import fan
from draw import *
from fan import CURVES, HEAT as SPAN_T, MODES, POINTS, SPEEDS, TOP, along, floor, lasted, nearest, num

PREFS = os.path.expanduser("~/.config/fan-pilot.json")
VISIBLE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "fan-pilot-visible")
OVERDRIVE = os.environ.get("FP_OVERDRIVE", "/run/overdrive/state.json")
DEFAULTS = dict(animation=1, autostart=1, notify=1)

TABS = ("Кулер", "Процессор", "Кривая", "Настройки", "Журнал")
LOOK = dict(auto=IDLE, quiet=REST, cool=CHARGE, max=DRAIN, manual=LEVEL, curve=ARCH)
WARMTH, SPEEDY, WORK = pal("#ff9f43", "#6d7bff", "#56617f")  # temperature, fan and load on the charts
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
TITLE = {
    "F": ("███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "██║     ", "╚═╝     "),
    "A": (" █████╗ ", "██╔══██╗", "███████║", "██╔══██║", "██║  ██║", "╚═╝  ╚═╝"),
    "N": ("███╗   ██╗", "████╗  ██║", "██╔██╗ ██║", "██║╚██╗██║", "██║ ╚████║", "╚═╝  ╚═══╝"),
}
SLOWER = 400  # the fan on the screen turns this many times slower than the real one, otherwise nobody could see it turn


# ── words ──
def dec(v, d=1):
    return f"{v:.{d}f}".replace(".", ",").replace("-", "−")


def wrap(text, w):
    out = [""]
    for word in text.split(" "):
        if out[-1] and len(out[-1]) + 1 + len(word) > w:
            out.append(word)
        else:
            out[-1] += " " * bool(out[-1]) + word
    return out


def cut(text, w):
    return text if len(text) <= w else text[: max(0, w - 1)] + "…"


def day(at):
    return f"{int(at[8:10])} {MONTHS[int(at[5:7]) - 1]}"


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


# ── data ──
def load_prefs():
    try:
        with open(PREFS) as f:
            d = json.load(f)
        return {k: d[k] if type(d.get(k)) is int else v for k, v in DEFAULTS.items()}
    except (OSError, ValueError, AttributeError):
        return dict(DEFAULTS)


def save_prefs(d):
    os.makedirs(os.path.dirname(PREFS), exist_ok=True)
    with open(PREFS + ".new", "w") as f:
        json.dump(d, f)
    os.replace(PREFS + ".new", PREFS)
    autostart(d["autostart"])


def autostart(on):
    """The icon in the tray right after login."""
    p = os.path.expanduser("~/.config/autostart/fan-pilot.desktop")
    text = "[Desktop Entry]\nType=Application\nName=Fan Pilot\nIcon=fanpilot\nExec=fan-pilot-app --tray\n"
    if on and read(p) != text:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
    elif not on and os.path.exists(p):
        os.remove(p)


class Tasks:
    """What the processor is busy with; programs of the same name count together."""

    def __init__(self):
        self.old = {}
        self.total = 0

    def look(self):
        now = {}
        for p in os.listdir("/proc"):
            if p.isdigit():
                try:
                    with open(f"/proc/{p}/stat") as f:
                        s = f.read()
                except OSError:
                    continue
                a, b = s.find("("), s.rfind(")")
                v = s[b + 2 :].split()
                now[p] = s[a + 1 : b], int(v[11]) + int(v[12])
        with open("/proc/stat") as f:
            total = sum(map(int, f.readline().split()[1:9]))
        out = {}
        passed = total - self.total
        if self.old and passed > 0:
            for p, (name, t) in now.items():
                if p in self.old and self.old[p][0] == name and t > self.old[p][1]:
                    share, n = out.get(name, (0, 0))
                    out[name] = share + (t - self.old[p][1]) * 100 / passed, n + 1
        first = not self.old
        self.old, self.total = now, total
        return None if first else sorted(((s, n, k) for k, (s, n) in out.items()), reverse=True)


class Data:
    """Everything the screens show, gathered in the background."""

    def __init__(self):
        self.live = None  # the last state of the service
        self.on = False
        self.known = False  # has it been looked for at least once?
        self.toast = None
        self.error = ""
        self.fast = []  # every second of the last quarter of an hour
        self.slow = []  # every fifth second of twelve hours
        self.cores = []  # load of every core, the last five minutes
        self.events = []
        self.stamp = None
        self.version = 0
        self.tasks = None
        self.want_tasks = False
        self.drive = None
        self.mine = {}  # what has just been asked for and is not in the state yet: name -> (value, time)
        self.todo = {}
        self.push = threading.Event()
        self.closing = False

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.sender, daemon=True).start()

    def guard(self, f):
        try:
            f()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"

    def loop(self):
        self.guard(self.past)
        t = Tasks()
        n = 0
        while not self.closing:
            self.guard(self.poll)
            if n % 4 == 0:
                self.guard(self.journal)
            if self.want_tasks and n % 4 == 0:
                self.guard(lambda: setattr(self, "tasks", t.look() or self.tasks))
            elif not self.want_tasks and t.old:
                t.old, self.tasks = {}, None
            n += 1
            time.sleep(0.5)

    def past(self):
        self.slow = [p[:5] + (p[5],) for p in fan.history()]
        self.fast = [p for p in self.slow if p[0] > time.time() - 900]

    def poll(self):
        d = fan.state()
        was, self.on, self.known = self.on, d is not None, True
        if d and d.get("temp") is not None and (not self.live or d["t"] != self.live["t"]):
            p = (d["t"], d["temp"], d["rpm"], d["target"], d["load"], d["mode"])
            if not self.fast or d["t"] - self.fast[-1][0] > 0.6:
                self.fast.append(p)
            if not self.slow or d["t"] - self.slow[-1][0] >= 4.9:
                self.slow.append(p)
            self.cores = self.cores[-299:] + [(d["t"], [v for v, _ in d["cores"]])]
            if len(self.fast) > 1300:
                self.fast = self.fast[-950:]
            if len(self.slow) > 9500:
                self.slow = self.slow[-8700:]
        self.live = d  # never old numbers as if they were true now
        if was != self.on:
            self.version += 1
        for k, (v, at) in list(self.mine.items()):
            if d and d["settings"].get(k) == v or time.time() - at > 4:
                self.mine.pop(k, None)
        try:
            with open(OVERDRIVE) as f:
                o = json.load(f)
            self.drive = o if abs(time.time() - o["t"]) < 5 else None
        except (OSError, ValueError, KeyError, TypeError):
            self.drive = None

    def journal(self):
        try:
            st = os.stat(os.path.join(fan.LOG, "log.jsonl"))
            now = (st.st_mtime_ns, st.st_size)
        except OSError:
            now = None
        if now != self.stamp:
            self.stamp = now
            self.events = fan.events()
            self.version += 1

    def say(self, text, col=TEXT, seconds=4):
        self.toast = (text, col, time.time(), seconds)

    # ── wishes ──
    def setting(self, k):
        if k in self.mine:
            return self.mine[k][0]
        return self.live["settings"].get(k) if self.live else None

    def set(self, **k):
        """Shown at once, sent in the background; while a slider moves only its last place is sent."""
        now = time.time()
        for n, v in k.items():
            self.mine[n] = (v, now)
            self.todo[n] = v
        self.error = ""
        self.push.set()

    def sender(self):
        while not self.closing:
            self.push.wait()
            self.push.clear()
            todo, self.todo = self.todo, {}
            if not todo:
                continue
            r = fan.send(cmd="set", who="окно", **todo)
            if not r.get("ok"):
                self.error = str(r.get("error", "не получилось"))
                for k in todo:
                    self.mine.pop(k, None)
            time.sleep(0.1)

    def begin(self):
        """Starts the service; the desktop asks for the password if one is needed."""
        self.say("Запускаю службу…", CYAN, 6)

        def go():
            r = subprocess.run(
                ["systemctl", "start", "fan-pilot"], capture_output=True, text=True, stdin=subprocess.DEVNULL
            )
            if r.returncode:
                self.error = (r.stderr or "служба не запустилась").strip().split("\n")[-1][-150:]

        threading.Thread(target=go, daemon=True).start()

    def close(self):
        self.closing = True
        self.push.set()


# ── settings: key, name, allowed values, how to show, explanation ──
ONOFF = lambda yes, no: lambda v: yes if v else no
GROUPS = (
    (
        "Кулер",
        (
            (
                "pace",
                "Как следовать за нагревом",
                (0, 1, 2),
                lambda v: ("быстро", "спокойно", "очень плавно")[v],
                (
                    "Для режимов «Тихо», «Прохладно» и «Своя кривая». Чем плавнее, тем реже меняется звук;"
                    " чем быстрее, тем холоднее процессор при рывках нагрузки."
                ),
            ),
            (
                "guard",
                "Защита от перегрева с",
                tuple(range(65, 81)),
                lambda v: f"{v} °C",
                (
                    "Начиная с этой температуры кулер ускоряется, что бы вы ни выбрали, а на 10 °C выше"
                    " работает на полную. Выключить нельзя. На режим «Авто» не действует."
                ),
            ),
            (
                "keep",
                "После перезагрузки",
                (0, 1),
                ONOFF("тот же режим", "режим «Авто»"),
                "С чего начинать, когда ноутбук включился.",
            ),
        ),
    ),
    (
        "Работа в фоне",
        (
            (
                "autostart",
                "Значок в трее при входе",
                (0, 1),
                ONOFF("да", "нет"),
                "Значок показывает температуру. Кулером управляет служба, ей значок не нужен.",
            ),
            (
                "notify",
                "Уведомления",
                (0, 1),
                ONOFF("только важные", "выключены"),
                "Без звука: процессор перегрелся, кулер остановился или контроллер долго не отвечает.",
            ),
        ),
    ),
    (
        "Вид",
        (
            (
                "animation",
                "Анимация",
                (0, 1),
                ONOFF("включена", "выключена"),
                "Кулер на экране крутится с настоящей скоростью, только в 400 раз медленнее.",
            ),
        ),
    ),
)
OPTIONS = [o for _, g in GROUPS for o in g]
SPANS = ((600, "10 мин"), (3600, "1 ч"), (12 * 3600, "12 ч"))
# one chart at a time: name, column of a point, unit, smallest padding, colour
VIEWS = (
    None,
    ("Процессор", 1, "°C", 2, WARMTH),
    ("Нагрузка", 4, "%", 4, CYAN),
    ("Кулер", 2, "об/мин", 100, SPEEDY),
)


class App:
    def __init__(self, data, splash=True):
        self.d = data
        self.tab = self.before = 0
        self.prefs = load_prefs()
        self.t0 = time.time() if splash else 0
        self.tab_at = 0
        self.quit = False
        self.row = 0
        self.scroll = 0
        self.view = 0
        self.span = 0
        self.point = 0
        self.last = time.time()
        self.mouse = (-1, -1)
        self.hover = None
        self.drag = None
        self.key_ = None
        self.base = None
        self.cache = {}
        self.area = None
        self.art = None
        self.track = None
        self.plane = None
        self.turn = 0.0
        self.speed = None
        self.fans = {}

    # ── a frame: a still layer, redrawn twice a second, and the turning fan on top of it ──
    @property
    def lively(self):
        return self.prefs["animation"]

    @property
    def fps(self):
        return 1 if not self.lively else 8 if self.tab == 0 else 4

    def draw(self, c, t):
        self.d.want_tasks = self.tab == 1
        if c.w < 84 or c.h < 24:
            c.clear()
            c.center(c.h // 2, "Сделайте окно побольше", DIM)
            self.key_ = None
            return
        if t - self.t0 < 1.35 and self.lively:
            self.splash(c, t, t - self.t0)
            self.key_ = None
            self.tab_at = t
            return
        fresh = min(1, (t - self.tab_at) / 0.28) if self.lively else 1
        L = self.d.live
        key = (
            self.tab,
            c.w,
            c.h,
            int(t * (2 if self.lively else 1)),
            L and L["t"],
            self.d.version,
            self.hover,
            self.row,
            self.scroll,
            self.view,
            self.span,
            self.point,
            self.d.error,
            repr(self.d.mine) if self.d.mine else 0,
            fresh,
        )
        if key != self.key_ or fresh < 1:
            c.clear()
            self.area = self.art = self.track = self.plane = None
            self.header(c, t)
            if not L and self.tab < 4:
                self.nobody(c)
            else:
                (self.home, self.processor, self.curve, self.options, self.journal)[self.tab](c, t)
            self.footer(c, t)
            if fresh < 1:
                c.dim(ease(fresh), 3, c.h - 3)
            if self.lively:
                stars(c, t, 3, c.h - 2)
                self.tab == 3 and aurora(c, t)
            self.key_ = key
            self.base = c.snap()
        else:
            c.restore(self.base)
        if self.art:
            self.wheel(c, t, ease(fresh))
        self.tip(c)
        self.toast(c, t)
        self.last = t

    def cached(self, c, name, key, y0, y1, draw):
        """Draws rows y0..y1 only when `key` changes, otherwise copies them."""
        old = self.cache.get(name)
        if not old or old[0] != key:
            n = len(c.hits)
            area = self.area
            self.area = None
            draw()
            self.cache[name] = (
                key,
                [[r[i][:] for r in (c.ch, c.fg, c.bg, c.bd)] for i in range(y0, y1)],
                c.hits[n:],
                self.area,
            )
            self.area = self.area or area
            return
        for i, r in enumerate(old[1], y0):
            c.ch[i], c.fg[i], c.bg[i], c.bd[i] = (v[:] for v in r)
        c.hits += old[2]
        self.area = old[3] or self.area

    def splash(self, c, t, age):
        c.clear()
        rows = ["".join(TITLE[g][i] for g in "FAN") for i in range(6)]
        w = len(rows[0])
        x = (c.w - w) // 2
        y = c.h // 2 - 6
        edge = ease(age / 0.75) * (w + 14)
        out = 1 - ease((age - 1.1) / 0.25)
        for i, r in enumerate(rows):
            for j, ch in enumerate(r):
                if ch != " " and j < edge:
                    q = ARCH(j / w * 0.8 - age * 0.25)
                    c.put(
                        x + j,
                        y + i,
                        ch,
                        lerp(BG, lerp(WHITE, q if ch == "█" else lerp(BG, q, 0.42), (edge - j) / 14), out),
                    )
        k = ease((age - 0.35) / 0.5) * out
        c.center(y + 7, "P  I  L  O  T", lerp(BG, WHITE, k), bold=True)
        c.center(y + 9, "кулер в ваших руках", lerp(BG, DIM, k))
        aurora(c, t, out)

    def mode(self):
        """The mode, also the one that has been asked for a moment ago."""
        return self.d.setting("mode") or "auto"

    def ramp(self):
        return LOOK[self.mode()]

    def header(self, c, t):
        L = self.d.live if self.d.on else None
        n = 0 if not L else round(L["rpm"] / TOP * 5)
        col = self.ramp().main
        for i in range(5):
            c.put(3 + i, 1, "▰" if i < n else "▱", lerp(col, WHITE, 0.25 * i / 5) if i < n else MUTED)
        c.sweep(9, 1, "FAN PILOT", ARCH, int(t * 3) / 3 * 0.05, 50)
        if L and L["temp"] is not None and self.tab:
            c.put(20, 1, f"{L['temp']:.0f} °C", heat(L["temp"]), bold=True)
            c.put(27, 1, f"{num(L['rpm'])} об/мин", DIM)
        x = c.w - 3 - sum(len(n) + 4 for n in TABS) + 4
        spot = []
        for i in range(c.w - 6):
            c.put(3 + i, 2, "─", lerp(BG, ARCH(i / c.w - int(t * 3) / 3 * 0.02), 0.30))
        for i, n in enumerate(TABS):
            c.put(
                x,
                1,
                n,
                WHITE if i == self.tab else TEXT if self.hover == f"tab{i}" else DIM,
                bold=i == self.tab,
            )
            c.hit(x - 2, 0, len(n) + 4, f"tab{i}", 3)
            spot.append((x, len(n)))
            x += len(n) + 4
        k = ease((t - self.tab_at) / 0.28) if self.lively else 1
        (ax, aw), (bx, bw) = spot[self.before], spot[self.tab]
        ax = round(ax + (bx - ax) * k)
        aw = round(aw + (bw - aw) * k)
        for i in range(ax - 1, ax + aw + 1):
            c.put(i, 2, "━", ARCH(i / c.w - int(t * 3) / 3 * 0.02), bold=True)

    def footer(self, c, t):
        y = c.h - 2
        on = self.d.on
        full = self.mode() == "max"
        hov = self.hover == "space"
        text = ("◂ Вернуть" if full else "▲ На полную") if on else "▶ Запустить службу"
        col = (REST if full else DRAIN).main if on else GOOD
        x = c.badge(3, y, text, WHITE if hov else col, lerp(BG, col, 0.50 if hov else 0.24))
        c.hit(3, y - 1, x - 3, "space", 3)
        c.put(x + 1, y, "Пробел", DIM)
        x += 10
        keys = (
            {
                0: [("←→", "режим"), ("↑↓", "скорость")] if on else [],
                1: [],
                2: [("←→", "точка"), ("↑↓", "скорость"), ("+ −", "нагрев"), ("Ins Del", "точки")],
                3: [("↑↓", "выбрать"), ("←→", "изменить")],
                4: [("↑↓", "листать")],
            }[self.tab]
            + [("Tab", "разделы"), ("Q", "закрыть окно")]
        )
        note = "управляет служба, окно можно закрыть" if on else "служба стоит, кулером управляет прошивка"
        dot = GOOD if on else MUTED
        if self.d.error:
            note = cut(self.d.error, c.w - x - 8)
            dot = BAD
            keys = []
        room = c.w - 5 - len(note)
        for k, v in keys:
            if x + len(k) + len(v) + 4 < c.w - 3:
                c.put(x, y, k, TEXT)
                c.put(x + len(k) + 1, y, v, MUTED)
                x += len(k) + len(v) + 4
        if x + 2 < room or self.d.error:
            c.right(c.w - 3, y, note, BAD if self.d.error else DIM)
            c.put(room, y, "●" if on or self.d.error else "○", dot)

    def toast(self, c, t):
        if not self.d.toast:
            return
        text, col, at, sec = self.d.toast
        age = t - at
        if age > sec:
            self.d.toast = None
            return
        k = min(1, ease(age / 0.25), ease((sec - age) / 0.3)) if self.lively else 1
        w = min(c.w - 8, len(text) + 6)
        x = (c.w - w) // 2
        y = c.h - 6
        c.panel(x, y, w, 3, lerp(BG, PANEL2, k))
        c.put(x + 2, y + 1, "▌", lerp(BG, col, k))
        c.put(x + 4, y + 1, cut(text, w - 6), lerp(BG, WHITE, k))

    def nobody(self, c):
        y = c.h // 2 - 2
        if not self.d.known:
            c.center(y, "Смотрю, как дела у кулера…", DIM)
            return
        c.center(y, "Служба не запущена", WHITE, bold=True)
        c.center(y + 2, "Кулером управляет прошивка, как с завода.", TEXT)
        c.center(y + 3, "Пробел запустит службу, и появятся режимы, графики и кривая.", DIM)

    # ── screen 1: the fan ──
    def home(self, c, t):
        L = self.d.live
        low = c.h - 3
        chart = 0 if c.h < 30 else 8 if c.h < 34 else 10 if c.h < 40 else 12 + (c.h - 40) // 2
        body = low - 4 - (chart + 1 if chart else 0)
        h = min(body, 27, (c.w - 50) // 2)
        self.art = (3, 4 + (body - h) // 2, h)
        X = 3 + 2 * h + 4
        R = c.w - 3 - X
        rows = 1 if R >= 56 else 2
        blocks = dict(head=1, big=4, modes=rows, slider=2, cards=5, words=1)
        need = sum(blocks.values())
        if need > body:
            blocks["cards"] -= 1
            need -= 1
        spare = body - need
        gaps = {}
        for b in ("big", "modes", "slider", "cards", "words", "big", "modes", "slider", "cards"):
            if spare > 0:
                gaps[b] = gaps.get(b, 0) + 1
                spare -= 1
        y = 4 + spare // 2
        for name, n in blocks.items():
            y += gaps.get(name, 0)
            getattr(self, "home_" + name)(c, t, X, y, R, n, L)
            y += n
        if chart:
            self.history(c, t, low, chart)

    def home_head(self, c, t, x, y, w, h, L):
        m = self.mode()
        q = c.badge(x, y, MODES[m], LOOK[m].main) + 1
        text = "управляет прошивка" if m == "auto" and L["target"] is None else "управляет Fan Pilot"
        c.put(q, y, text, DIM)
        if w > 56:
            c.right(x + w, y, "с " + time.strftime("%H:%M", time.localtime(L["since"])), MUTED)

    def home_big(self, c, t, x, y, w, h, L):
        end = x + w
        x = big(c, x, y, str(L["rpm"]), self.ramp(), int(t * 3) / 3 * 0.05) + 2
        w = end - x
        c.put(x, y, "об/мин", WHITE, bold=True)
        goal = L["target"]
        if goal is not None and w > 22:
            c.put(x + 8, y, cut(f"цель {num(goal)}", w - 8), TEXT if abs(goal - L["rpm"]) > 150 else DIM)
        text, col = self.words(L)
        for i, l in enumerate(wrap(text, w)[:3]):
            c.put(x, y + 1 + i, cut(l, w), col)

    def words(self, L):
        """What is going on, the most important thing only."""
        m = self.mode()
        goal = L["target"]
        if L["trouble"] == "still":
            return "Кулер должен крутиться, но стоит. Не мешает ли ему что-нибудь?", BAD
        if L["trouble"] == "blind":
            return "Датчик температуры молчит, поэтому кулером управляет прошивка.", BAD
        if L["asleep"] is not None and L["asleep"] > 3:
            return f"Контроллер ноутбука не отвечает {lasted(L['asleep'])}. Бужу его.", WARN
        least = fan.SPEED[fan.step(L["floor"])]  # the fan has steps: the next one that is fast enough
        if goal is not None and L["floor"] and goal <= least and m != "max":
            return f"Процессор горячий: медленнее {num(least)} нельзя.", WARN
        if L["asks"]:
            a = max(L["asks"], key=lambda a: a["rpm"])
            return f"{cut(a['who'], 16)} просит не медленнее {num(a['rpm'])}.", CYAN
        g = self.d.setting("guard")
        return {
            "auto": "Скорость выбирает прошивка ноутбука, как с завода.",
            "quiet": "Тихо, пока процессор не нагреется.",
            "cool": "Держу процессор холодным, кулер слышнее.",
            "max": "Полный ход. Пробел вернёт прежний режим.",
            "manual": f"Постоянная скорость. С {g} °C кулер сам пойдёт быстрее.",
            "curve": "Скорость по вашей кривой, она в разделе 3.",
        }[m], DIM

    def home_modes(self, c, t, x, y, w, h, L):
        m = self.mode()
        q = x
        for i, (k, name) in enumerate(MODES.items()):
            name = "Кривая" if k == "curve" else name
            if h > 1 and i == 3:
                q, y = x, y + 1
            on, hov = k == m, self.hover == "mode:" + k
            col = LOOK[k].main
            end = c.badge(
                q,
                y,
                name,
                BG if on else WHITE if hov else TEXT,
                col if on else lerp(BG, col, 0.34) if hov else PANEL2,
            )
            c.hit(q, y, end - q, "mode:" + k)
            q = end + 1

    def home_slider(self, c, t, x, y, w, h, L):
        """The whole range of the fan. Lit: the real speed; the bright mark: what is wanted. Taking the mark means: by hand."""
        w = min(w, 76)
        m = self.mode()
        own = m == "manual"
        want = self.d.setting("rpm") if own else L["target"]
        at = lambda rpm: x + round(rpm / TOP * (w - 1))
        ramp = self.ramp()
        real = at(L["rpm"])
        low = at(L["floor"]) if L["floor"] and L["target"] is not None else x - 1
        hov = self.hover == "slide" or self.drag == "slide"
        for i in range(x, x + w):
            r = (i - x) / (w - 1) * TOP
            lit = i <= real and L["rpm"]
            gap = 4450 < r < 5550
            col = ramp((i - x) / 90) if lit else lerp(BG, BAD, 0.55) if i <= low else FAINT
            c.put(i, y, "╌" if gap and not lit else "━", col, bold=bool(lit))
        if want is not None:
            i = at(want)
            c.put(i, y, "█", WHITE if own or hov else lerp(DIM, WHITE, 0.4))
            text = num(want)
            left = max(x, min(x + w - len(text), i - len(text) // 2))
            c.put(left, y + 1, text, WHITE if own or hov else DIM, bold=own)
        else:
            left, text = x + w, ""
        for text_, spot in (("стоп", x), (num(TOP), x + w - len(num(TOP)))):
            if spot + len(text_) + 1 < left or spot > left + len(text) + 1:
                c.put(spot, y + 1, text_, MUTED)
        if hov and self.hover == "slide" and not self.drag:
            v = self.at_slider(self.mouse[0], x, w)
            c.put(at(v), y, "█", lerp(ramp.main, WHITE, 0.3))
        c.hit(x, y, w, "slide", 2)
        self.track = (x, y, w)

    def at_slider(self, mx, x, w):
        return nearest(max(0, min(1, (mx - x) / (w - 1))) * TOP)

    def home_cards(self, c, t, x, y, w, h, L):
        n = 4 if w >= 56 else 3
        cw = (w - (n - 1) * 2) // n
        recent = self.d.fast[-300:]
        temp = L["temp"]
        ghz = max((m or 0 for _, m in L["cores"]), default=0) / 1000
        g = L["gpu"]
        short = cw < 15
        cards = [
            ("Нагрев" if short else "Процессор", "—" if temp is None else f"{temp:.0f} °C", heat(temp or 0), "view1",
             [p[1] for p in recent]),
            ("Нагрузка", f"{L['load']} %", TEXT, "view2", [p[4] for p in recent]),
            ("Частота", f"{dec(ghz)} ГГц", WARN if L["cap"] else TEXT, "tab1", None),
            ("Видеочип", "—" if g.get("temp") is None else f"{g['temp']:.0f} °C", heat(g.get("temp") or 0), "tab1", None),
        ][:n]
        for i, (name, value, col, key, vals) in enumerate(cards):
            q = x + i * (cw + 2)
            bg = PANEL2 if self.hover == key + f"#{i}" else PANEL
            c.panel(q, y, cw, h, bg)
            picked = key == f"view{self.view}"
            c.put(q + 2, y + 1, cut(name, cw - 3), TEXT if picked else DIM)
            c.put(q + 2, y + 2, cut(value, cw - 3), WHITE if col is TEXT else col, bold=True)
            if picked:
                c.put(q, y + 1, "▌", self.ramp().main)
                c.put(q, y + 2, "▌", self.ramp().main)
            c.hit(q, y, cw, key + f"#{i}", h)
            if h < 5:
                continue
            if vals:
                spark(
                    c,
                    q + 2,
                    y + 3,
                    cw - 4,
                    [v for _, v in bins(list(enumerate(vals)), 0, max(1, len(vals)), (cw - 4) * 2)],
                    lerp(bg, WARMTH if i == 0 else CYAN, 0.75),
                )
            elif i == 2:
                for j, (_, m) in enumerate(L["cores"][: (cw - 3) // 2]):
                    k = max(0, min(7, round((m or 0) / 3600 * 8)))
                    c.put(q + 2 + j * 2, y + 3, "▁▂▃▄▅▆▇█"[k], CORE[j % 4])
            elif g.get("load") is not None:
                for j in range(cw - 4):
                    c.put(q + 2 + j, y + 3, "━", VIOLET if (j + 0.5) / (cw - 4) * 100 < g["load"] else TRACK)

    def home_words(self, c, t, x, y, w, h, L):
        """The last line: what the laptop's own controller does to the processor, or how much is left to the limit."""
        temp = L["temp"]
        if L["cap"]:
            c.put(x, y, cut(f"▼ Из-за нагрева частота упала до {dec(L['cap'] / 1000)} ГГц", w), WARN)
        elif temp is not None:
            top = max((p[1] for p in self.d.fast[-600:]), default=temp)
            text = f"Самое жаркое за 10 минут: {top:.0f} °C"
            c.put(x, y, text, DIM)
            if self.d.live["wakes"] and w > len(text) + 34:
                c.put(x + len(text) + 3, y, f"контроллер разбужен {fan.times(self.d.live['wakes'])}", MUTED)

    def wheel(self, c, t, k):
        """The fan itself. It turns as fast as the real one, 400 times slower."""
        L = self.d.live
        x, y, h = self.art
        if h not in self.fans:
            self.fans[h] = Fan(h)
        f = self.fans[h]
        dt = min(0.5, max(0, t - self.last))
        real = L["rpm"] if self.d.on else 0
        self.speed = real if self.speed is None or not self.lively else self.speed + (real - self.speed) * min(1, dt * 3)
        if self.lively:
            self.turn = (self.turn + self.speed / 60 / SLOWER * dt) % 1
        temp = L["temp"]
        col = heat(temp) if temp is not None and self.d.on else MUTED
        ramp = self.ramp()
        want = self.d.setting("rpm") if self.mode() == "manual" and L["target"] is not None else L["target"]
        f.scale(
            c,
            x,
            y,
            self.speed / TOP,
            lambda p: lerp(BG, ramp(p * 0.5), k),
            lerp(BG, TRACK, k),
            None if want is None else max(want, L["target"]) / TOP,
            lerp(BG, WHITE, k),
        )
        hub = lerp(BG, PANEL2, k)
        f.draw(c, x, y, self.turn, lerp(BG, col, 0.55 * k), lerp(BG, col, k), hub)
        mid = y + h // 2
        if temp is not None:
            c.center(mid - (h > 15), f"{temp:.0f} °C", lerp(BG, WHITE, k), x, 2 * h, bold=True, bg=hub)
        if h > 15:
            word = "горячо" if (temp or 0) >= 80 else "тепло" if (temp or 0) >= 62 else "норма"
            c.center(mid + 1, word, lerp(BG, col, k), x, 2 * h, bg=hub)
        # the opening of the dial
        c.center(y + h - 1, f"{L['rpm'] / TOP * 100:.0f} %", lerp(BG, TEXT, k), x, 2 * h)

    # ── the chart of the last hours ──
    def strip(self, c, x, y, w, h):
        px = x
        for i, (n, col) in enumerate(
            (("Всё вместе", WHITE), ("температура, °C", WARMTH), ("нагрузка, %", CYAN), ("кулер, % от полной", SPEEDY))
        ):
            key = f"view{i}"
            on = i == self.view
            if i:
                c.put(px, y, "━━", col if on or not self.view else lerp(BG, col, 0.4))
                px += 3
            c.put(px, y, n, WHITE if on else TEXT if self.hover == key else DIM if not self.view else MUTED, bold=on)
            c.hit(px - (3 if i else 1), y, len(n) + (4 if i else 2), key)
            px += len(n) + 3
        px = x + w
        for i, (_, n) in reversed(list(enumerate(SPANS))):
            key = f"span{i}"
            c.right(px, y, n, WHITE if i == self.span else TEXT if self.hover == key else MUTED, bold=i == self.span)
            c.hit(px - len(n) - 1, y, len(n) + 2, key)
            px -= len(n) + 3
        now = time.time()
        all_ = self.d.fast if self.span == 0 else self.d.slow
        x0 = now - SPANS[self.span][0]
        pts = all_[bisect.bisect_left(all_, (x0,)) :]
        X, W, Y, H = x + 6, w - 13, y + 1, h - 2
        if len(pts) < 3:
            c.center(y + h // 2, "График появится через несколько секунд", MUTED)
            return
        x1 = now
        hole = 20 if self.span == 0 else 60

        def line(k, part=1.0):
            out = []
            last = None
            for p in pts:
                if last and p[0] - last > hole:
                    out.append((p[0], None))
                out.append((p[0], p[k] * part))
                last = p[0]
            return bins(out, x0, x1, W * 2)

        if self.view:
            _, col_, unit, least, color = VIEWS[self.view]
            vals = [p[col_] for p in pts]
            lo, hi = min(vals), max(vals)
            pad = max((hi - lo) * 0.08, least)
            lo, hi = max(0, lo - pad), hi + pad
            series = [(line(col_), color)]
            show = (lambda v: num(v)) if col_ == 2 else (lambda v: f"{v:.0f}")
            marks = [(vals[-1], show(vals[-1]), color)]
        else:
            lo, hi = 0, 100
            series = [(line(4), lerp(BG, CYAN, 0.7)), (line(2, 100 / TOP), SPEEDY), (line(1), WARMTH)]
            show = lambda v: f"{v:.0f}"
            p = pts[-1]
            marks = [
                (p[1], f"{p[1]:.0f} °C", WARMTH),
                (p[2] * 100 / TOP, f"{p[2] * 100 / TOP:.0f} %", SPEEDY),
                (p[4], f"{p[4]} %", CYAN),
            ]
        for r in (0, H // 2, H - 1):
            v = hi - (hi - lo) * (r + 0.5) / H
            if not self.view:
                v = (100, 50, 0)[(0, H // 2, H - 1).index(r)]
            c.right(X - 1, Y + r, show(v), MUTED)
            c.put(X, Y + r, "┈" * W, lerp(BG, FAINT, 0.6))
        under(c, X, Y, W, H, [q for q in series[0][0] if q[1] is not None], series[0][1], lo, hi, x0, x1, 0.22)
        if not self.view:
            under(c, X, Y, W, H, [q for q in series[1][0] if q[1] is not None], SPEEDY, lo, hi, x0, x1, 0.16)
        plot(c, X, Y, W, H, series, lo, hi, x0, x1)
        r = -1
        marks.sort(key=lambda m: -m[0])
        for n, (v, text, col) in enumerate(marks):
            r = min(H - len(marks) + n, max(r + 1, int((hi - v) / (hi - lo) * H)))
            c.put(X + W + 1, Y + r, text, col, bold=True)  # one below the other, never in the same row
        step = next(v for v in (60, 120, 300, 600, 1800, 3600, 7200, 10800, 21600) if (x1 - x0) / v <= max(2, W // 14))
        off = time.localtime().tm_gmtoff
        q = (int((x0 + off) // step) + 1) * step - off
        while q < x1:
            px = X + int((q - x0) / (x1 - x0) * W)
            if X + 2 <= px and px + 3 < X + W - 7:
                c.put(px - 2, Y + H, time.strftime("%H:%M", time.localtime(q)), MUTED)
            q += step
        c.right(X + W, Y + H, "сейчас", MUTED)
        self.area = ("strip", X, Y, W, H, x0, x1, pts, [p[0] for p in pts])

    def plate(self, c, mx, my, head, body, col=WHITE):
        w = max(len(head), *(len(b) for b, _ in body)) + 4
        h = len(body) + 3
        x = mx + 2 if mx + 2 + w < c.w - 2 else mx - w - 1
        y = max(3, min(my - 1, c.h - 3 - h))
        c.panel(x, y, w, h, PANEL2)
        c.put(x + 2, y + 1, head, col, bold=True)
        for r, (b, k) in enumerate(body):
            c.put(x + 2, y + 2 + r, b, k)

    def tip(self, c):
        """The values under the mouse: the fan, or a moment on a chart."""
        mx, my = self.mouse
        L = self.d.live
        if self.drag:
            return
        if self.art and L:
            x, y, h = self.art
            if math.hypot(mx + 0.5 - x - h, 2 * (my + 0.5 - y) - h) < h:
                body = [
                    (f"{num(L['rpm'])} об/мин сейчас, {L['rpm'] / TOP * 100:.0f} % от полной", WHITE),
                    (
                        "скорость выбирает прошивка"
                        if L["target"] is None
                        else f"{num(L['target'])} об/мин задано (белая метка)",
                        TEXT,
                    ),
                    ("цвет лопастей: температура процессора", DIM),
                    (f"здесь он крутится в {SLOWER} раз медленнее", DIM),
                ]
                self.plate(c, mx, my, "Кулер", body, self.ramp().main)
                return
        if not self.area:
            return
        kind, X, Y, W, H, x0, x1, pts, xs = self.area
        if not (X <= mx < X + W and Y <= my < Y + H) or not pts:
            return
        at = x0 + (x1 - x0) * (mx - X + 0.5) / W
        i = min(len(xs) - 1, bisect.bisect_left(xs, at))
        i -= i > 0 and at - xs[i - 1] < xs[i] - at
        p = pts[i]
        if abs(p[0] - at) > max(20, (x1 - x0) / W * 3):
            return
        goal = "" if p[3] is None else f", цель {num(p[3])}"
        body = [
            (f"{p[1]:.0f} °C процессор", WARMTH),
            (f"{num(p[2])} об/мин{goal}", SPEEDY),
            (f"{p[4]} % нагрузка", CYAN),
            (f"режим «{MODES.get(p[5], '?')}»", DIM),
        ]
        for r in range(H):
            if c.ch[Y + r][mx] in " ┈":
                c.put(mx, Y + r, "│", MUTED)
        self.plate(c, mx, my, time.strftime("%H:%M:%S", time.localtime(p[0])), body)

    # ── screen 2: the processor ──
    def processor(self, c, t):
        L = self.d.live
        low = c.h - 3
        chart = 0 if c.h < 33 else 9 if c.h < 38 else 10 if c.h < 44 else 12 + (c.h - 44) // 3
        if chart:
            self.history(c, t, low, chart)
            low -= chart + 1
        temp = L["temp"]
        lw = max(38, min(54, c.w * 36 // 100))
        x, y = 3, 4
        airy = low - y >= 19
        c.sweep(x, y, "Температура", ARCH, 0, 50)
        by = y + 1 + airy
        q = big(c, x, by, "0" if temp is None else f"{temp:.0f}", Ramp(*self.hexes(temp or 0)), 0) + 2
        recent = [p[1] for p in self.d.fast[-600:]] or [temp or 0]
        c.put(q, by, "°C", WHITE, bold=True)
        c.put(q, by + 1, f"от {min(recent):.0f} до {max(recent):.0f} °C", TEXT)
        c.put(q, by + 2, "за последние 10 минут", DIM)
        self.gauge(c, x, by + 5, lw, temp or 0, max(recent))
        # the cores
        X = x + lw + 4
        W = c.w - 3 - X
        c.sweep(X, y, "Ядра", ARCH, 0, 50)
        c.put(X + 6, y, f"всего {L['load']} %", DIM)
        cores = L["cores"]
        n = len(cores) or 1
        cols = 2 if n <= 4 else 4
        rows = -(-n // cols)
        cw = (W - (cols - 1) * 2) // cols
        ch = max(4, min(9, (low - y - 7) // rows))
        now = time.time() if abs(time.time() - t) > 5 else t
        for i, (load, mhz) in enumerate(cores):
            px, py = X + i % cols * (cw + 2), y + 1 + i // cols * ch
            if py + ch > low:
                break
            col = CORE[i % len(CORE)]
            c.panel(px, py, cw, ch, PANEL)
            c.put(px + 2, py + 1, f"Ядро {i + 1}" if cw > 24 else f"{i + 1}", DIM)
            c.put(px + (10 if cw > 24 else 5), py + 1, f"{load} %", WHITE, bold=True)
            c.right(px + cw - 2, py + 1, "—" if not mhz else f"{dec(mhz / 1000)} ГГц", TEXT)
            bar = cw - 4
            for j in range(bar):
                c.put(px + 2 + j, py + 2, "▄" if ch > 4 else "━", lerp(TRACK, col, load / 100 * bar - j))
            if ch > 5:
                h = ch - 4
                end = self.d.cores[-1][0] if self.d.cores else now
                pts = bins([(a, v[i]) for a, v in self.d.cores if i < len(v)], end - 300, end, bar * 2)
                under(c, px + 2, py + 3, bar, h, pts, col, 0, 100, end - 300, end, 0.35)
                plot(c, px + 2, py + 3, bar, h, [(pts, lerp(PANEL, col, 0.8))], 0, 100, end - 300, end)
        # the graphics part, and who else has a say
        gy = by + 7 + airy
        g = L["gpu"]
        if gy + 1 < low:
            c.sweep(x, gy, "Видеочип", ARCH, 0, 50)
            bits = [
                None if g.get("temp") is None else (f"{g['temp']:.0f} °C", heat(g["temp"])),
                None if g.get("load") is None else (f"{g['load']:.0f} % занят", TEXT),
                None if g.get("mhz") is None else (f"{g['mhz']:.0f} МГц", DIM),
            ]
            px = x
            for b in filter(None, bits):
                c.put(px, gy + 1, b[0], b[1], bold=b is bits[0])
                px += len(b[0]) + 3
        ny = gy + 3
        if L["cap"]:
            text = f"▼ Из-за нагрева частота упала до {dec(L['cap'] / 1000)} ГГц. Чем быстрее кулер, тем быстрее процессор."
            for l in wrap(text, lw)[:3]:
                if ny < low:
                    c.put(x, ny, l, WARN)
                    ny += 1
            ny += 1
        o = self.d.drive
        if o and ny + 1 < low:
            volt = [v for v in o.get("volt") or [] if isinstance(v, (int, float))]  # one for each pair of cores
            c.sweep(x, ny, "Overdrive", ARCH, 0, 50)
            bits = [
                str(o["profile"]) if o.get("profile") else None,
                f"{dec(o['watts'])} Вт" if isinstance(o.get("watts"), (int, float)) else None,
                f"{dec(max(volt), 2)} В" if volt else None,
            ]
            c.put(x, ny + 1, cut("   ".join(filter(None, bits)), lw), TEXT)
            if o.get("throttle") and ny + 2 < low:
                c.put(x, ny + 2, cut(f"придерживает: {o['throttle']}", lw), WARN)
        # who keeps it busy
        ty = y + 1 + rows * ch + (airy and low - (y + 1 + rows * ch) > 6)
        if ty + 1 >= low:
            return
        c.sweep(X, ty, "Кто нагружает", ARCH, 0, 50)
        c.put(X + 15, ty, "доля от всего процессора", MUTED)
        tasks = self.d.tasks
        if tasks is None:
            c.put(X, ty + 1, "считаю…", MUTED)
        for i, (share, count, name) in enumerate((tasks or [])[: low - ty - 1]):
            if share < 0.05:
                break
            yy = ty + 1 + i
            c.put(X, yy, cut(name, 20) + (f" ×{count}" if count > 1 else ""), TEXT if i < 3 else DIM)
            bx = X + 27
            bw = W - 27 - 8
            for j in range(bw):
                c.put(bx + j, yy, "━", lerp(TRACK, WARMTH if share > 25 else CYAN, share / 100 * bw - j))
            c.right(X + W, yy, f"{dec(share)} %", WHITE if i < 3 else DIM)

    def history(self, c, t, low, chart):
        """The chart at the bottom, the same on the first two screens."""
        self.cached(
            c,
            "strip",
            (
                int(t / (1, 5, 20)[self.span]),
                c.w,
                c.h,
                chart,
                self.view,
                self.span,
                self.hover if self.hover and self.hover[:4] in ("view", "span") else 0,
                len(self.d.fast) > 2,
            ),
            low - chart,
            low,
            lambda: self.strip(c, 3, low - chart, c.w - 6, chart),
        )

    @staticmethod
    def hexes(t):
        a = heat(t)
        return ["#%02x%02x%02x" % v for v in (a, lerp(a, WHITE, 0.25), a, lerp(a, BLUE, 0.2))]

    def gauge(self, c, x, y, w, temp, top):
        """30 to 100 degrees; the marks: where the protection begins, and the hottest moment."""
        at = lambda v: x + round(max(0, min(1, (v - 30) / 70)) * (w - 1))
        for i in range(w):
            v = 30 + 70 * i / (w - 1)
            c.put(x + i, y, "█" if v <= temp else "▄", heat(v) if v <= temp else lerp(BG, heat(v), 0.28))
        c.put(at(top), y, "▌", WHITE)
        g = self.d.setting("guard") or 75
        for v, text in ((30, "30"), (g, f"{g} защита"), (100, "100")):
            c.put(min(at(v), x + w - len(text)), y + 1, text, MUTED)

    # ── screen 3: the curve ──
    def points(self):
        return self.d.setting("curve") or [list(p) for p in fan.OWN]

    def curve(self, c, t):
        L = self.d.live
        low = c.h - 3
        on = self.mode() == "curve"
        pts = self.points()
        self.point = max(0, min(len(pts) - 1, self.point))
        X, Y = 10, 7
        W, H = c.w - 3 - X - (28 if c.w >= 108 else 0), low - Y - 1
        # head: is it in use, and where to begin
        q = 3
        hov = self.hover == "mode:curve"
        if on:
            q = c.badge(q, 4, "Включена", ARCH.main) + 1
        else:
            q = c.badge(q, 4, "▶ Включить", WHITE if hov else GOOD, lerp(BG, GOOD, 0.5 if hov else 0.24))
            c.hit(3, 4, q - 3, "mode:curve")
            q += 1
        c.put(q, 4, "взять за основу:", MUTED)
        q += 17
        for k in ("quiet", "cool"):
            hov = self.hover == "base:" + k
            e = c.badge(q, 4, MODES[k], WHITE if hov else LOOK[k].main, lerp(BG, LOOK[k].main, 0.4 if hov else 0.18))
            c.hit(q, 4, e - q, "base:" + k)
            q = e + 1
        t0, t1 = SPAN_T
        px = lambda v: X + (v - t0) / (t1 - t0) * (W - 1)
        py = lambda r: Y + (1 - r / TOP) * (H - 1)
        # below this line nobody gets
        g = self.d.setting("guard") or 75
        for i in range(W):
            v = t0 + (t1 - t0) * i / (W - 1)
            f = floor(v, g)
            for j in range(H):
                r = TOP * (1 - j / (H - 1))
                if f and r < f:
                    c.bg[Y + j][X + i] = lerp(BG, BAD, 0.16)
        for r in range(0, 6000, 1000):
            j = round(py(r))
            c.right(X - 1, j, num(r), MUTED)
            for i in range(W):
                if c.ch[j][X + i] == " ":
                    c.put(X + i, j, "┈", lerp(BG, FAINT, 0.55))
        for v in range(t0, t1 + 1, 10 if W > 60 else 20):
            i = round(px(v))
            c.put(min(i, X + W - 2) - 1, Y + H, f"{v}", MUTED)
        c.right(X + W + (3 if c.w >= 108 else 0), Y + H, "°C", MUTED)
        # how the firmware does it: what has been seen in the automatic mode
        seen = {}
        for p in self.d.slow:
            if p[5] == "auto" and p[3] is None and t0 <= p[1] <= t1:
                k = (round((px(p[1]) - X) * 2), round((py(p[2]) - Y) * 4))
                seen[k] = seen.get(k, 0) + 1
        dots = {}
        for (i, j), _ in seen.items():
            cell = (i >> 1, j >> 2)
            dots[cell] = dots.get(cell, 0) | DOT[j & 3][i & 1]
        for (i, j), m in dots.items():
            if 0 <= i < W and 0 <= j < H:
                c.put(X + i, Y + j, chr(0x2800 + m), lerp(BG, IDLE.main, 0.75))
        # the curve
        line = [(t0, pts[0][1])] + [tuple(p) for p in pts] + [(t1, pts[-1][1])]
        plot(c, X, Y, W, H, [(line, ARCH.main if on else lerp(BG, ARCH.main, 0.7))], 0, TOP, t0, t1)
        now, rpm = L["soft"] or L["temp"] or 0, L["rpm"]
        if t0 <= now <= t1:
            i, j = round(px(now)), round(py(rpm))
            for r in range(H):
                if c.ch[Y + r][i] in " ┈":
                    c.put(i, Y + r, "╎", lerp(BG, heat(now), 0.6))
            c.put(i, j, "◆", heat(now), bold=True)
            text = f" сейчас {now:.0f} °C, {num(rpm)} "
            side = i + 2 if i + 2 + len(text) < X + W else i - 1 - len(text)
            c.put(side, j, text, heat(now))
        for n, (v, r) in enumerate(pts):
            i, j = round(px(v)), round(py(r))
            pick = n == self.point
            hot = self.hover == f"point{n}" or self.drag == f"point{n}"
            col = WHITE if pick or hot else ARCH(n / 8)
            c.put(i - 1, j, "▐", col)
            c.put(i, j, "█", col)
            c.put(i + 1, j, "▌", col)
            c.hit(i - 2, j - 1, 5, f"point{n}", 3)
        self.plane = (X, Y, W, H)
        n = self.point
        v, r = pts[n]
        text = f"точка {n + 1}: {v} °C, {num(r)} об/мин"
        if c.w >= 108:
            x = X + W + 4
            w = c.w - 3 - x
            c.put(x, Y, f"Точка {n + 1} из {len(pts)}", WHITE, bold=True)
            c.put(x, Y + 1, f"с {v} °C", TEXT)
            c.put(x, Y + 2, f"{num(r)} об/мин", TEXT)
            hint = "Тяните точки мышью. Щелчок по линии добавит точку, правая кнопка уберёт."
            for i, l in enumerate(wrap(hint, w)):
                c.put(x, Y + 4 + i, l, DIM)
            yy = Y + 5 + len(wrap(hint, w))
            for sign, col, words in (
                ("⣿⣿", lerp(BG, IDLE.main, 0.75), "так делает прошивка" if seen else "прошивка: пока не видел"),
                ("  ", BAD, "сюда не пустит защита"),
                ("◆ ", heat(now), "сейчас"),
            ):
                c.put(x, yy, sign, col, lerp(BG, BAD, 0.3) if sign == "  " else None)
                for l in wrap(words, w - 3):
                    c.put(x + 3, yy, l, DIM)
                    yy += 1
        else:
            c.put(3, 5, text, TEXT)

    def drag_point(self, n, mx, my):
        """A point follows the mouse, and its neighbours give way only in speed, never in order."""
        X, Y, W, H = self.plane
        p = [list(v) for v in self.points()]
        t0, t1 = SPAN_T
        v = round(t0 + (mx - X) / (W - 1) * (t1 - t0))
        r = nearest(round(max(0, min(1, 1 - (my - Y) / (H - 1))) * TOP))
        self.move_point(p, n, v, r)

    def move_point(self, p, n, v, r):
        lo = p[n - 1][0] + 1 if n else SPAN_T[0]
        hi = p[n + 1][0] - 1 if n + 1 < len(p) else SPAN_T[1]
        p[n] = [max(lo, min(hi, v)), max(0, min(TOP, r))]
        for i in range(n):
            p[i][1] = min(p[i][1], p[n][1])
        for i in range(n + 1, len(p)):
            p[i][1] = max(p[i][1], p[n][1])
        self.point = n
        if p != self.points():
            self.d.set(curve=p)

    def add_point(self, v=None):
        p = [list(q) for q in self.points()]
        if len(p) >= POINTS[1]:
            self.d.say(f"Больше {POINTS[1]} точек не нужно", WARN)
            return
        if v is None:  # into the widest gap next to the chosen one
            n = min(self.point, len(p) - 2)
            v = (p[n][0] + p[n + 1][0]) // 2
        if any(abs(v - a) < 2 for a, _ in p) or not SPAN_T[0] <= v <= SPAN_T[1]:
            return
        p.append([v, nearest(along(p, v))])
        p.sort()
        self.point = next(i for i, q in enumerate(p) if q[0] == v)
        self.d.set(curve=p)

    def drop_point(self, n):
        p = [list(q) for q in self.points()]
        if len(p) <= POINTS[0]:
            self.d.say("Две точки должны остаться", WARN)
            return
        if 0 <= n < len(p):
            del p[n]
            self.point = min(n, len(p) - 1)
            self.d.set(curve=p)

    # ── screen 4: settings ──
    def value(self, k):
        return self.prefs[k] if k in self.prefs else self.d.setting(k)

    def options(self, c, t):
        n = len(OPTIONS)
        heads = len(GROUPS)
        side = c.w >= 118
        room = c.h - 7 - 3 * (not side)
        loose = room >= n * 2 + heads * 2 - 1
        gap = room >= (n * 2 + heads * 3 - 3 if loose else n + heads * 2 - 1)
        y = 4
        i = 0
        W = 76 if side else min(c.w - 6, 100)
        X = 40
        for g, items in GROUPS:
            c.sweep(3, y, g, ARCH, 0, 50)
            y += 1 + loose
            for k, name, vals, show, hint in items:
                on = i == self.row
                hov = (
                    self.hover
                    and self.hover.rstrip("0123456789:") in ("row", "less", "more", "flip", "pick")
                    and int(re.search(r"\d+", self.hover).group()) == i
                )
                v = self.value(k)
                if on or hov:
                    for q in range(W):
                        c.put(
                            3 + q,
                            y,
                            " ",
                            bg=lerp(
                                BG,
                                ARCH(q / 130 + 0.02) if on else FAINT,
                                (0.26 if on else 0.35) * (1 if side and on else min(1, (W - q) / 24)),
                            ),
                        )
                if on:
                    c.put(3, y, "▌", PINK)
                    here = y, hint
                c.put(6, y, name, WHITE if on else TEXT, bold=on)
                c.hit(3, y, X - 5, f"row{i}")
                if v is None:
                    c.put(X, y, "…", DIM)
                elif len(vals) == 2:
                    for q in range(4):
                        c.put(X + 1 + q, y, "━", GOOD if v else MUTED)
                    c.put(X + (4 if v else 1), y, "●", WHITE if v else DIM)
                    c.put(X + 21, y, show(v), WHITE if on else TEXT if v else DIM, bold=on)
                    c.hit(X, y, W + 3 - X, f"flip{i}")
                else:
                    f = min(range(len(vals)), key=lambda q: abs(vals[q] - v)) / (len(vals) - 1) * 13
                    c.put(X - 2, y, "◂", PINK if on else MUTED)
                    c.put(X + 16, y, "▸", PINK if on else MUTED)
                    c.hit(X - 3, y, 3, f"less{i}")
                    c.hit(X + 15, y, 4, f"more{i}")
                    for q in range(14):
                        c.put(
                            X + 1 + q,
                            y,
                            "●" if q == round(f) else "━",
                            WHITE if q == round(f) else ARCH(q / 40) if q < f else FAINT,
                        )
                        c.hit(X + 1 + q, y, 1, f"pick{i}:{round(q / 13 * (len(vals) - 1))}")
                    c.put(X + 21, y, show(v), WHITE if on else TEXT, bold=on)
                y += 1 + loose
                i += 1
            y += gap
        if side:
            x = 3 + W
            w = c.w - 3 - x
            text = wrap(here[1], w - 6)
            h = len(text) + 2
            y = max(3, min(here[0] - 1, c.h - 3 - h))
            c.panel(x, y, w, h, PANEL2)
            for q, l in enumerate(text):
                c.put(x + 3, y + 1 + q, l, TEXT)
        else:
            for q, l in enumerate(wrap(here[1], c.w - 6)[:2]):
                c.put(3, c.h - 5 + q, l, DIM)

    def change(self, i, way, to=None):
        k, n, vals, *_ = OPTIONS[i]
        self.row = i
        v = self.value(k)
        if v is None:
            return
        at = min(range(len(vals)), key=lambda q: abs(vals[q] - v))
        new = vals[
            to if to is not None else 1 - at if len(vals) == 2 else max(0, min(len(vals) - 1, at + way))
        ]
        if new == v:
            return
        if k in self.prefs:
            self.prefs[k] = new
            save_prefs(self.prefs)
        else:
            self.d.set(**{k: new})
        self.key_ = None

    # ── screen 5: the journal ──
    def story(self):
        """The events in plain words: (at, sign, colour, title, text). The same thing many times in a row is one line."""
        sign = dict(
            start=("▶", GOOD),
            stop=("■", DIM),
            mode=("◆", VIOLET),
            hot=("▲", BAD),
            cooled=("▼", GOOD),
            ask=("·", CYAN),
            asleep=("·", MUTED),
            deaf=("!", WARN),
            still=("!", BAD),
            turns=("✓", GOOD),
            blind=("!", BAD),
            sees=("✓", GOOD),
            error=("!", BAD),
        )
        out = []
        last = n = None
        for r in self.d.events:
            head, text = fan.words(r)
            ic, col = sign.get(r["what"], ("·", MUTED))
            if r["what"] == "asleep" and last == "asleep" and out[-1][0][:10] == r["at"][:10]:
                n += 1
                out[-1] = (r["at"], ic, col, head, f"засыпал {fan.times(n)} подряд, каждый раз разбужен")
            else:
                n = 1
                out.append((r["at"], ic, col, head, text))
            last = r["what"]
        return out

    def journal(self, c, t):
        self.cached(
            c, "journal", (self.d.version, c.w, c.h, self.scroll), 3, c.h - 3, lambda: self.draw_journal(c)
        )

    def draw_journal(self, c):
        lines_ = []
        last = ""
        w = c.w - 6
        for at, ic, col, title, text in self.story():
            if at[:10] != last:
                last = at[:10]
                lines_ += [None] * bool(lines_) + [(day(at), None)]
            for i, l in enumerate(wrap(text, w - 30) or [""]):
                lines_.append((at[11:16] if not i else "", ic if not i else " ", col, title if not i else "", l))
        room = c.h - 9
        self.scroll = max(0, min(self.scroll, len(lines_) - room))
        end = len(lines_) - self.scroll
        y = 4
        if not lines_:
            c.center(c.h // 2, "Записей пока нет", MUTED)
        seen = lines_[max(0, end - room) : end]
        if seen and (seen[0] is None or seen[0][1] is not None):
            # the day stays in sight
            seen[0] = next(l for l in lines_[max(0, end - room) :: -1] if l and l[1] is None)
        for i, l in enumerate(seen):
            if l is None:
                continue
            if l[1] is None:
                c.sweep(3, y + i, l[0], ARCH, 0, 40)
                c.put(4 + len(l[0]), y + i, "─" * (w - len(l[0]) - 1), lerp(BG, FAINT, 0.8))
                continue
            tm, ic, col, title, text = l
            c.put(4, y + i, tm, MUTED)
            c.put(11, y + i, ic, col, bold=True)
            c.put(14, y + i, title, col if ic not in "· " else DIM)
            c.put(30, y + i, text, TEXT if ic not in "· " else MUTED)
        if self.scroll:
            c.right(c.w - 3, 4, f"↓ ещё {self.scroll}", MUTED)
        c.put(3, c.h - 4, "Записи: " + os.path.join(fan.LOG, "log.jsonl"), MUTED)

    # ── keys and mouse ──
    def go(self, i):
        if i != self.tab:
            self.before, self.tab = self.tab, i
            self.tab_at = time.time()
            self.scroll = 0
            self.key_ = None

    def full(self):
        """Space: everything the fan has, and back."""
        if not self.d.on:
            self.d.begin()
        elif self.mode() == "max":
            back = (self.d.live or {}).get("before") or "auto"
            self.d.set(mode=back if back != "max" else "auto")
        else:
            self.d.set(mode="max")

    def by_hand(self, rpm):
        if self.d.on:
            self.d.set(mode="manual", rpm=rpm)

    def key(self, k):
        k = {"й": "q", "Й": "q", "Q": "q"}.get(k, k)
        tab = self.tab
        step = {"up": -1, "down": 1, "pgup": -10, "pgdn": 10}.get(k)
        side = {"left": -1, "right": 1}.get(k)
        if k not in ("drag", "drop"):
            self.d.error = ""
        if k in ("q", "ctrl-c"):
            self.quit = True
        elif k == "space":
            self.full()
        elif k in ("1", "2", "3", "4", "5"):
            self.go(int(k) - 1)
        elif k[:4] == "tab" + k[3:4] and k[3:4].isdigit():
            self.go(int(k[3]))
        elif k == "tab":
            self.go((tab + 1) % 5)
        elif k == "backtab":
            self.go((tab - 1) % 5)
        elif k == "drop":
            self.drag = None
            self.key_ = None
        elif k == "drag":
            if self.drag == "slide" and self.track:
                x, _, w = self.track
                self.by_hand(self.at_slider(self.mouse[0], x, w))
            elif self.drag and self.drag[:5] == "point" and self.plane:
                self.drag_point(int(self.drag[5:]), *self.mouse)
        elif k == "slide" and self.track:
            self.drag = k
            self.key("drag")
        elif k[:5] == "point":
            self.point = int(k[5:])
            self.drag = k
        elif k[:6] == "right:":
            if k[6:11] == "point":
                self.drop_point(int(k[11:]))
        elif k == "plane":
            X, Y, W, H = self.plane
            self.add_point(round(SPAN_T[0] + (self.mouse[0] - X) / (W - 1) * (SPAN_T[1] - SPAN_T[0])))
        elif k[:5] == "mode:":
            if self.d.on:
                self.d.set(mode=k[5:])
        elif k[:5] == "base:":
            self.d.set(curve=[list(p) for p in CURVES[k[5:]]])
            self.point = 0
        elif k[:4] == "view":
            v = int(k[4])
            self.view = 0 if v == self.view else v
        elif k[:4] == "span":
            self.span = int(k[4:])
        elif k[:3] == "row":
            self.row = int(k[3:])
        elif k[:4] in ("less", "more", "flip"):
            self.change(int(k[4:]), -1 if k[:4] == "less" else 1)
        elif k[:4] == "pick":
            i, q = map(int, k[4:].split(":"))
            self.change(i, 0, q)
        elif tab == 0 and side:
            m = list(MODES)
            if self.d.on:
                self.d.set(mode=m[max(0, min(len(m) - 1, m.index(self.mode()) + side))])
        elif tab == 0 and k in ("wheelup", "wheeldown") and self.hover == "slide" or tab == 0 and step:
            L = self.d.live
            if L:
                now = self.d.setting("rpm") if self.mode() == "manual" else L["target"] or L["rpm"]
                i = SPEEDS.index(nearest(now)) + (-1 if k in ("down", "pgdn", "wheeldown") else 1) * (
                    5 if k in ("pgup", "pgdn") else 1
                )
                self.by_hand(SPEEDS[max(0, min(len(SPEEDS) - 1, i))])
        elif tab == 0 and k in ("wheelup", "wheeldown"):
            self.span = max(0, min(2, self.span + (1 if k == "wheeldown" else -1)))
        elif tab == 2 and side:
            self.point = max(0, min(len(self.points()) - 1, self.point + side))
        elif tab == 2 and (step or k in ("+", "=", "-", "wheelup", "wheeldown")):
            p = [list(v) for v in self.points()]
            v, r = p[self.point]
            if k in ("+", "=", "-"):
                v += -1 if k == "-" else 1
            else:
                i = SPEEDS.index(nearest(r)) + (1 if k in ("up", "pgup", "wheelup") else -1) * (
                    5 if k[:2] == "pg" else 1
                )
                r = SPEEDS[max(0, min(len(SPEEDS) - 1, i))]
            self.move_point(p, self.point, v, r)
        elif tab == 2 and k == "insert":
            self.add_point()
        elif tab == 2 and k in ("delete", "backspace"):
            self.drop_point(self.point)
        elif tab == 2 and k == "enter":
            self.key("mode:curve")
        elif tab == 3 and step:
            self.row = (self.row + (step > 0) - (step < 0)) % len(OPTIONS)
        elif tab == 3 and (side or k == "enter"):
            self.change(self.row, side or 1)
        elif tab == 4 and step:
            self.scroll -= step * 2
        elif k in ("wheelup", "wheeldown"):
            self.key("up" if k == "wheelup" else "down") if tab in (3, 4) else None


KEYS = {
    "\x1b[A": "up",
    "\x1b[B": "down",
    "\x1b[C": "right",
    "\x1b[D": "left",
    "\x1bOA": "up",
    "\x1bOB": "down",
    "\x1bOC": "right",
    "\x1bOD": "left",
    "\x1b[5~": "pgup",
    "\x1b[6~": "pgdn",
    "\x1b[2~": "insert",
    "\x1b[3~": "delete",
    "\x1b[Z": "backtab",
    "\x1b[I": "focus",
    "\x1b[O": "blur",
    "\x7f": "backspace",
    " ": "space",
    "\t": "tab",
    "\r": "enter",
    "\n": "enter",
    "\x03": "ctrl-c",
}
TOKEN = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])|\x1b\[[0-?]*[ -/]*[@-~]|\x1bO.|\x1b|.", re.S)


def keys(text, app, hits):
    """Keys, and what lies under the mouse as if it were a key."""
    for m in TOKEN.finditer(text):
        if m.group(4):
            b, x, y = int(m.group(1)), int(m.group(2)) - 1, int(m.group(3)) - 1
            app.mouse = (x, y)
            app.hover = next(
                (k for hx, hy, w, h, k in reversed(hits) if hx <= x < hx + w and hy <= y < hy + h), None
            )
            if b in (64, 65):
                yield "wheelup" if b == 64 else "wheeldown"
            elif b == 0 and m.group(4) == "m":
                yield "drop"
            elif b == 32:
                yield "drag"
            elif b in (0, 2) and m.group(4) == "M":
                if app.hover:
                    yield app.hover.split("#")[0] if b == 0 else "right:" + app.hover
                elif b == 0 and app.plane:
                    X, Y, W, H = app.plane
                    if X <= x < X + W and Y <= y < Y + H:
                        yield "plane"
        elif m.group() in KEYS:
            yield KEYS[m.group()]
        elif len(m.group()) == 1 and m.group() != "\x1b":
            yield m.group()


SCREENS = os.environ.get("FP_SCREENS", "/sys/class/drm/card*-*/dpms")


def visible():
    """Nothing is drawn while the window is in the tray or the screen is off (lid closed): that would only warm the
    laptop."""
    if read(VISIBLE)[:1] == "0":
        return False
    on = [read(p).strip() for p in glob.glob(SCREENS)]
    return not on or "On" in on


ON, OFF = (
    "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1003h\x1b[?1006h\x1b[?1004h\x1b[2J",
    "\x1b[?1004l\x1b[?1006l\x1b[?1003l\x1b[?7h\x1b[?25h\x1b[?1049l",
)


def run():
    d = Data()
    app = App(d, "--quiet" not in sys.argv)
    old = termios.tcgetattr(0)
    size = lambda: tuple(os.get_terminal_size(1))
    c = Canvas(*size())
    front = seen = True
    look = due = drawn = 0

    def out(b):
        b = memoryview(b.encode())
        while b:
            b = b[os.write(1, b) :]

    signal.signal(signal.SIGHUP, lambda *a: sys.exit(0))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    try:
        tty.setcbreak(0)
        out(ON)
        d.start()
        while not app.quit:
            now = time.time()
            if now > look:
                seen = visible()
                look = now + 0.4
                d.want_tasks = d.want_tasks and seen
            if now >= due:
                if seen:
                    if (c.w, c.h) != size():
                        c = Canvas(*size())
                        app.key_ = None
                        app.cache.clear()
                        out("\x1b[2J")
                    try:
                        app.draw(c, now)
                    except Exception as e:
                        c.clear()
                        app.key_ = None
                        c.center(
                            c.h // 2 - 1,
                            cut(f"Не получилось нарисовать: {type(e).__name__}: {e}", c.w - 4),
                            BAD,
                        )
                        c.center(
                            c.h // 2 + 1,
                            cut("На кулер это не влияет. 1–5: другой раздел, Q: закрыть окно", c.w - 4),
                            DIM,
                        )
                    buf = [f"\x1b[{y + 1};{x + 1}H{r}" for y, x, r in c.changes()]
                    if buf:
                        out("\x1b[?2026h" + "".join(buf) + "\x1b[?2026l")
                moving = now - app.t0 < 1.4 or now - app.tab_at < 0.35
                drawn = now
                due = now + (
                    0.5
                    if not seen
                    else 1 / 20 if (moving or app.drag) and app.lively else 1 / app.fps if front else 1 / min(5, app.fps)
                )
            if select.select([0], [], [], max(0, due - time.time()))[0]:
                data = os.read(0, 8192)
                if not data:
                    break
                for k in keys(data.decode("utf-8", "replace"), app, list(c.hits)):
                    if k in ("focus", "blur"):
                        front = k == "focus"
                        app.hover = app.hover if front else None
                        app.mouse = app.mouse if front else (-1, -1)
                        app.drag = app.drag if front else None
                    else:
                        app.key(k)
                due = min(due, max(time.time(), drawn + 0.04)) if seen else due
    except (OSError, KeyboardInterrupt):
        pass  # the terminal is gone: the window was closed
    finally:
        d.close()
        try:
            out(OFF)
            termios.tcsetattr(0, termios.TCSADRAIN, old)
        except (OSError, termios.error):
            pass
        os._exit(0)


def pretended(now, seconds=43000, mode="quiet"):
    """A made-up half day for tests and pictures."""
    d = Data()
    temp, rpm = 46.0, 1500.0
    for i in range(seconds // 5):
        s = i * 5
        busy = s % 5400 > 4300 or s % 1700 > 1610
        load = (62 + 30 * math.sin(s / 90)) if busy else 7 + 5 * math.sin(s / 47) + 4 * math.sin(s / 11)
        temp += (41 + load * 0.36 - rpm / 700 - temp) * 0.06
        m = "auto" if s < seconds * 0.4 else mode
        goal = None if m == "auto" else nearest(along(CURVES.get(m, fan.OWN), temp))
        rpm += ((goal if goal is not None else 1700 + max(0, temp - 40) * 110) - rpm) * 0.3
        d.slow.append((now - seconds + s, round(temp, 1), nearest(rpm), goal, max(0, round(load)), m))
    d.fast = [p for p in d.slow if p[0] > now - 900]
    for i in range(300):
        v = [max(0, min(100, 30 + 25 * math.sin(i / (9 + 5 * k) + k) + 30 * (math.sin(i / 23 + 2 * k) > 0.6))) for k in range(4)]
        d.cores.append((now - 299 + i, v))
    return d


def example(now, **k):
    s = fan.settings(dict(mode=k.get("mode", "quiet"), rpm=3000))
    s.update(k.pop("settings", {}))
    return dict(
        dict(
            t=now, temp=52.4, rpm=1500, target=1500, mode="quiet", before="auto", asks=[], soft=52.0, floor=0, since=now - 900,
            asleep=None, wakes=0, wake_error="", trouble=None, hot=False, load=12,
            cores=[[18, 2295], [9, 1396], [14, 1797], [6, 1396]], gpu=dict(load=4, temp=49, mhz=300), cap=0, settings=s,
        ),
        **k,
    )


def offscreen(tab, w=135, h=38, live=None, t=None, d=None, **state):
    """One finished frame without a terminal (tests, pictures)."""
    t = t or time.time()
    d = d or pretended(t)
    d.live = live or example(t)
    d.on = d.known = True
    a = App(d, False)
    a.tab = a.before = tab
    c = Canvas(w, h)
    for k, v in state.items():
        setattr(a, k, v)
    a.draw(c, t)
    return c


def self_test():
    now = time.time()
    d = pretended(now)
    d.events = [
        dict(at=f"2026-12-{20 + i // 9:02d} {i % 24:02d}:10:00", what=w, mode="quiet", rpm=3000, temp=91, seconds=70, top=95, who="overdrive")
        for i, w in enumerate("start mode asleep asleep asleep hot cooled ask deaf still turns blind sees error stop".split() * 6)
    ]
    d.tasks = [(31.4, 14, "brave"), (6.2, 1, "kwin_wayland"), (0.4, 2, "a very long name of a program")]
    n = 0
    shot = lambda *a, **k: offscreen(*a, d=d, t=now, **k)
    part = next((a for a in sys.argv if re.fullmatch(r"\d/\d", a)), "0/1")
    i0, n0 = map(int, part.split("/"))
    sizes = (84, 24), (300, 90), (90, 28), (210, 58), (100, 30), (150, 41), (112, 33), (135, 38), (40, 10)
    for w, h in sizes[i0::n0]:
        for m in MODES:
            shot(0, w, h, example(now, mode=m, target=None if m == "auto" else 5700 if m == "max" else 2500), mouse=(12, 12))
            n += 1
        for k in (
            dict(rpm=0, target=0, temp=39.0), dict(asleep=14.2), dict(trouble="still", rpm=0), dict(trouble="blind", temp=None, soft=None, target=None),
            dict(floor=4200, target=4400, temp=81.0, cap=2300, wakes=12), dict(asks=[dict(who="overdrive", rpm=3500, left=8.0)]),
            dict(gpu=dict(load=None, temp=None, mhz=None), cores=[]), dict(temp=104.0, soft=99.0, rpm=5700, load=100),
        ):
            for tab in range(3):
                shot(tab, w, h, example(now, **k), view=n % 4, span=n % 3, mouse=(w // 2, h - 9))
                n += 1
        d.drive = dict(t=now, profile="Турбо", watts=24.5, volt=[1.31, 1.29], throttle="температура")
        for i in range(8):
            shot(1, w, h, example(now, cores=[[50, 3400]] * (i + 1), cap=i % 2 * 2300))
            shot(2, w, h, example(now, mode="curve", settings=dict(curve=[[30 + 9 * q, 700 * q] for q in range(max(2, i))])), point=i)
            shot(3, w, h, row=i % len(OPTIONS))
            shot(4, w, h, scroll=i * 7)
            n += 4
        d.drive = None
    empty = Data()
    for known in (False, True):
        for tab in range(5):
            a = App(empty, False)
            a.tab = tab
            empty.known = known
            a.draw(Canvas(135, 38), now)
            n += 1
    print(f"ok, {n} frames")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    elif "--text" in sys.argv:
        a = sys.argv[sys.argv.index("--text") + 1 :]
        print("\n".join("".join(r).rstrip() for r in offscreen(int(a[0]) - 1, *map(int, a[1:3])).ch))
    elif not sys.stdin.isatty():
        sys.exit("Нужен терминал. Окно открывает fan-pilot-app")
    else:
        run()
