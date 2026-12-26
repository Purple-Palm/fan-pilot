"""Drives the real window program in a pseudo-terminal against the real engine on a pretended laptop; the fan and the
settings of the user are not touched. Needs python-pexpect.
python3 test_ui.py [1|2|3]: one of the parts, they can run at the same time; without a number all of them."""

import json, os, re, shutil, signal, subprocess, sys, tempfile, time, pexpect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
part = sys.argv[1:]
if not part:
    sys.exit(max(q.wait() for q in [subprocess.Popen([sys.executable, "-B", __file__, n]) for n in "123"]))
d = tempfile.mkdtemp(prefix="fp-ui-")
bad = []
for v in ("run", "home", "log", "palm-monitor"):
    os.mkdir(f"{d}/{v}")
env = dict(
    os.environ,
    HOME=d + "/home",
    XDG_RUNTIME_DIR=d + "/run",
    FP_LOG=d + "/log",
    FP_RUN=d + "/run",
    FP_CONF=d + "/conf.json",
    FP_SCREENS=d + "/screen*",
    FP_OTHERS=d,
    PYTHONDONTWRITEBYTECODE="1",
)
W, H = 135, 38


def check(name, ok, note=""):
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)
    ok or bad.append(name)


def service():
    return subprocess.Popen([sys.executable, "-B", ROOT + "/tests/service.py", d], env=env, stdout=subprocess.DEVNULL)


def hw(**k):
    with open(d + "/hw.new", "w") as f:
        json.dump(k, f)
    os.replace(d + "/hw.new", d + "/hw.json")


class Screen:
    """Puts together what the terminal would show."""

    def __init__(self, w=W, h=H):
        self.p = pexpect.spawn(
            sys.executable, [ROOT + "/lib/ui.py"], env=env, dimensions=(h, w), encoding="utf-8", timeout=8
        )
        self.size(w, h)
        self.raw = 0

    def size(self, w, h):
        self.w, self.h = w, h
        self.cells = [[" "] * w for _ in range(h)]

    def look(self, seconds=0.8, until=None):
        """Reads for a while, or until some text is there."""
        end = time.time() + seconds
        self.raw = 0
        buf = ""
        while time.time() < end:
            try:
                t = self.p.read_nonblocking(65536, 0.05)
                self.raw += len(t)
                buf = self.feed(buf + t)
            except pexpect.TIMEOUT:
                pass
            except pexpect.EOF:
                break
            if until and until in self.text():
                break
        return self.text()

    x = y = 0

    def feed(self, t):
        i = 0
        while i < len(t):
            if t[i] == "\x1b":
                m = re.compile(r"\x1b\[([0-9;?<]*)([a-zA-Z])").match(t, i)
                if not m:
                    if len(t) - i < 40:
                        return t[i:]  # cut in the middle
                    i += 1
                    continue
                if m[2] == "H":
                    y, x = map(int, m[1].split(";"))
                    self.y, self.x = y - 1, x - 1
                elif m[2] == "J":
                    self.size(self.w, self.h)
                i = m.end()
                continue
            if self.y < self.h and self.x < self.w:
                self.cells[self.y][self.x] = t[i]
            self.x += 1
            i += 1
        return ""

    def text(self):
        return "\n".join("".join(r) for r in self.cells)

    def find(self, word):
        """(column, row) of a word, counted from 1 as the mouse does."""
        for y, r in enumerate(self.cells):
            x = "".join(r).find(word)
            if x >= 0:
                return x + 1, y + 1

    def send(self, *keys):
        for k in keys:
            self.p.send(k)

    def click(self, x, y, b=0):
        self.p.send(f"\x1b[<{b};{x};{y}M\x1b[<{b};{x};{y}m")

    def drag(self, a, b):
        self.p.send(f"\x1b[<0;{a[0]};{a[1]}M")
        for i in range(1, 6):
            self.p.send(f"\x1b[<32;{a[0] + (b[0] - a[0]) * i // 5};{a[1] + (b[1] - a[1]) * i // 5}M")
            time.sleep(0.04)
        self.p.send(f"\x1b[<0;{b[0]};{b[1]}m")


