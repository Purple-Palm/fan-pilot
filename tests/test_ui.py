"""Drives the real window, without showing it anywhere, against the real engine on a pretended laptop; the fan and the settings of
the user are not touched.
python3 test_ui.py [1|2|3|4]: one of the parts, they can run at the same time; without a number all of them."""

import json, os, re, shutil, signal, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
part = sys.argv[1:]
if not part:
    sys.exit(max(q.wait() for q in [subprocess.Popen([sys.executable, "-B", __file__, n]) for n in "1234"]))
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
    FP_OTHERS=d,
    PYTHONDONTWRITEBYTECODE="1",
    DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent",
    QT_QPA_PLATFORM="offscreen",
)
os.environ.update(env)
sys.dont_write_bytecode = True
sys.path[:0] = [ROOT + "/lib", ROOT + "/tests"]
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication
import ui, window
from sim import desktop

qt = QApplication([])
window.SCREENS = d + "/screen*"
E, B, K, M = QEvent.Type, Qt.MouseButton, Qt.Key, Qt.KeyboardModifier


def check(name, ok, note=""):
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)
    ok or bad.append(name)


def service(**more):
    env.update(more)
    return subprocess.Popen([sys.executable, "-B", ROOT + "/tests/service.py", d], env=env, stdout=subprocess.DEVNULL)


def hw(**k):
    with open(d + "/hw.new", "w") as f:
        json.dump(k, f)
    os.replace(d + "/hw.new", d + "/hw.json")


class Desk:
    """As much of window.Desk as the window needs."""

    tray = True
    gone = False

    def __init__(self):
        self.kept = {}

    def remember(self, **new):
        self.kept.update(new)
        return self.kept

    def closed(self):
        self.gone = True
        s.w.tell("close")


