#!/usr/bin/env python3
"""fan-pilot-app: the icon in the tray, and the window (ui.py in its own Konsole) whenever it is wanted.

    fan-pilot-app          shows the window, opens one if there is none
    fan-pilot-app --tray   only the icon (that is how it starts after login)

The icon shows the temperature of the processor, and the bar below it how fast the fan turns. A click brings the window and
hides it again, the middle button gives the fan everything it has and takes it back, the menu has all the modes. Closing the
window closes only the window; and without this program the service goes on steering the fan as before.
"""

import json, os, signal, subprocess, sys, tempfile, time, traceback
from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QRectF, Qt, QTimer, pyqtClassInfo, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusInterface
from PyQt6.QtGui import QActionGroup, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import fan
from draw import heat
from fan import MODES, TOP, num
from ui import LOOK, VISIBLE, autostart, load_prefs

NAME = "org.cactus.FanPilot"
bus = QDBusConnection.sessionBus()
MEMORY = os.path.expanduser("~/.local/state/fan-pilot.json")
KCONF = os.path.expanduser("~/.cache/fan-pilot/konsole")
# so this Konsole neither sees nor changes how the user's own Konsole looks
OWN = dict(LANGUAGE="en@fanpilot:en_US", XDG_CONFIG_HOME=KCONF, XDG_STATE_HOME=KCONF)
HOOK = """
const PID = %d, OLD = %s;
function hook(w) {
    if (!w || w.pid !== PID || !w.normalWindow) return;
    const a = workspace.clientArea(KWin.PlacementArea, w);
    const W = Math.min(OLD ? OLD[2] : 1240, a.width), H = Math.min(OLD ? OLD[3] : 740, a.height);
    const at = (v, lo, room) => Math.round(Math.max(lo, Math.min(v, lo + room)));
    w.frameGeometry = {
        x: at(OLD ? OLD[0] : a.x + (a.width - W) / 2, a.x, a.width - W),
        y: at(OLD ? OLD[1] : a.y + (a.height - H) / 2, a.y, a.height - H),
        width: W, height: H
    };
    const call = (what, v) => callDBus('org.cactus.FanPilot', '/app', 'org.cactus.FanPilot', what, v);
    const tell = () => {
        w.skipTaskbar = w.skipPager = w.skipSwitcher = w.minimized;
        call('hidden', w.minimized);
    };
    w.minimizedChanged.connect(tell);
    w.interactiveMoveResizeFinished.connect(() => {
        const g = w.frameGeometry;
        call('placed', [g.x, g.y, g.width, g.height].map(Math.round).join(','));
    });
    tell();
    workspace.activeWindow = w;
}
workspace.windowList().forEach(hook); workspace.windowAdded.connect(hook);
"""
SHOW = """
for (const w of workspace.windowList()) if (w.pid === %d && w.normalWindow) {
    if (%s && !w.minimized && workspace.activeWindow === w) w.minimized = true;
    else {
        w.minimized = false;
        w.desktops = w.onAllDesktops ? w.desktops : [workspace.currentDesktop];
        workspace.activeWindow = w;
        workspace.raiseWindow(w);
    }
}
"""


def kwin(js, name, keep=False):
    s = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".js", dir=os.environ.get("XDG_RUNTIME_DIR"), delete=False
    ) as f:
        f.write(js)
    s.call("unloadScript", name)
    s.call("loadScript", f.name, name)
    # Runs what is loaded and not running yet. Not /Scripting/ScriptN.run: KWin gives a number twice once an older script
    # is gone, and then the wrong one runs.
    s.call("start")

    def after():
        if not keep:
            s.call("unloadScript", name)
        if os.path.exists(f.name):
            os.remove(f.name)

    QTimer.singleShot(1500, after)


def remember(**new):
    """Reads and changes what is kept between runs: the place of the window."""
    try:
        with open(MEMORY) as f:
            d = json.load(f)
        assert isinstance(d, dict)
    except (OSError, ValueError, AssertionError):
        d = {}
    if new and any(d.get(k) != v for k, v in new.items()):
        d.update(new)
        os.makedirs(os.path.dirname(MEMORY), exist_ok=True)
        with open(MEMORY + ".new", "w") as f:
            json.dump(d, f)
        os.replace(MEMORY + ".new", MEMORY)
    return d