def state():
    try:
        with open(d + "/run/state.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def soon(f, seconds=3):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if f():
                return True
        except (KeyError, TypeError):
            pass
        s.look(0.05) if s and s.p.isalive() else time.sleep(0.05)  # a full pipe would stop the window
    return False


def prefs():
    try:
        with open(d + "/home/.config/fan-pilot.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


s = None
try:
    q = service() if part != ["3"] else None
    soon(lambda: state().get("temp"), 5) if q else None
    s = Screen()
    if part == ["1"]:
        t = s.look(5, "ИСТОРИЯ")
        t = s.look(2.5)
        check(
            "the first screen: speed, temperature, modes, who is in charge",
            all(v in t for v in ("об/мин", "°C", "Автоматический", "Тихий", "Усиленный", "Максимальный", "Ручной", "По кривой", "управление: прошивка", "Процессор", "Нагрузка")),
            t,
        )
        s.send("\x1b[B")
        check("↓ chooses the next mode", soon(lambda: state()["mode"] == "quiet"))
        t = s.look(1.5)
        check("… and the window says so", "управление: Fan Pilot" in t and "▸ Тихий" in t and "Температура в норме" in t, t)
        s.send(" ")
        check("space: everything it has, at once", soon(lambda: state()["target"] == 5700, 1.5))
        t = s.look(1)
        check("… with a way back", "Вернуть прежний режим" in t and "▸ Максимальный" in t, t)
        s.send(" ")
        check("space again: the mode from before", soon(lambda: state()["mode"] == "quiet"))
        x, y = s.find("Усиленный")
        s.click(x + 1, y)
        check("a click on a mode", soon(lambda: state()["mode"] == "cool"))
        s.look(0.6)
        x, _ = s.find("РЕЖИМ РАБОТЫ")
        _, y = s.find("5\u202f700")  # the end of the scale, one row below the slider
        s.drag((x + 24, y - 1), (x + 42, y - 1))
        check("dragging the slider takes over by hand", soon(lambda: state()["mode"] == "manual" and 2000 <= state()["target"] <= 3500), state())
        v = state()["target"]
        s.look(0.5)
        s.send("\x1b[C")
        check("→ a little faster", soon(lambda: v < state()["target"] <= v + 200), state().get("target"))
        s.send("\x1b[D\x1b[D")
        check("← slower again", soon(lambda: state()["target"] < v))
        s.click(x + 1, y - 1)
        check("the left end stops the fan", soon(lambda: state()["target"] == 0 and state()["rpm"] == 0, 6), state())
        hw(temp=82, load=100)
        t = s.look(9, "Защита от перегрева")
        check("hot: the protection overrules, and says why", state()["target"] >= 4400 and "Защита от перегрева: от" in t, state())
        hw()
        s.p.send("\x1b[<35;20;15M")
        t = s.look(1)
        check("the mouse on the fan explains it", "замедлено в 400 раз" in t)
        x, y = s.find("сейчас   ")  # below the newest part of the chart
        s.send(f"\x1b[<35;{x + 2};{y - 4}M")
        t = s.look(1)
        check("the mouse on the chart shows the values", "задано" in t and re.search(r"\d\d:\d\d:\d\d", t))
        s.send("й")
        s.p.expect(pexpect.EOF)
        s.p.close()
        check("Q on the Russian layout closes the window", s.p.exitstatus == 0)
        check("… and the service goes on in the same mode", soon(lambda: state()["mode"] == "manual") and q.poll() is None)
    elif part == ["2"]:
        s.look(3)
        s.send("2")
        t = s.look(6, "python")
        check("the processor: cores, graphics, who keeps it busy", all(v in t for v in ("Ядро 1", "Ядро 4", "ГГц", "ГРАФИКА", "ПРОЦЕССЫ", " %")), t)
        def other(**k):
            with open(d + "/palm-monitor/new", "w") as f:
                json.dump(dict(t=time.time() + 3, volt=[1.31, 1.29], held="beast", throttle="power", **k), f)
            os.replace(d + "/palm-monitor/new", d + "/palm-monitor/state.json")

        other()
        t = s.look(2, "Palm Monitor")
        check("… and what Palm Monitor does", all(v in t for v in ("Производительный", "1,31 В", "Заводской лимит мощности")), t)
        other(title="Другой профиль", note="Другая причина")
        t = s.look(2, "Другой профиль")
        check("… in its own words, if it has some", "Другая причина" in t and "Производительный" not in t, t)
        s.send("3")
        t = s.look(1.5)
        check("the curve", "Включить" in t and "ТОЧКА 1 ИЗ 5" in t and "сейчас" in t, t)
        x, y = s.find("Включить")
        s.click(x + 1, y)
        check("it is switched on with a click", soon(lambda: state()["mode"] == "curve"))
        before = state()["settings"]["curve"]
        s.send("\x1b[C\x1b[A\x1b[A+")
        check(
            "a point is moved with the keys",
            soon(lambda: state()["settings"]["curve"][1][0] == before[1][0] + 1 and state()["settings"]["curve"][1][1] > before[1][1]),
            state().get("settings"),
        )
        s.look(0.6)
        s.send("\x1b[2~")
        check("a point more", soon(lambda: len(state()["settings"]["curve"]) == 6))
        s.look(0.5)
        s.send("\x1b[3~")
        check("a point less", soon(lambda: len(state()["settings"]["curve"]) == 5))
        s.look(0.5)
        for _ in range(30):
            s.send("\x1b[6~")
        s.look(0.8)
        p = state()["settings"]["curve"]
        check("speeds never fall along the curve", all(a[1] <= b[1] and a[0] < b[0] for a, b in zip(p, p[1:])) and p[0][1] == 0, p)
        x, y = s.find("Тихий")
        s.click(x + 1, y)
        check("a ready curve as a beginning", soon(lambda: state()["settings"]["curve"][0] == [45, 1200]))
        s.look(0.6)
        spots = [(i + 1, j + 1) for j, r in enumerate(s.cells[7:-3], 7) for i, c in enumerate(r) if c == "●"]
        a = spots[-1]  # the lowest point is the first of the curve
        s.drag(a, (a[0] + 4, a[1] - 5))
        check("a point follows the mouse", soon(lambda: state()["settings"]["curve"][0][1] >= 2000), state().get("settings"))
        s.look(0.6)
        n = len(state()["settings"]["curve"])
        spots = [(i + 1, j + 1) for j, r in enumerate(s.cells[7:-3], 7) for i, c in enumerate(r) if c == "●"]
        s.click(*spots[-1], b=2)
        check("the right button takes a point away", soon(lambda: len(state()["settings"]["curve"]) == n - 1), (n, state().get("settings")))
        s.send("4")
        t = s.look(1)
        check("settings", all(v in t for v in ("Порог защиты от перегрева", "75 °C", "Уведомления", "Анимация", "ВКЛ")), t)
        s.send("\x1b[B" + "\x1b[C" * 9)
        check("the protection has its limit", soon(lambda: state()["settings"]["guard"] == 80), state().get("settings"))
        s.send("\x1b[B\x1b[C")
        check("start in the automatic after a restart", soon(lambda: state()["settings"]["keep"] == 0))
        s.send("\x1b[B\x1b[C")
        auto = d + "/home/.config/autostart/fan-pilot.desktop"
        off = soon(lambda: prefs()["autostart"] == 0 and not os.path.exists(auto))
        s.send("\x1b[C")
        check("icon after login: off and on again", off and soon(lambda: prefs()["autostart"] == 1 and os.path.exists(auto)))
        s.send("5")
        t = s.look(1.5)
        check("the journal", "Запуск" in t and "«По кривой», выбран в окне программы" in t, t)
        with open(d + "/log/log.jsonl", "a") as f:
            f.write('{"at": "x", "what": null}\nnonsense\n')
        t = s.look(3)
        check("a broken record does not close the window", s.p.isalive())
        s.send("1")
        s.look(0.5)
        s.p.setwinsize(20, 60)
        s.size(60, 20)
        t = s.look(1.2)
        check("a small window says so", "Увеличьте размер окна" in t)
        s.p.close(force=True)
    else:
        t = s.look(4, "не запущена")
        check("without the service it says so", "Служба не запущена" in t and "управляет прошивка" in t and "Запустить службу" in t, t)
        q = service()
        t = s.look(6, "ИСТОРИЯ")
        check("… and notices when it comes", "управление: прошивка" in t and "▲ Включить максимум" in t and "Служба активна" in t, t)
        hw(nap=1)
        s.look(1)
        s.send(" ")
        t = s.look(8, "Контроллер не отвечает")
        check("a sleeping controller is noticed", "Контроллер не отвечает" in t, t)
        check("… and woken", soon(lambda: state()["rpm"] > 5000 and state()["wakes"] == 1, 9), state())
        hw(nap=1, wakes=False)
        s.send(" ")
        with open(d + "/run/fan-pilot-visible", "w") as f:
            f.write("0")
        s.look(1)
        s.look(1.5)
        check("nothing is drawn while hidden in the tray", s.raw == 0, s.raw)
        with open(d + "/run/fan-pilot-visible", "w") as f:
            f.write("1")
        s.look(1)
        check("… and it wakes up again", s.raw > 0)
        with open(d + "/screen1", "w") as f:
            f.write("Off\n")
        s.look(1)
        s.look(1.2)
        n = s.raw
        with open(d + "/screen1", "w") as f:
            f.write("On\n")
        s.look(1)
        check("nothing is drawn while the screen is off", n == 0 and s.raw > 0, n)
        q.send_signal(signal.SIGTERM)
        q.wait(5)
        t = s.look(8, "○ Служба не запущена")
        t = s.look(0.6)
        check("the service has gone: it says so, without old numbers", "○ Служба не запущена" in t and "об/мин" not in t, t)
        check("… and has tidied up", not os.path.exists(d + "/run/state.json") and not os.path.exists(d + "/run/control"))
        s.send("\x1b[C 3")
        t = s.look(1.5)
        check("keys do no harm meanwhile", s.p.isalive())
        s.p.close(force=False)
        time.sleep(0.3)
        check("closing the terminal ends the program", not s.p.isalive())
finally:
    if q:
        q.kill()
    shutil.rmtree(d, ignore_errors=True)
sys.exit(bool(bad))