class Screen:
    """The window: keys and the mouse go in as Qt would bring them, the cells of its canvas come out."""

    def __init__(self):
        self.desk = Desk()
        data = ui.Data()
        data.start()
        self.told = []
        self.app = ui.App(data, saved=self.told.append)
        self.frames = 0
        draw = self.app.draw

        def counted(c, t):
            self.frames += 1
            draw(c, t)

        self.app.draw = counted
        self.w = window.Window(self.desk, self.app)
        self.size(135, 38)
        self.w.show()
        self.w.activateWindow()

    def size(self, w, h):
        b = self.w.brush
        self.w.resize(w * b.w + 2 * window.MARGIN, h * b.h + 2 * window.MARGIN)

    def look(self, seconds=0.8, until=None):
        """Waits, or until some text is there."""
        end = time.time() + seconds
        self.frames = 0
        while time.time() < end and not (until and until in self.text()):
            qt.processEvents()
            time.sleep(0.01)
        return self.text()

    def text(self):
        return "\n".join("".join(r) for r in self.w.canvas.ch)

    def whole(self):
        """Is the window still there, and does it draw without a mistake?"""
        return not self.desk.gone and "Ошибка отображения" not in self.text()

    def find(self, word):
        """(column, row) of a word."""
        for y, r in enumerate(self.w.canvas.ch):
            x = "".join(r).find(word)
            if x >= 0:
                return x, y

    def lit(self, mode):
        """Is the button of a mode filled with its colour?"""
        x, y = self.find(ui.MODES[mode])
        return self.w.canvas.bg[y][x] == ui.LOOK[mode].main

    def send(self, *keys):
        """Keys of Qt, or letters."""
        for k in keys:
            code, text = (ord(k.upper()), k) if isinstance(k, str) else (k, "")
            for kind in E.KeyPress, E.KeyRelease:
                qt.sendEvent(self.w, QKeyEvent(kind, code, M.NoModifier, text))

    def mouse(self, kind, x, y, button=B.NoButton, held=B.NoButton):
        w = self.w
        at = QPointF(w.x0 + (x + 0.5) * w.brush.w, w.y0 + (y + 0.5) * w.brush.h) / w.devicePixelRatioF()
        qt.sendEvent(w, QMouseEvent(kind, at, w.mapToGlobal(at), button, held, M.NoModifier))

    def click(self, x, y, b=B.LeftButton):
        self.mouse(E.MouseMove, x, y)
        self.mouse(E.MouseButtonPress, x, y, b, b)
        self.mouse(E.MouseButtonRelease, x, y, b)

    def wheel(self, x, y, turns):
        w = self.w
        at = QPointF(w.x0 + (x + 0.5) * w.brush.w, w.y0 + (y + 0.5) * w.brush.h) / w.devicePixelRatioF()
        self.mouse(E.MouseMove, x, y)
        qt.sendEvent(w, QWheelEvent(at, w.mapToGlobal(at), QPoint(), QPoint(0, 120 * turns), B.NoButton, M.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))

    def drag(self, a, b):
        L = B.LeftButton
        self.mouse(E.MouseMove, *a)
        self.mouse(E.MouseButtonPress, *a, L, L)
        for i in range(1, 6):
            self.mouse(E.MouseMove, a[0] + (b[0] - a[0]) * i // 5, a[1] + (b[1] - a[1]) * i // 5, B.NoButton, L)
            self.look(0.05)
        self.mouse(E.MouseButtonRelease, *b, L)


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
        s.look(0.05) if s else time.sleep(0.05)
    return False


def prefs():
    try:
        with open(d + "/home/.config/fan-pilot.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


s = None
try:
    q = None if part == ["3"] else service(**desktop(d, labels={1: "cpu_fan"})) if part == ["4"] else service()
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
        s.send(K.Key_Right)
        check("→ chooses the next mode", soon(lambda: state()["mode"] == "quiet"))
        t = s.look(1.5)
        check("… and the window says so", "управление: Fan Pilot" in t and s.lit("quiet") and "минимальный шум" in t and "Температура в норме" in t, t)
        s.send(" ")
        check("space: everything it has, at once", soon(lambda: state()["target"] == 5700, 1.5))
        t = s.look(1)
        check("… with a way back", "Вернуть прежний режим" in t and s.lit("max") and not s.lit("quiet"), t)
        s.send(" ")
        check("space again: the mode from before", soon(lambda: state()["mode"] == "quiet"))
        x, y = s.find("Усиленный")
        s.mouse(E.MouseMove, x + 1, y)
        t = s.look(1, "низкая температура")
        check("the mouse on a mode explains it", "низкая температура" in t and state()["mode"] == "quiet", t)
        s.click(x + 1, y)
        check("a click on a mode", soon(lambda: state()["mode"] == "cool"))
        s.look(0.6)
        x, y, _ = s.app.track
        s.drag((x + 24, y), (x + 42, y))
        check("dragging the slider takes over by hand", soon(lambda: state()["mode"] == "manual" and 2000 <= state()["target"] <= 3500), state())
        s.look(0.6)
        v = state()["target"]
        s.send(K.Key_Up)
        check("↑ a little faster", soon(lambda: v < state()["target"] <= v + 200), state().get("target"))
        s.send(K.Key_Down, K.Key_Down)
        check("↓ slower again", soon(lambda: state()["target"] < v))
        s.click(x + 1, y)
        check("the left end stops the fan", soon(lambda: state()["target"] == 0 and state()["rpm"] == 0, 6), state())
        hw(temp=82, load=100)
        t = s.look(9, "Защита от перегрева")
        check("hot: the protection overrules, and says why", state()["target"] >= 4400 and "Защита от перегрева: от" in t, state())
        hw()
        s.mouse(E.MouseMove, 19, 14)
        t = s.look(1)
        check("the mouse on the fan explains it", "замедлено в 400 раз" in t)
        x, y = s.find("сейчас   ")  # below the newest part of the chart
        s.mouse(E.MouseMove, x + 1, y - 4)
        t = s.look(1)
        check("the mouse on the chart shows the values", "задано" in t and re.search(r"\d\d:\d\d:\d\d", t))
        s.wheel(x, y - 4, -2)
        t = s.look(0.5)
        check("the wheel shows more hours", s.app.span == 2 and s.whole(), t)
        marker = d + "/run/fan-pilot-visible"
        there = os.path.exists(marker)
        s.send("й")
        check("Q on the Russian layout closes the window", soon(lambda: s.desk.gone))
        check("… its threads end, and the installer sees that it is closed", s.app.d.closing and there and not os.path.exists(marker))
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
        s.send(K.Key_Right, K.Key_Up, K.Key_Up, "+")
        check(
            "a point is moved with the keys",
            soon(lambda: state()["settings"]["curve"][1][0] == before[1][0] + 1 and state()["settings"]["curve"][1][1] > before[1][1]),
            state().get("settings"),
        )
        s.look(0.6)
        s.send(K.Key_Insert)
        check("a point more", soon(lambda: len(state()["settings"]["curve"]) == 6))
        s.look(0.5)
        s.send(K.Key_Delete)
        check("a point less", soon(lambda: len(state()["settings"]["curve"]) == 5))
        s.look(0.5)
        for _ in range(30):
            s.send(K.Key_PageDown)
        s.look(0.8)
        p = state()["settings"]["curve"]
        check("speeds never fall along the curve", all(a[1] <= b[1] and a[0] < b[0] for a, b in zip(p, p[1:])) and p[0][1] == 0, p)
        x, y = s.find("Тихий")
        s.click(x + 1, y)
        check("a ready curve as a beginning", soon(lambda: state()["settings"]["curve"][0] == [45, 1200]))
        s.look(0.6)
        spots = [(i, j) for j, r in enumerate(s.w.canvas.ch[7:-3], 7) for i, c in enumerate(r) if c == "●"]
        a = spots[-1]  # the lowest point is the first of the curve
        s.drag(a, (a[0] + 4, a[1] - 5))
        check("a point follows the mouse", soon(lambda: state()["settings"]["curve"][0][1] >= 2000), state().get("settings"))
        s.look(0.6)
        n = len(state()["settings"]["curve"])
        spots = [(i, j) for j, r in enumerate(s.w.canvas.ch[7:-3], 7) for i, c in enumerate(r) if c == "●"]
        s.click(*spots[-1], b=B.RightButton)
        check("the right button takes a point away", soon(lambda: len(state()["settings"]["curve"]) == n - 1), (n, state().get("settings")))
        s.send("4")
        t = s.look(1)
        check("settings", all(v in t for v in ("Порог защиты от перегрева", "75 °C", "Уведомления", "Анимация", "включена")), t)
        s.send(K.Key_Down, *[K.Key_Right] * 9)
        check("the protection has its limit", soon(lambda: state()["settings"]["guard"] == 80), state().get("settings"))
        s.send(K.Key_Down, K.Key_Right)
        check("start in the automatic after a restart", soon(lambda: state()["settings"]["keep"] == 0))
        s.send(K.Key_Down, K.Key_Right)
        off = soon(lambda: prefs()["autostart"] == 0 and s.told[-1]["autostart"] == 0)
        s.send(K.Key_Right)
        check("icon after login: off and on again", off and soon(lambda: prefs()["autostart"] == 1 and s.told[-1]["autostart"] == 1))
        s.send("5")
        t = s.look(1.5)
        check("the journal", "Запуск" in t and "«По кривой», выбран в окне программы" in t, t)
        with open(d + "/log/log.jsonl", "a") as f:
            f.write('{"at": "x", "what": null}\n{"at": "2026-12-26 10:00:00", "what": "hot"}\n[1]\nnonsense\n')
        t = s.look(3)
        check("a broken record does no harm", s.whole() and "Запуск" in t, t)
        s.send("1")
        s.look(0.5)
        x, y = s.find("Tab раздел")
        s.click(x + 5, y)
        check("the hints at the bottom can be clicked", "ТЕМПЕРАТУРА" in s.look(0.8))
        busy = []
        for tab in "12345":
            for size in (84, 24), (112, 33), (135, 38), (200, 55):
                s.size(*size)
                s.send(tab)
                s.look(0.15)
                c = s.w.canvas
                busy += [(tab, size)] * ((c.w, c.h) != size or not s.whole() or any(v != " " for v in c.ch[0][-12:]))
        check("every screen in every size, with room for the buttons of the window", not busy, busy)
        s.send("1")
        s.w.width, s.w.height = (lambda: 683), (lambda: 740)  # a desktop with tiles makes windows as small as it likes
        s.w.fit()
        t, c = s.look(0.5), s.w.canvas
        check("in a narrow tile the letters get smaller", c.w >= 84 and "РЕЖИМ РАБОТЫ" in t and s.whole(), (c.w, c.h))
        s.w.width, s.w.height = (lambda: 200), (lambda: 150)
        s.w.fit()
        check("a tiny window says so", "Увеличьте размер окна" in s.look(0.5))
    elif part == ["4"]:
        t = s.look(5, "Видеокарта")
        t = s.look(0.6)
        check("a computer nobody can steer: all its fans at once, without the empty sockets", all(v in t for v in (
            "Вентиляторы", "Процессор", "Вентилятор 1", "Вентилятор 6", "Видеокарта", "1\u202f240 об/мин", "1\u202f530 об/мин", "62 °C")) and "Вентилятор 7" not in t, t)
        check("… and nothing that could be steered", not any(v in t for v in ("Кривая", "Включить максимум", "Тихий", "управление:")), t)
        art = s.w.art
        a = {k: v["px"].toImage() for k, v in art.items()}
        n = s.frames
        s.w.timer.stop()  # no new frames: only what moves by itself
        time.sleep(0.6)
        s.w.move_on()
        time.sleep(0.6)
        s.w.move_on()
        moved = [k for k, v in art.items() if v["px"].toImage() != a[k]]
        check("every fan is painted, and turns by itself", len(a) == 8 and len(moved) == 8 and s.frames == n, (len(a), len(moved)))
        s.w.soon()
        s.send(" ", "+")
        s.look(0.5)
        check("space does nothing here", state()["mode"] == "auto" and s.whole() and not s.app.d.error, s.app.d.error)
        with open(d + "/hwmon/hwmon1/fan2_input", "w") as f:
            f.write("0\n")
        check("a fan stops: it says so", "остановлен" in s.look(3, "остановлен"))
        s.send(K.Key_Return)
        t = s.look(1)
        check("Enter opens the list of models", "Модель вентилятора: Процессор" in t and "Определять автоматически" in t and "Arctic P12" in t, t)
        s.send(*"nf-a12")
        t = s.look(0.5)
        check("typing searches", "NF-A12x25 G2" in t and "Arctic" not in t, t)
        s.send(K.Key_Down, K.Key_Down, K.Key_Return)
        t = s.look(0.6)
        key = "nct6798//1"
        check("Enter keeps the model", prefs()["fans"] == {key: "noctua-nf-a12x25-g2"} and "Noctua NF-A12x25 G2" in t and "Поиск" not in t, (prefs(), t))
        x, y = s.find("Видеокарта")
        s.click(x + 2, y - 3)
        t = s.look(0.6)
        check("a click on a fan opens its list", "Модель вентилятора: Видеокарта" in t, t)
        s.send(K.Key_Right, K.Key_Right)
        t = s.look(0.5)
        check("← and → choose a number of blades", "◂ 13 ▸" in t and "13 лопастей" in t, t)
        x, y = s.find("Enter применить")
        s.click(x + 2, y)
        s.look(0.5)
        check("… which is kept as well", prefs()["fans"].get("amdgpu//1") == 13 and "Осевой, 13 лопастей" in s.text(), prefs())
        s.send(K.Key_Left, K.Key_Return)
        t = s.look(0.6)
        check("the arrows go from fan to fan", "Модель вентилятора: Вентилятор 6" in t, t)
        x, y = s.find("Arctic P14 Slim")
        s.click(x, y)
        t = s.look(0.4)
        a = s.app.fans.choice and "140 мм" in t
        s.click(x, y)
        t = s.look(0.5)
        check("one click shows a model, the next one keeps it", a and prefs()["fans"].get("nct6798//9") == "arctic-p14-slim", (a, prefs()))
        s.send(K.Key_Return, K.Key_Home, K.Key_Return)
        s.look(0.5)
        check("the first line: found out automatically again", "nct6798//9" not in prefs()["fans"] and len(prefs()["fans"]) == 2, prefs())
        s.send(K.Key_Return, *"zzz", K.Key_Return)
        t = s.look(0.5)
        a = "Ничего не найдено" in t
        s.send(K.Key_Escape)
        t = s.look(0.5)
        s.send(K.Key_Return)
        s.look(0.4)
        s.click(1, s.w.canvas.h - 3)
        t += s.look(0.5)
        check("Esc and a click beside it close the list", a and t.count("Поиск") == 0 and len(prefs()["fans"]) == 2, t)
        x, y = s.find("Видеокарта")
        s.mouse(E.MouseMove, x + 2, y - 3)
        t = s.look(0.6)
        check("the mouse on a fan tells more about it", "46 % от максимальной" in t and "amdgpu" in t and "замедлено в 400 раз" in t, t)
        s.send("3")
        t = s.look(0.8)
        check("only the settings that mean something here", "Анимация" in t and "Уведомления" in t and "Порог защиты" not in t and "контроллер" not in t, t)
        for _ in range(4):
            s.send(K.Key_Down, K.Key_Right)
        s.send(K.Key_Tab)
        t = s.look(0.8)
        check("the journal says that it only watches", s.whole() and "доступно только наблюдение" in t, t)
        busy = []
        for tab in "1234":
            for size in (84, 24), (112, 33), (135, 38), (200, 55):
                s.size(*size)
                s.send(tab)
                s.look(0.15)
                c = s.w.canvas
                busy += [(tab, size)] * ((c.w, c.h) != size or not s.whole() or any(v != " " for v in c.ch[0][-12:]))
        check("every screen in every size", not busy, busy)
        s.size(135, 38)
        s.send("1", K.Key_Return)
        s.look(0.4)
        q.send_signal(signal.SIGTERM)
        q.wait(5)
        t = s.look(4, "○ Служба не запущена")
        t = s.look(0.6)
        check("the service goes while the list is open", s.whole() and "Поиск" not in t and "Запустить службу" in t, t)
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
        s.look(0.2)
        s.send("2")
        s.look(0.5)
        s.w.press("hide")
        s.look(1.5)
        check("nothing is drawn while hidden in the tray, and nobody counts programs", s.frames == 0 and not s.app.d.want_tasks, s.frames)
        s.w.show()
        s.look(1)
        check("… and it wakes up again", s.frames > 0)
        with open(d + "/screen1", "w") as f:
            f.write("Off\n")
        s.look(1.5)
        s.look(1.2)
        n = s.frames
        with open(d + "/screen1", "w") as f:
            f.write("On\n")
        check("nothing is drawn while the screen is off", n == 0 and soon(lambda: s.frames), n)
        q.send_signal(signal.SIGTERM)
        q.wait(5)
        t = s.look(8, "○ Служба не запущена")
        t = s.look(0.6)
        check("the service has gone: it says so, without old numbers", "○ Служба не запущена" in t and "об/мин" not in t, t)
        check("… and has tidied up", not os.path.exists(d + "/run/state.json") and not os.path.exists(d + "/run/control"))
        s.send(K.Key_Right, "3", "4", K.Key_Down, K.Key_Right, "1", K.Key_Up)
        t = s.look(1.5)
        check("keys do no harm meanwhile", s.whole(), t)
finally:
    if q:
        q.kill()
    shutil.rmtree(d, ignore_errors=True)
sys.stdout.flush()
os._exit(bool(bad))  # no tidying up: Qt and Python would do it in an order that ends in a crash