def say(title, text):
    """A silent notification."""
    subprocess.Popen(
        [
            "notify-send",
            "-a",
            "Fan Pilot",
            "-i",
            "fanpilot",
            "-h",
            "boolean:suppress-sound:true",
            "-h",
            "string:desktop-entry:fan-pilot",
            title,
            text,
        ],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


@pyqtClassInfo("D-Bus Interface", NAME)
class App(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.term = None
        self.look = None
        self.shows = 0
        self.told = {}
        self.stamp = None
        bus.registerObject("/app", self, QDBusConnection.RegisterOption.ExportAllSlots)
        autostart(load_prefs()["autostart"])
        self.icon = QSystemTrayIcon()
        m = self.menu = QMenu()
        self.a_now = m.addAction("…")
        self.a_now.setEnabled(False)
        self.a_more = m.addAction("…")
        self.a_more.setEnabled(False)
        m.addSeparator()
        self.group = QActionGroup(m)
        self.modes = {}
        for k, name in MODES.items():
            a = self.modes[k] = m.addAction(name)
            a.setCheckable(True)
            self.group.addAction(a)
            a.triggered.connect(lambda _, k=k: self.set(k))
        m.addSeparator()
        self.a_show = m.addAction("Открыть окно")
        self.a_show.triggered.connect(self.present)
        self.a_quit = m.addAction("Выход")
        self.a_quit.triggered.connect(self.quit)
        self.icon.setContextMenu(m)
        self.icon.activated.connect(self.clicked)
        self.refresh()
        self.icon.show()
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)

    def clicked(self, why):
        R = QSystemTrayIcon.ActivationReason
        if why == R.Trigger:
            self.show(True)
        elif why == R.MiddleClick:
            d = fan.state()
            if d:
                self.set("max" if d["mode"] != "max" else d.get("before", "auto"))

    # ── the window ──
    @pyqtSlot(bool)
    def hidden(self, yes):
        self.seen(not yes)

    @pyqtSlot(str)
    def placed(self, g):
        remember(window=[int(v) for v in g.split(",")])

    @pyqtSlot()
    def present(self):
        self.show(False)

    def seen(self, yes):
        with open(VISIBLE, "w") as f:
            f.write("1" if yes else "0")

    def show(self, toggle):
        self.shows += 1
        if self.term:
            kwin(SHOW % (self.term.processId(), "true" if toggle else "false"), f"fan-pilot-show{self.shows}")
        else:
            self.open()

    def open(self):
        """Konsole gets its own small configuration: our colours for the title bar, and through a private 'translation'
        our name in its title."""
        os.makedirs(KCONF, exist_ok=True)
        self.seen(True)
        with open(os.path.join(KCONF, "konsolerc"), "w") as f:
            f.write("[General]\nConfigVersion=1\n\n[UiSettings]\nColorScheme=FanPilot\n")
        t = self.term = QProcess()
        env = QProcessEnvironment.systemEnvironment()
        back = [f"{k}={env.value(k)}" if env.contains(k) else f"-u{k}" for k in OWN]
        back.sort(key=lambda v: v[0] != "-")  # env wants its options first
        for k, v in OWN.items():
            env.insert(k, v)
        t.setProcessEnvironment(env)
        t.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedChannels)
        t.finished.connect(self.closed)
        t.errorOccurred.connect(lambda e: self.closed() if e == QProcess.ProcessError.FailedToStart else None)
        old = remember().get("window")
        t.start(
            "setpriv",
            [
                "--pdeathsig",  # without this program nothing could bring a hidden window back
                "TERM",
                "konsole",
                "--separate",
                "--desktopfile",
                "fan-pilot",
                "--profile",
                "FanPilot",
                "--hide-menubar",
                "--hide-tabbar",
                "--hide-toolbars",
                "-p",
                "tabtitle=Fan Pilot",
                "-qwindowicon",
                "fanpilot",
                "-qwindowgeometry",
                "{2}x{3}".format(*(old or (0, 0, 1240, 740))),
                "-e",
                "env",
                *back,
                sys.executable,
                os.path.join(HERE, "ui.py"),
            ],
        )
        if t.waitForStarted(5000):
            kwin(HOOK % (t.processId(), json.dumps(old)), "fan-pilot", True)
            self.refresh()

    def closed(self, *a):
        """Only the window is gone; the icon and the service stay."""
        self.term = None
        QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus).call(
            "unloadScript", "fan-pilot"
        )
        if os.path.exists(VISIBLE):
            os.remove(VISIBLE)
        self.refresh()

    @pyqtSlot()
    def quit(self):
        self.icon.hide()
        QTimer.singleShot(0, self.leave)

    def leave(self):
        bus.interface().isServiceRegistered(
            NAME
        )  # a round trip over the bus: by now whoever asked has the answer
        if self.term:
            t = self.term
            t.finished.connect(self.app.quit)
            t.terminate()
            QTimer.singleShot(3000, t.kill)
            QTimer.singleShot(4000, self.app.quit)
        else:
            self.app.quit()

    # ── the icon ──
    def set(self, mode):
        r = fan.send(cmd="set", mode=mode, who="трей")
        if not r.get("ok"):
            say("Режим не изменён", "Служба Fan Pilot не отвечает.")
        QTimer.singleShot(150, self.refresh)

    def refresh(self):
        d = fan.state()
        self.a_show.setText("Показать окно" if self.term else "Открыть окно")
        if d:
            m = d["mode"]
            temp = d["temp"]
            head = f"{'—' if temp is None else f'{temp:.0f} °C'}, кулер {num(d['rpm'])} об/мин"
            more = f"Режим «{MODES[m]}», нагрузка {d['load']} %"
            self.modes[m].setChecked(True)
            look = (None if temp is None else round(temp), round(d["rpm"] / TOP * 16), m)
        else:
            head, more = "Служба не запущена", "Кулером управляет прошивка"
            if self.group.checkedAction():
                self.group.setExclusive(False)
                self.group.checkedAction().setChecked(False)
                self.group.setExclusive(True)
            look = (None, 0, None)
        for a in self.modes.values():
            a.setEnabled(bool(d))
        self.a_now.setText(head)
        self.a_more.setText(more)
        self.icon.setToolTip(f"Fan Pilot\n{head}\n{more}")
        if look != self.look:
            self.look = look
            self.icon.setIcon(picture(*look))
        self.news(d)

    # ── what is worth a notification ──
    def news(self, d):
        """Once for every trouble, and again only after it has been over for a while."""
        now = time.time()
        first = self.stamp is None
        self.stamp = now
        if not d:
            return
        asleep = d["asleep"] or 0
        for key, on, title, text in (
            (
                "hot",
                d["hot"],
                f"Перегрев процессора: {d['temp'] or 0:.0f} °C",
                "Проверьте, не закрыты ли вентиляционные отверстия.",
            ),
            (
                "still",
                d["trouble"] == "still",
                "Кулер не вращается",
                "Проверьте, нет ли препятствия вращению.",
            ),
            (
                "blind",
                d["trouble"] == "blind",
                "Нет данных о температуре",
                "До восстановления датчика кулером управляет прошивка.",
            ),
            (
                "deaf",
                asleep > 60,
                "Контроллер кулера не отвечает",
                "Связь восстанавливается автоматически, до этого скорость не меняется.",
            ),
        ):
            if on:
                if now - self.told.get(key, 0) > 600 and not first and load_prefs()["notify"]:
                    say(title, text)
                self.told[key] = now


