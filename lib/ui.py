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
DEFAULTS = dict(animation=1, autostart=1, notify=1)

TABS = ("Кулер", "Процессор", "Кривая", "Настройки", "Журнал")
LOOK = dict(auto=IDLE, quiet=REST, cool=CHARGE, max=DRAIN, manual=LEVEL, curve=ARCH)
WARMTH, SPEEDY = pal("#ff9f43", "#6d7bff")  # temperature and fan on the charts; the load is CYAN
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
TITLE = {
    "F": ("███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "██║     ", "╚═╝     "),
    "A": (" █████╗ ", "██╔══██╗", "███████║", "██╔══██║", "██║  ██║", "╚═╝  ╚═╝"),
    "N": ("███╗   ██╗", "████╗  ██║", "██╔██╗ ██║", "██║╚██╗██║", "██║ ╚████║", "╚═╝  ╚═══╝"),
    "P": ("██████╗ ", "██╔══██╗", "██████╔╝", "██╔═══╝ ", "██║     ", "╚═╝     "),
    "I": ("██╗", "██║", "██║", "██║", "██║", "╚═╝"),
    "L": ("██╗     ", "██║     ", "██║     ", "██║     ", "███████╗", "╚══════╝"),
    "O": (" ██████╗ ", "██╔═══██╗", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "),
    "T": ("████████╗", "╚══██╔══╝", "   ██║   ", "   ██║   ", "   ██║   ", "   ╚═╝   "),
    " ": ("   ",) * 6,
}
# what a mode does, in the list: the first part alone where there is little room
ABOUT = dict(
    auto=("Управляет прошивка", " ноутбука"),
    quiet=("Минимальный шум", " при небольшой нагрузке"),
    cool=("Низкая температура", " при повышенной скорости"),
    max=("Полная скорость", " независимо от температуры"),
    manual=("Постоянная скорость", " с защитой от перегрева"),
    curve=("Скорость по точкам", " из раздела «Кривая»"),
)
# Palm Monitor, earlier Overdrive, says here what it does to the processor; the words are for a version that sends only keys
OTHERS = os.environ.get("FP_OTHERS", "/run")
MONITORS = (("Palm Monitor", OTHERS + "/palm-monitor/state.json"), ("Overdrive", OTHERS + "/overdrive/state.json"))
PROFILES = dict(quiet="Тихий", stock="Стандартный", beast="Производительный", custom="Пользовательский")
REASONS = dict(brake="Аварийное снижение частоты", power="Заводской лимит мощности")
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
        found = None
        for name, path in MONITORS:
            try:
                with open(path) as f:
                    o = json.load(f)
                if found is None and abs(time.time() - o["t"]) < 5:
                    found = dict(o, who=name)
            except (OSError, ValueError, KeyError, TypeError):
                pass
        self.drive = found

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

    def say(self, text, seconds=4):
        self.toast = (text, time.time(), seconds)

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
                self.error = str(r.get("error", "Изменение не принято"))
                for k in todo:
                    self.mine.pop(k, None)
            time.sleep(0.1)

    def begin(self):
        """Starts the service; the desktop asks for the password if one is needed."""
        self.say("Запуск службы…", 6)

        def go():
            r = subprocess.run(
                ["systemctl", "start", "fan-pilot"], capture_output=True, text=True, stdin=subprocess.DEVNULL
            )
            if r.returncode:
                why = r.stderr.strip().split("\n")[-1][-150:]
                self.error = "Не удалось запустить службу" + (f": {why}" if why else "")

        threading.Thread(target=go, daemon=True).start()

    def close(self):
        self.closing = True
        self.push.set()


# ── settings: key, name, allowed values, how to show one of them (None: on or off), explanation ──
GROUPS = (
    (
        "Управление кулером",
        (
            (
                "pace",
                "Реакция на нагрев",
                (0, 1, 2),
                lambda v: ("быстрая", "умеренная", "плавная")[v],
                "Быстрая лучше охлаждает, плавная реже меняет уровень шума.",
            ),
            (
                "guard",
                "Порог защиты от перегрева",
                tuple(range(65, 81)),
                lambda v: f"{v} °C",
                "С этой температуры скорость растёт в любом режиме, кроме автоматического.",
            ),
            (
                "keep",
                "Сохранять режим после перезагрузки",
                (0, 1),
                None,
                "Если выключено, после загрузки включается автоматический режим.",
            ),
        ),
    ),
    (
        "Фоновая работа",
        (
            (
                "autostart",
                "Значок в трее при входе в систему",
                (0, 1),
                None,
                "Показывает температуру процессора. На управление кулером не влияет.",
            ),
            (
                "notify",
                "Уведомления",
                (0, 1),
                None,
                "Перегрев, остановка кулера и потеря связи с контроллером. Без звука.",
            ),
        ),
    ),
    (
        "Внешний вид",
        (
            (
                "animation",
                "Анимация",
                (0, 1),
                None,
                f"Плавные переходы и вращение кулера, замедленное в {SLOWER} раз.",
            ),
        ),
    ),
)
OPTIONS = [o for _, g in GROUPS for o in g]
SPANS = ((600, "10 мин"), (3600, "1 ч"), (12 * 3600, "12 ч"))
# one chart at a time: name, column of a point, unit, smallest padding, colour
VIEWS = (
    None,
    ("Температура", 1, "°C", 2, WARMTH),
    ("Нагрузка", 4, "%", 4, CYAN),
    ("Скорость кулера", 2, "об/мин", 100, SPEEDY),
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
        self.flow = 0  # how far the gradients have moved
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
            c.center(c.h // 2, "Увеличьте размер окна", DIM)
            self.key_ = None
            return
        if t - self.t0 < 1.35 and self.lively:
            self.splash(c, t, t - self.t0)
            self.key_ = None
            self.tab_at = t
            return
        fresh = min(1, (t - self.tab_at) / 0.28) if self.lively else 1
        self.flow = int(t * 3) / 3 * 0.05 if self.lively else 0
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
                sky(c, t, 3, c.h - 2, self.ramp(), self.tab > 2 or not L)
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
        rows = ["".join(TITLE[g][i] for g in "FAN PILOT") for i in range(6)]
        w = len(rows[0])
        x = (c.w - w) // 2
        y = c.h // 2 - 5
        edge = ease(age / 0.75) * (w + 14)
        out = 1 - ease((age - 1.1) / 0.25)
        for i, r in enumerate(rows):
            for j, ch in enumerate(r):
                if ch != " " and j < edge:
                    q = ARCH(j / w * 0.85 + i * 0.035 - age * 0.12)
                    c.put(
                        x + j,
                        y + i,
                        ch,
                        lerp(BG, lerp(WHITE, q if ch == "█" else lerp(BG, q, 0.42), (edge - j) / 14), out),
                    )
        c.sweep((c.w - 9) // 2, y + 7, "by Cactus", ARCH, 0.45, 33, False, ease((age - 0.35) / 0.5) * out * 0.9)
        sky(c, t, 0, c.h, k=out)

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
        c.sweep(9, 1, "FAN PILOT", ARCH, self.flow, 50)
        x = c.w - 3 - sum(len(n) + 4 for n in TABS) + 4
        if L and L["temp"] is not None and self.tab:
            c.put(20, 1, f"{L['temp']:.0f} °C", heat(L["temp"]), bold=True)
            text = f"{num(L['rpm'])} об/мин"
            if 27 + len(text) + 3 < x:
                c.put(27, 1, text, DIM)
        spot = []
        for i in range(c.w - 6):
            c.put(3 + i, 2, "─", lerp(BG, ARCH(i / c.w - self.flow * 0.4), 0.30))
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
            c.put(i, 2, "━", ARCH(i / c.w - self.flow * 0.4), bold=True)

    def footer(self, c, t):
        """What Space does on the left, the other keys in the middle, the service on the right."""
        y = c.h - 2
        on = self.d.on
        full = self.mode() == "max"
        hov = self.hover == "space"
        texts = ["▶ Запустить службу"] if not on else ["◂ Вернуть прежний режим", "◂ Прежний режим"] if full else ["▲ Включить максимум", "▲ Максимум"]
        col = (REST if full else DRAIN).main if on else GOOD
        note = "● Служба активна" if on else "○ Служба не запущена"
        keys = {
            0: [("↑↓", "режим"), ("←→", "скорость")] if on else [],
            1: [],
            2: [("←→", "точка"), ("↑↓", "скорость"), ("+ −", "температура"), ("Ins Del", "число точек")] if on else [],
            3: [("↑↓", "выбор"), ("←→", "изменить")],
            4: [("↑↓", "прокрутка")],
        }[self.tab] + [("Tab", "раздел"), ("Q", "закрыть")]
        room = c.w - 3 - len(note) - 3
        wide = lambda: sum(len(k) + len(v) + 4 for k, v in keys) - 3
        # the long name of the button only where it pushes nothing out
        text = next((v for v in texts if 15 + len(v) + wide() <= room), texts[-1])
        x = c.badge(3, y, text, WHITE if hov else col, lerp(BG, col, 0.50 if hov else 0.24))
        c.hit(3, y - 1, x - 3, "space", 3)
        c.put(x + 1, y, "Пробел", DIM)
        x += 7
        if self.d.error:
            c.right(c.w - 3, y, cut("● " + self.d.error, c.w - x - 6), BAD)
            return
        while keys and x + 3 + wide() > room:
            keys.pop(-2 if len(keys) > 1 else 0)
        x = max(x + 3, (c.w - wide()) // 2) if (c.w + wide()) // 2 <= room else room - wide()
        for k, v in keys:
            act = {"Tab": "tab#hint", "Q": "q#hint"}.get(k)
            hot = act and self.hover == act
            c.put(x, y, k, WHITE if hot else TEXT)
            c.put(x + len(k) + 1, y, v, TEXT if hot else DIM)
            if act:
                c.hit(x - 1, y, len(k) + len(v) + 3, act)
            x += len(k) + len(v) + 4
        c.right(c.w - 3, y, note, DIM)
        c.put(c.w - 3 - len(note), y, note[0], GOOD if on else MUTED)

    def toast(self, c, t):
        if not self.d.toast:
            return
        text, at, sec = self.d.toast
        age = t - at
        if age > sec:
            self.d.toast = None
            return
        k = min(1, ease(age / 0.25), ease((sec - age) / 0.3)) if self.lively else 1
        text = cut(f"  ◂  {text}  ▸  ", c.w - 8)
        x = (c.w - len(text)) // 2
        for i, ch in enumerate(text):
            tint = lerp(BG, ARCH(i / len(text) * 0.6), 0.55 * k)
            c.put(x + i, c.h - 4, ch, lerp(tint, WHITE, k), tint, True)

    def nobody(self, c):
        y = c.h // 2 - 2
        if not self.d.known:
            c.center(y, "Подключение к службе…", DIM)
            return
        c.center(y, "Служба не запущена", WHITE, bold=True)
        c.center(y + 2, "Кулером управляет прошивка ноутбука.", TEXT)
        c.center(y + 3, "Чтобы запустить службу Fan Pilot, нажмите пробел.", DIM)

    # ── screen 1: the fan ──
    def chart(self, c):
        """The height of the chart at the bottom of the first two screens."""
        return 0 if c.h < 33 else min(max(7, c.h - 28), 12 + (c.h - 40) // 2)

    def home(self, c, t):
        L = self.d.live
        low = c.h - 3
        chart = self.chart(c)
        body = low - 4 - (chart + 1 if chart else 0)
        h = min(body, 27, (c.w - 50) // 2)
        self.art = (3, 4 + (body - h) // 2, h)
        x = 3 + 2 * h + 4
        w = c.w - 3 - x
        # what there is room for besides the bare minimum, the most useful first
        spare = body - 14
        got = set()
        for rows, what in (1, "slider"), (2, "facts"), (1, "head"), (1, "labels"), (1, "speed"), (1, "details"), (5, "loose"), (1, "big"):
            if spare >= rows and (what != "labels" or "facts" in got) and (what != "details" or "labels" in got):
                spare -= rows
                got.add(what)
        y = 4 + spare // 2
        c.heading(x, y, w, "Скорость кулера", "управление: " + ("прошивка" if L["target"] is None else "Fan Pilot"))
        y += 1 + ("speed" in got)
        self.home_speed(c, t, x, y, w, L)
        y += 4 + ("slider" in got) + ("big" in got)
        self.home_slider(c, t, x, y, w, L)
        y += 2 + ("head" in got)
        c.heading(x, y, w, "Режим работы", "с " + time.strftime("%H:%M", time.localtime(L["since"])))
        self.home_modes(c, t, x, y + 1, w, 1 + ("loose" in got), L)
        if "facts" in got:
            self.home_facts(c, x, y + 1 + (12 if "loose" in got else 7), w, 1 + ("labels" in got) + ("details" in got), L)
        if chart:
            self.history(c, t, low, chart)

    def home_speed(self, c, t, x, y, w, L):
        end = x + w
        x = big(c, x, y, str(L["rpm"]), self.ramp(), self.flow) + 2
        w = end - x
        c.put(x, y, "об/мин", WHITE, bold=True)
        goal = L["target"]
        if goal is not None:
            c.put(x, y + 1, cut(f"{'задано' if w > 14 else 'цель'} {num(goal)}", w), TEXT if abs(goal - L["rpm"]) > 150 else DIM)
        text, col = self.words(L)
        if w < 28:
            return  # it stands in the last line instead
        for i, l in enumerate(wrap("● " + text, w - 2)[:2]):
            c.put(x + 2 * bool(i), y + 2 + i, l, TEXT if col is GOOD else col)
        c.put(x, y + 2, "●", col)

    def trouble(self, L):
        """What keeps the fan or the processor from doing what it should, the most important thing only; None: nothing."""
        m = self.mode()
        goal = L["target"]
        if L["trouble"] == "still":
            return "Кулер не вращается. Проверьте, нет ли препятствия.", BAD
        if L["trouble"] == "blind":
            return "Нет данных о температуре. До восстановления датчика управляет прошивка.", BAD
        if L["asleep"] is not None and L["asleep"] > 3:
            return f"Контроллер не отвечает {lasted(L['asleep'])}. Выполняется восстановление связи.", WARN
        least = fan.SPEED[fan.step(L["floor"])]  # the fan has steps: the next one that is fast enough
        if goal is not None and L["floor"] and goal <= least and m != "max":
            return f"Защита от перегрева: от {num(least)} об/мин", WARN
        if L["cap"]:
            return f"Частота снижена из-за нагрева: {dec(L['cap'] / 1000)} ГГц", WARN
        if L["asks"]:
            a = max(L["asks"], key=lambda a: a["rpm"])
            return f"Запрос {cut(fan.program(a['who']), 16)}: от {num(a['rpm'])} об/мин", CYAN

    def words(self, L):
        """The state of things in one line."""
        temp = L["temp"]
        if self.trouble(L):
            return self.trouble(L)
        if temp is None:
            return "Нет данных о температуре", MUTED
        if temp >= 80:
            return "Высокая температура процессора", BAD
        return ("Повышенная температура процессора", WARN) if temp >= 62 else ("Температура в норме", GOOD)

    def home_modes(self, c, t, x, y, w, step, L):
        """One under the other as in the menu of Arch Update: what it is called, what it does, which speeds it uses."""
        m = self.mode()
        own = self.points()
        range_ = lambda a, b: f"{num(a)}–{num(b)} об/мин" if a != b else f"{num(a)} об/мин"
        speeds = dict(
            {k: range_(p[0][1], p[-1][1]) for k, p in CURVES.items()},
            auto="",
            max=range_(TOP, TOP),
            manual=range_(*[self.d.setting("rpm") or 0] * 2),
            curve=range_(own[0][1], own[-1][1]),
        )
        for i, (k, name) in enumerate(MODES.items()):
            on, hov = k == m, self.hover == "mode:" + k
            r = y + i * step
            if on:
                c.band(x, r, w, lambda j: lerp(BG, ARCH(j / w * 0.6 - self.flow), 0.5), ARCH(-self.flow))
                c.put(x + 2, r, "▸", WHITE, bold=True)
            c.put(x + 4, r, name, WHITE if on or hov else TEXT, bold=on)
            short, more = ABOUT[k]
            room = w - 21 - (len(speeds[k]) + 2 if w > 56 else 0)
            c.put(x + 20, r, short + more if len(short + more) <= room else cut(short, w - 20), TEXT if on else DIM)
            if w > 56:
                c.right(x + w, r, speeds[k], TEXT if on else MUTED)
            c.hit(x, r, w, "mode:" + k, step)

    def home_slider(self, c, t, x, y, w, L):
        """The whole range of the fan. Lit: the real speed; the bright mark: what is wanted. Taking the mark means: by hand."""
        own = self.mode() == "manual"
        want = self.d.setting("rpm") if own else L["target"]
        at = lambda rpm: x + round(rpm / TOP * (w - 1))
        ramp = self.ramp()
        c.bar(x, y, w, L["rpm"] / TOP, lambda i: ramp(i / 90 - self.flow))
        low = L["floor"] if L["target"] is not None else 0
        for i in range(x, x + w):
            r = (i - x) / (w - 1) * TOP
            if c.ch[y][i] == " ":
                if r <= low and low:
                    c.put(i, y, " ", bg=lerp(BG, BAD, 0.30))
                elif 4450 < r < 5550:
                    c.put(i, y, "╱", FAINT, TRACK)  # the fan has no speeds here
        hov = self.hover == "slide" or self.drag == "slide"
        left, text = 0, ""
        if want is not None:
            i = at(want)
            c.put(i, y, "█", WHITE if own or hov else lerp(DIM, WHITE, 0.4))
            text = num(want)
            left = max(x, min(x + w - len(text), i - len(text) // 2))
            c.put(left, y + 1, text, WHITE if own or hov else TEXT, bold=own)
        for text_, spot in (("0", x), (num(TOP), x + w - len(num(TOP)))):
            if not text or spot + len(text_) + 1 < left or spot > left + len(text) + 1:
                c.put(spot, y + 1, text_, MUTED)
        if hov and self.hover == "slide" and not self.drag:
            c.put(at(self.at_slider(self.mouse[0], x, w)), y, "█", lerp(ramp.main, WHITE, 0.3))
        c.hit(x, y, w, "slide", 2)
        self.track = (x, y, w)

    def at_slider(self, mx, x, w):
        return nearest(max(0, min(1, (mx - x) / (w - 1))) * TOP)

    def home_facts(self, c, x, y, w, rows, L):
        """The processor in figures; a click shows more of the same."""
        temp = L["temp"]
        g = L["gpu"]
        ghz = max((m or 0 for _, m in L["cores"]), default=0) / 1000
        top = max((p[1] for p in self.d.fast[-600:]), default=temp)
        facts = [
            ("Процессор", "—" if temp is None else f"{temp:.0f} °C", heat(temp or 0), "view1",
             () if top is None else (f"до {top:.0f} °C за 10 мин", f"до {top:.0f} °C")),
            ("Нагрузка", f"{L['load']} %", WHITE, "view2", (f"ядер: {len(L['cores'])}",) if L["cores"] else ()),
            ("Частота", f"{dec(ghz)} ГГц" if ghz else "—", WARN if L["cap"] else WHITE, "tab1",
             ("снижена из-за нагрева", "снижена") if L["cap"] else ("без ограничений", "")),
            ("Графика", "—" if g.get("temp") is None else f"{g['temp']:.0f} °C", heat(g.get("temp") or 0), "tab1",
             () if g.get("load") is None else (f"загрузка {g['load']:.0f} %", f"{g['load']:.0f} %")),
        ]
        if self.trouble(L) and w < 60:  # there is no room for it next to the big number
            said, col = self.trouble(L)
            said = said if rows > 1 or len(said) + 2 <= w else said.split(". ")[0]
            for i, l in enumerate(wrap("● " + said, w - 2 * (rows > 1))[:rows]):
                c.put(x + 2 * bool(i), y + i, l, col)
            return
        if rows == 1:
            for name, value, col, key, _ in facts:
                n = len(name) + len(value) + 1
                if n > w:
                    break
                c.put(x, y, name, TEXT if self.hover == key + "#" + name else DIM)
                c.put(x + len(name) + 1, y, value, col, bold=True)
                c.hit(x, y, n, key + "#" + name)
                x += n + 3
                w -= n + 3
            return
        n = 4 if w >= 56 else 3
        for i, (name, value, col, key, more) in enumerate(facts[:n]):
            q = x + i * (w + 3) // n
            cw = (w + 3) // n - 3
            hov = self.hover == key + "#" + name
            c.put(q, y, name, TEXT if hov or key == f"view{self.view}" else DIM)
            c.put(q, y + 1, value, col, bold=True)
            if rows > 2:
                c.put(q, y + 2, next((m for m in more if len(m) <= cw), ""), MUTED)
            c.hit(q, y, cw, key + "#" + name, rows)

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
        want = self.d.setting("rpm") if self.mode() == "manual" and L["target"] is not None else L["target"]
        f.scale(c, x, y, self.speed / TOP, self.ramp(), None if want is None else max(want, L["target"]) / TOP, k)
        hub = lerp(BG, PANEL2, k)
        f.draw(c, x, y, self.turn, col, hub, k)
        mid = y + h // 2
        text = "—" if temp is None else f"{temp:.0f} °C"
        c.center(mid - (h > 15), text, lerp(BG, WHITE, k), x, 2 * h, bold=True, bg=hub)
        if h > 15:
            word = "" if temp is None else "высокая" if temp >= 80 else "повышена" if temp >= 62 else "норма"
            c.center(mid + 1, word, lerp(BG, col, k), x, 2 * h, bg=hub)
        # the opening of the dial
        c.center(y + h - 1, f"{L['rpm'] / TOP * 100:.0f} %", lerp(BG, TEXT, k), x, 2 * h)

    # ── the chart of the last hours ──
    def strip(self, c, x, y, w, h):
        c.sweep(x, y, "ИСТОРИЯ", ARCH, 0, 60)
        end = x + w
        for i, (_, n) in reversed(list(enumerate(SPANS))):
            key = f"span{i}"
            c.right(end, y, n, WHITE if i == self.span else TEXT if self.hover == key else MUTED, bold=i == self.span)
            c.hit(end - len(n) - 1, y, len(n) + 2, key)
            end -= len(n) + 3
        px = x + 10
        names = [("Все", WHITE)] + [(f"{n}, {'%' if u == 'об/мин' and not self.view else u}", col) for n, _, u, _, col in VIEWS[1:]]
        if w < 100:
            names = [(n.split(",")[0].split()[0], col) for n, col in names]
        for i, (n, col) in enumerate(names):
            key = f"view{i}"
            on = i == self.view
            if i:
                c.put(px, y, "━━", col if on or not self.view else lerp(BG, col, 0.4))
            left = px + 3 * bool(i)
            c.put(left, y, n, WHITE if on else TEXT if self.hover == key else DIM if not self.view else MUTED, bold=on)
            c.hit(px, y, left - px + len(n) + 1, key)
            px = left + len(n) + 3
        c.put(px - 1, y, "─" * (end - px + 1), FAINT)
        now = time.time()
        all_ = self.d.fast if self.span == 0 else self.d.slow
        x0 = now - SPANS[self.span][0]
        pts = all_[bisect.bisect_left(all_, (x0,)) :]
        X, W, Y, H = x + 6, w - 13, y + 1, h - 2
        if len(pts) < 3:
            c.center(y + h // 2, "Сбор данных для графика…", MUTED)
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
            show = num if col_ == 2 else lambda v: f"{v:.0f}"
            marks = [(vals[-1], show(vals[-1]) + (f" {unit}" if col_ != 2 else ""), color)]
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
        """The popup next to the mouse; body: (name, value, colour of the value)."""
        side = max(len(a) for a, *_ in body) + 2
        w = max(len(head) + 6, side + max(len(b) for _, b, _ in body) + 4)
        h = len(body) + 2
        x = mx + 2 if mx + 2 + w < c.w - 2 else mx - w - 1
        y = max(3, min(my - 1, c.h - 3 - h))
        c.window(x, y, w, h, head, lerp(PANEL, col, 0.6), WHITE)
        for r, (a, b, tone) in enumerate(body):
            c.put(x + 2, y + 1 + r, a, DIM)
            c.put(x + 2 + side, y + 1 + r, b, tone)

    def tip(self, c):
        """The values under the mouse: the fan, or a moment on a chart."""
        mx, my = self.mouse
        L = self.d.live
        if self.drag:
            return
        if self.art and L:
            x, y, h = self.art
            if math.hypot(mx + 0.5 - x - h, 2 * (my + 0.5 - y) - h) < h:
                temp = L["temp"]
                body = [
                    ("Скорость", f"{num(L['rpm'])} об/мин, {L['rpm'] / TOP * 100:.0f} % от максимальной", WHITE),
                    ("Задано", "управляет прошивка" if L["target"] is None else f"{num(L['target'])} об/мин, белая метка", TEXT),
                    ("Цвет", "температура процессора" + ("" if temp is None else f", {temp:.0f} °C"), heat(temp or 0)),
                    ("Вращение", f"замедлено в {SLOWER} раз", TEXT),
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
        goal = "" if p[3] is None else f", задано {num(p[3])}"
        body = [
            ("Температура", f"{p[1]:.0f} °C", WARMTH),
            ("Нагрузка", f"{p[4]} %", CYAN),
            ("Кулер", f"{num(p[2])} об/мин{goal}", SPEEDY),
            ("Режим", MODES.get(p[5], "—"), TEXT),
        ]
        for r in range(H):
            if c.ch[Y + r][mx] in " ▀┈":
                c.put(mx, Y + r, "│", MUTED)
        self.plate(c, mx, my, time.strftime("%H:%M:%S", time.localtime(p[0])), body)

    # ── screen 2: the processor ──
    def processor(self, c, t):
        L = self.d.live
        low = c.h - 3
        chart = self.chart(c)
        if chart:
            self.history(c, t, low, chart)
            low -= chart + 1
        w = max(36, min(54, c.w * 36 // 100))
        self.climate(c, 3, 4, w, low, L)
        x = 3 + w + 4
        self.cores(c, t, x, 4, c.w - 3 - x, low, L)

    def climate(self, c, x, y, w, low, L):
        """The left side: how warm it is, the graphics, what another program does to the processor, the last ten minutes."""
        temp = L["temp"]
        g = L["gpu"]
        o = self.d.drive
        recent = self.d.fast[-600:]
        top = max((p[1] for p in recent), default=temp or 0)

        def degrees(y):
            q = big(c, x, y, "0" if temp is None else f"{temp:.0f}", Ramp(*self.hexes(temp or 0)), 0) + 2
            c.put(q, y, "°C", WHITE, bold=True)
            state = "нет данных" if temp is None else "высокая" if temp >= 80 else "повышенная" if temp >= 62 else "в норме"
            c.put(q, y + 1, state, heat(temp or 0) if temp is not None else BAD)
            c.put(q, y + 2, f"максимум за 10 мин: {top:.0f} °C" if w - (q - x) > 24 else f"до {top:.0f} °C", DIM)

        def graphics(y):
            c.heading(x, y, w, "Графика")
            px = x
            for text, col in (
                (g.get("temp") is not None and f"{g['temp']:.0f} °C", heat(g.get("temp") or 0)),
                (g.get("load") is not None and f"загрузка {g['load']:.0f} %", TEXT),
                (g.get("mhz") is not None and f"{g['mhz']:.0f} МГц", DIM),
            ):
                if text:
                    c.put(px, y + 1, text, col, bold=px == x)
                    px += len(text) + 3
            if px == x:
                c.put(x, y + 1, "нет данных", MUTED)

        def minutes(y):
            n = min(10, (w - 14) // 3)
            c.heading(x, y, w - 2 * n - 5, "За 10 минут")
            for i, name in enumerate(("мин.", "средн.", "макс.")):
                c.right(x + w - (2 - i) * n, y, name, MUTED)
            for i, (name, k, unit) in enumerate((("Температура", 1, " °C"), ("Нагрузка", 4, " %"), ("Кулер, об/мин", 2, ""))):
                v = [p[k] for p in recent]
                c.put(x, y + 1 + i, name, DIM)
                for j, q in enumerate((min(v), sum(v) / len(v), max(v))):
                    c.right(x + w - (2 - j) * n, y + 1 + i, num(round(q, -1) if k == 2 else q) + unit, TEXT)

        def lines(y, rows, col=WARN):
            for i, l in enumerate(rows):
                c.put(x, y + i, l, col)

        # what there is to show, the most important first
        parts = [(1, lambda y: c.heading(x, y, w, "Температура", "процессор")), (4, degrees), (2, lambda y: self.gauge(c, x, y, w, temp or 0, top))]
        if L["cap"]:
            slow = wrap(f"Частота снижена до {dec(L['cap'] / 1000)} ГГц из-за нагрева. Увеличьте скорость кулера.", w)
            parts.append((len(slow), lambda y: lines(y, slow)))
        parts.append((2, graphics))
        if o:
            words = lambda key, names, k: o[key] if isinstance(o.get(key), str) else names.get(k, k) if isinstance(k, str) else ""
            volt = [v for v in o.get("volt") or [] if isinstance(v, (int, float))]  # one for each pair of cores
            now = [
                words("title", PROFILES, o.get("held") or o.get("profile")),
                f"{dec(o['watts'])} Вт" if isinstance(o.get("watts"), (int, float)) else "",
                f"{dec(max(volt), 2)} В" if volt else "",
            ]
            note = words("note", REASONS, o.get("throttle"))

            def profile(y):
                c.heading(x, y, w, "Профиль процессора", o["who"])
                c.put(x, y + 1, cut("   ".join(filter(None, now)), w), TEXT)
                lines(y + 2, [cut(note, w)] if note else [])

            parts.append((2 + bool(note), profile))
        while sum(n for n, _ in parts) > low - y:
            parts.pop()
        spare = low - y - sum(n for n, _ in parts)
        if len(recent) > 2 and spare >= 4 + len(parts) - 1:  # only if it leaves free rows between the others
            parts.append((4, minutes))
            spare -= 4
        for i, (n, draw) in enumerate(parts):
            y += i > 1 and spare >= i - 1 or i == 1 and spare >= len(parts) - 1
            draw(y)
            y += n

    def cores(self, c, t, x, y, w, low, L):
        """The right side: every core with its last five minutes, and the programs that keep them busy."""
        cores = L["cores"]
        airy = low - y >= 18
        c.heading(x, y, w, "Ядра", f"общая нагрузка {L['load']} %")
        y += 1 + airy
        n = len(cores) or 1
        cols = 2 if n <= 4 else 4
        rows = -(-n // cols)
        cw = (w + 3) // cols - 3
        h = max(3, min(9, (low - y - 6) // rows))  # with the free row below it
        now = time.time() if abs(time.time() - t) > 5 else t
        end = self.d.cores[-1][0] if self.d.cores else now
        for i, (load, mhz) in enumerate(cores):
            px, py = x + i % cols * (cw + 3), y + i // cols * h
            if py + h > low:
                break
            col = CORE[i % len(CORE)]
            name = f"Ядро {i + 1}" if cw > 24 else f"{i + 1}"
            c.put(px, py, name, DIM)
            c.put(px + len(name) + 2, py, f"{load} %", WHITE, bold=True)
            c.right(px + cw, py, "—" if not mhz else f"{dec(mhz / 1000)} ГГц", TEXT if cw > 24 else DIM)
            c.line(px, py + 1, cw, load / 100, col)
            if h > 3:
                pts = bins([(a, v[i]) for a, v in self.d.cores if i < len(v)], end - 300, end, cw * 2)
                under(c, px, py + 2, cw, h - 3, pts, col, 0, 100, end - 300, end, 0.35)
                plot(c, px, py + 2, cw, h - 3, [(pts, lerp(BG, col, 0.8))], 0, 100, end - 300, end)
        y += rows * h
        if y + 1 >= low:
            return
        c.heading(x, y, w, "Процессы", "доля процессора")
        tasks = self.d.tasks
        if tasks is None:
            c.put(x, y + 1, "Сбор данных…", MUTED)
        for i, (share, count, name) in enumerate((tasks or [])[: low - y - 1]):
            if share < 0.05:
                break
            r = y + 1 + i
            side = min(27, w // 2)
            c.put(x, r, cut(name, side - 7) + (f" ×{count}" if count > 1 else ""), TEXT if i < 3 else DIM)
            c.line(x + side, r, w - side - 9, share / 100, WARMTH if share > 25 else CYAN)
            c.right(x + w, r, f"{dec(share)} %", WHITE if i < 3 else DIM)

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
        """30 to 100 degrees. The bright mark is the hottest moment; from the red part on the protection works."""
        part = lambda v: max(0, min(1, (v - 30) / 70))
        g = self.d.setting("guard") or 75
        c.bar(x, y, w, part(temp), lambda i: heat(30 + 70 * i / (w - 1)))
        for i in range(w):
            if c.ch[y][x + i] == " " and i / w >= part(g):
                c.put(x + i, y, " ", bg=lerp(BG, BAD, 0.30))
        c.put(x + round(part(top) * (w - 1)), y, "▌", WHITE)
        for v, text in ((30, "30"), (g, f"{g} защита"), (100, "100")):
            c.put(min(x + round(part(v) * (w - 1)), x + w - len(text)), y + 1, text, MUTED)

    # ── screen 3: the curve ──
    def points(self):
        return self.d.setting("curve") or [list(p) for p in fan.OWN]

    def curve(self, c, t):
        L = self.d.live
        low = c.h - 3
        on = self.mode() == "curve"
        pts = self.points()
        n = self.point = max(0, min(len(pts) - 1, self.point))
        side = 30 if c.w >= 108 else 0
        airy = c.h >= 28
        X, Y = 10, 7 + airy
        W, H = c.w - 3 - X - side, low - Y - 1
        # head: is it in use, and where to begin
        c.heading(3, 4, c.w - 6, "Кривая скорости", "скорость кулера по температуре процессора")
        y = 5 + airy
        q = 3
        hov = self.hover == "mode:curve"
        if on:
            q = c.badge(q, y, "Используется", GOOD) + 2
        else:
            q = c.badge(q, y, "▶ Включить", WHITE if hov else GOOD, lerp(BG, GOOD, 0.5 if hov else 0.24))
            c.hit(3, y, q - 3, "mode:curve")
            q += 2
        c.put(q, y, "Шаблон:", DIM)
        q += 9
        for k in ("quiet", "cool"):
            hov = self.hover == "base:" + k
            e = c.badge(q, y, MODES[k], WHITE if hov else LOOK[k].main, lerp(BG, LOOK[k].main, 0.4 if hov else 0.18))
            c.hit(q, y, e - q, "base:" + k)
            q = e + 1
        v, r = pts[n]
        if not side:
            text = f"Точка {n + 1} из {len(pts)}: {v} °C, {num(r)} об/мин"
            c.right(c.w - 3, y, text, WHITE)
        t0, t1 = SPAN_T
        px = lambda v: X + (v - t0) / (t1 - t0) * (W - 1)
        py = lambda r: Y + (1 - r / TOP) * (H - 1)
        # below this line nobody gets
        g = self.d.setting("guard") or 75
        rise = [floor(g + q / 8, g) for q in range((t1 - g) * 8 + 1)]
        for j in range(H):
            edges = []  # where it begins, in columns, on six lines inside of this row
            for f in range(6):
                r = TOP * (1 - (j + (f + 0.5) / 6 - 0.5) / (H - 1))
                edges.append(px(g + bisect.bisect_left(rise, r) / 8) + 0.5 - X)
            for i in range(max(0, int(min(edges))), W):
                if i >= max(edges):
                    c.bg[Y + j][X + i] = lerp(BG, BAD, 0.16)
                    continue
                part = lambda k, e: min(1, max(0, (i + 0.5 * (k & 1) + 0.5 - e) * 2))
                q = [sum(part(k, e) for e in edges[k // 2 * 3 : k // 2 * 3 + 3]) / 3 for k in range(4)]
                ch, a, b = quarters(q)
                c.put(X + i, Y + j, ch, lerp(BG, BAD, 0.16 * a), lerp(BG, BAD, 0.16 * b))
        for r in range(0, 6000, 1000):
            j = round(py(r))
            c.right(X - 1, j, num(r), MUTED)
            for i in range(W):
                if c.ch[j][X + i] == " ":
                    c.put(X + i, j, "┈", lerp(BG, FAINT, 0.55))
        for v in range(t0, t1 + 1, 10 if W > 60 else 20):
            i = round(px(v))
            c.put(min(i, X + W - 2) - 1, Y + H, f"{v}", MUTED)
        c.put(X + W - 2, Y + H, "°C", MUTED)
        c.right(X - 1, Y, "об/мин", MUTED)
        # how the firmware does it: what has been seen in the automatic mode
        seen = {}
        for p in self.d.slow:
            if p[5] == "auto" and p[3] is None and t0 <= p[1] <= t1:
                i, j = round((px(p[1]) - X) * 2), round((py(p[2]) - Y) * 4)
                seen[i >> 1, j >> 2] = seen.get((i >> 1, j >> 2), 0) | DOT[j & 3][i & 1]
        for (i, j), m in seen.items():
            if 0 <= i < W and 0 <= j < H:
                c.put(X + i, Y + j, chr(0x2800 + m), lerp(BG, IDLE.main, 0.75))
        # the curve
        line = [(t0, pts[0][1])] + [tuple(p) for p in pts] + [(t1, pts[-1][1])]
        tint = ARCH.main if on else lerp(BG, ARCH.main, 0.7)
        dot = TOP / (H * 4 - 1)
        plot(c, X, Y, W, H, [([(v, r - dot * d) for v, r in line], tint) for d in (0, 1)], 0, TOP, t0, t1)  # two dots thick
        # places a label must not cover: the curve and its points
        busy = {(X + i, round(py(along(line, t0 + (t1 - t0) * i / (W - 1))))) for i in range(W)}
        busy |= {(round(px(v)) + i, round(py(r))) for v, r in pts for i in (-1, 0, 1)}
        now, rpm = L["soft"] or L["temp"] or 0, L["rpm"]
        if t0 <= now <= t1:
            i, j = round(px(now)), round(py(rpm))
            for r in range(H):
                if c.ch[Y + r][i] in " ┈":
                    c.put(i, Y + r, "╎", lerp(BG, heat(now), 0.6))
            c.put(i, j, "◆", heat(now), bold=True)
            text = f" сейчас {now:.0f} °C, {num(rpm)} об/мин "
            spots = [(x, j + d) for d in (0, 1, -1, 2, -2, 3, -3, 4, -4) for x in (i + 1, i - len(text))]
            free = lambda x, y: X <= x and x + len(text) <= X + W and Y <= y < Y + H and not any((x + q, y) in busy for q in range(len(text)))
            at = next((p for p in spots if free(*p)), None)
            if at:
                c.put(*at, text, heat(now))
        for m, (v, r) in enumerate(pts):
            i, j = round(px(v)), round(py(r))
            pick = m == n or self.hover == f"point{m}" or self.drag == f"point{m}"
            col = WHITE if pick else ARCH(m / 8)
            tint = lerp(BG, col, 0.36)
            c.put(i - 1, j, "▐", tint)
            c.put(i, j, "●", col, tint)
            c.put(i + 1, j, "▌", tint)
            c.hit(i - 2, j - 1, 5, f"point{m}", 3)
        self.plane = (X, Y, W, H)
        if not side:
            return
        x = X + W + 4
        w = c.w - 3 - x
        v, r = pts[n]
        c.heading(x, Y, w, f"Точка {n + 1} из {len(pts)}")
        for i, (name, value) in enumerate((("Температура", f"{v} °C"), ("Скорость", f"{num(r)} об/мин"))):
            c.put(x, Y + 1 + i, name, DIM)
            c.right(x + w, Y + 1 + i, value, WHITE)
        y = Y + 4
        c.heading(x, y, w, "Обозначения")
        for sign, col, words in (
            ("⣿⣿", lerp(BG, IDLE.main, 0.75), "работа прошивки" if seen else "прошивка: нет данных"),
            ("  ", BAD, "зона защиты"),
            ("◆", heat(now), "текущее значение"),
        ):
            y += 1
            c.put(x, y, sign, col, lerp(BG, BAD, 0.3) if sign == "  " else None)
            c.put(x + 3, y, cut(words, w - 3), DIM)
        y += 2
        c.heading(x, y, w, "Мышь")
        for name, what in (("Тянуть точку", "переместить"), ("Щелчок", "добавить"), ("Правая кнопка", "удалить")):
            y += 1
            if y < low:
                c.put(x, y, name, DIM)
                c.right(x + w, y, what, TEXT)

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
            self.d.say(f"На кривой может быть не более {POINTS[1]} точек")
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
            self.d.say(f"На кривой должно быть не менее {POINTS[0]} точек")
            return
        if 0 <= n < len(p):
            del p[n]
            self.point = min(n, len(p) - 1)
            self.d.set(curve=p)

    # ── screen 4: settings ──
    def value(self, k):
        return self.prefs[k] if k in self.prefs else self.d.setting(k)

    def options(self, c, t):
        """The groups of settings, one below the other, in the middle of a wide window."""
        W = min(c.w - 6, 96)
        x = (c.w - W) // 2
        room = c.h - 7
        lines = [wrap(o[4], W - 4) for o in OPTIONS]
        full = len(GROUPS) + sum(map(len, lines)) + 2 * len(OPTIONS)
        roomy = room >= full + 1  # every option explains itself; otherwise only the chosen one
        airy = room >= full + len(GROUPS)
        gap = room >= len(OPTIONS) + 2 * len(GROUPS) + max(map(len, lines)) + len(GROUPS) - 1
        y = 4 + max(0, room - full - 1 - 2 * airy) // 3 * roomy
        i = 0
        for g, items in GROUPS:
            c.heading(x, y, W, g)
            y += 1
            for k, name, vals, show, _ in items:
                on = i == self.row
                hov = bool(self.hover) and re.match(rf"(row|less|more|flip|pick){i}\b", self.hover)
                v = self.value(k)
                if on:
                    c.band(x, y, W, lambda j: lerp(BG, ARCH(j / W * 0.5 - self.flow), 0.45), ARCH(-self.flow))
                    c.put(x + 2, y, "▸", WHITE, bold=True)
                c.put(x + 4, y, name, WHITE if on or hov else TEXT, bold=on)
                c.hit(x, y, W, f"row{i}")
                end = x + W - 1
                if v is None:
                    c.right(end, y, "—", DIM)
                elif not show:
                    word = "ВКЛ" if v else "ВЫКЛ"
                    c.badge(end - len(word) - 2, y, word, GOOD if v else DIM)
                    c.hit(end - 8, y, 9, f"flip{i}")
                else:
                    self.scale(c, end, y, i, vals.index(min(vals, key=lambda q: abs(q - v))), len(vals), show(v), on)
                y += 1
                if roomy or on:
                    for l in lines[i]:
                        c.put(x + 4, y, l, DIM if on else MUTED)
                        y += 1
                y += roomy
                i += 1
            y += airy if roomy else gap

    def scale(self, c, end, y, i, at, n, text, on):
        """One of many values: arrows, a line with a mark on it, and the value itself."""
        w = 16
        x = end - 11 - w - 2
        c.right(end, y, text, WHITE if on else TEXT, bold=on)
        c.put(x - 2, y, "◂", WHITE if on else MUTED)
        c.put(x + w + 1, y, "▸", WHITE if on else MUTED)
        c.hit(x - 3, y, 3, f"less{i}")
        c.hit(x + w, y, 3, f"more{i}")
        mark = round(at / (n - 1) * (w - 1))
        for q in range(w):
            c.put(x + q, y, "●" if q == mark else "━", WHITE if q == mark else ARCH(q / 40) if q < mark else MUTED if on else FAINT)
            c.hit(x + q, y, 1, f"pick{i}:{round(q / (w - 1) * (n - 1))}")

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
                out[-1] = (r["at"], ic, col, head, f"Связь восстановлена {fan.times(n)} подряд")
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
                lines_.append((at[11:16], ic, col, title, l) if not i else ("", " ", col, "", l, ic))
        room = c.h - 9
        self.scroll = max(0, min(self.scroll, len(lines_) - room))
        end = len(lines_) - self.scroll
        y = 4
        if not lines_:
            c.center(c.h // 2, "Записей нет", MUTED)
        seen = lines_[max(0, end - room) : end]
        if seen and (seen[0] is None or seen[0][1] is not None):
            # the day stays in sight
            seen[0] = next(l for l in lines_[max(0, end - room) :: -1] if l and l[1] is None)
        for i, l in enumerate(seen):
            if l is None:
                continue
            if l[1] is None:
                c.heading(3, y + i, w, l[0], f"ещё строк ниже: {self.scroll}" if self.scroll and not i else "")
                continue
            tm, ic, col, title, text, *first = l
            c.put(4, y + i, tm, MUTED)
            c.put(11, y + i, ic, col, bold=True)
            c.put(14, y + i, title, col if ic not in "· " else DIM)
            c.put(30, y + i, text, MUTED if "·" in (ic, *first) else TEXT)
        c.put(3, c.h - 4, "Файл журнала: " + os.path.join(fan.LOG, "log.jsonl"), MUTED)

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
        elif tab == 0 and k in ("up", "down"):
            m = list(MODES)
            if self.d.on:
                self.d.set(mode=m[max(0, min(len(m) - 1, m.index(self.mode()) + step))])
        elif tab == 0 and (side or step or k in ("wheelup", "wheeldown") and self.hover == "slide"):
            L = self.d.live
            if L:
                now = self.d.setting("rpm") if self.mode() == "manual" else L["target"] or L["rpm"]
                i = SPEEDS.index(nearest(now)) + (-1 if k in ("left", "pgdn", "wheeldown") else 1) * (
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
                            cut(f"Ошибка отображения: {type(e).__name__}: {e}", c.w - 4),
                            BAD,
                        )
                        c.center(
                            c.h // 2 + 1,
                            cut("На управление кулером это не влияет. 1–5: другой раздел, Q: закрыть окно", c.w - 4),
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
        d.drive = dict(t=now, who="Palm Monitor", held="beast", watts=24.5, volt=[1.31, 1.29], throttle="power")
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
        sys.exit("Требуется терминал. Окно программы открывает команда fan-pilot-app")
    else:
        run()