DIGITS = {  # 4x7 pixels: sharp at 22 pixels, where a real font turns to mush
    "0": ".##.#..##..##..##..##..#.##.",
    "1": "..#..##...#...#...#...#..###",
    "2": ".##.#..#...#..#..#..#...####",
    "3": "###....#...#.##....#...####.",
    "4": "#..##..##..#####...#...#...#",
    "5": "#####...#...###....#...####.",
    "6": ".##.#...#...###.#..##..#.##.",
    "7": "####...#...#..#..#...#...#..",
    "8": ".##.#..##..#.##.#..##..#.##.",
    "9": ".##.#..##..#.###...#...#.##.",
    "-": "............####............",
}


def picture(temp, speed, mode, sizes=(22, 32, 44, 64)):
    """The temperature in its colour, and under it a bar: how fast the fan turns, in the colour of the mode."""
    icon = QIcon()
    text = "--" if temp is None else f"{max(0, min(999, temp)):.0f}"
    for z in sizes:
        px = QPixmap(z, z)
        px.fill(Qt.GlobalColor.transparent)
        q = QPainter(px)
        col = QColor(124, 135, 166) if temp is None else QColor(*heat(temp))
        n = len(text)
        k = max(1, z // 11 if n < 3 else z // 15)  # whole pixels only: nothing gets blurred
        w = (5 * n - 1) * k
        x0 = (z - w) // 2
        bar = max(2, round(z / 22 * 3))
        y0 = max(0, (z - bar - k - 7 * k) // 2)
        for i, ch in enumerate(text):
            for j, p in enumerate(DIGITS[ch]):
                if p == "#":
                    q.fillRect(x0 + (5 * i + j % 4) * k, y0 + j // 4 * k, k, k, col)
        track = QColor(124, 135, 166, 90)
        full = z - 2 * (z // 11)
        left, top = (z - full) // 2, z - bar
        q.fillRect(left, top, full, bar, track)
        if mode:
            q.fillRect(left, top, round(full * speed / 16), bar, QColor(*LOOK[mode].main))
        q.end()
        icon.addPixmap(px)
    return icon


def main():
    if "--icon" in sys.argv:  # for install.sh: SVG -> PNG
        from PyQt6.QtGui import QImage
        from PyQt6.QtSvg import QSvgRenderer

        im = QImage(256, 256, QImage.Format.Format_ARGB32)
        im.fill(0)
        q = QPainter(im)
        QSvgRenderer(sys.argv[-2]).render(q)
        q.end()
        im.save(sys.argv[-1])
        return
    app = QApplication(sys.argv)
    app.setApplicationName("fan-pilot")
    app.setApplicationDisplayName("Fan Pilot")
    app.setDesktopFileName("fan-pilot")
    app.setQuitOnLastWindowClosed(False)
    quiet = "--tray" in sys.argv
    if not bus.registerService(NAME):
        if not quiet:
            QDBusInterface(NAME, "/app", NAME, bus).call("present")
        return
    # without this PyQt ends the program at the first mistake in a slot, and the window would go with it
    sys.excepthook = lambda *e: traceback.print_exception(*e)
    a = App(app)
    quiet or a.open()
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(500)  # lets Python notice the signals below
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, lambda *_: a.quit())
    app.exec()
    sys.stderr.flush()
    os._exit(0)  # no tidying up: half of the objects would already be gone when Konsole reports its end


if __name__ == "__main__":
    main()
