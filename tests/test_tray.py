"""Checks the icon and the window in an invisible KDE session of its own (own home, bus, screen and a pretended laptop):
the desktop, the settings and the fan of the user are not touched. Needs KDE Plasma.
python3 test_tray.py [1|2]: one of the halves; without a number both at the same time (about 40 s)."""

import json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUS = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
</busconfig>"""
if "NEST" not in os.environ:  # outside: build the session and start this file in it
    jobs = []
    for n in sys.argv[1:] or "12":
        d = tempfile.mkdtemp(prefix="fp-tray-")
        s = d + "/home/.local/share"
        os.makedirs(d + "/rt", 0o700)
        os.chmod(d, 0o755)
        open(d + "/bus.conf", "w").write(BUS)
        for a, b in (
            ("konsole/FanPilot.profile", "konsole"),
            ("konsole/FanPilot.colorscheme", "konsole"),
            ("color-schemes/FanPilot.colors", "color-schemes"),
            ("locale/konsole.mo", "locale/en@fanpilot/LC_MESSAGES"),
            ("fan-pilot.desktop", "applications"),
            ("fanpilot.svg", "icons/hicolor/scalable/apps"),
        ):
            os.makedirs(f"{s}/{b}", exist_ok=True)
            shutil.copy(f"{ROOT}/share/{a}", f"{s}/{b}")
        open(d + "/inner", "w").write(
            f"#!/bin/sh\nexec {sys.executable} -B {os.path.abspath(__file__)} {n}\n"
        )
        os.chmod(d + "/inner", 0o755)
        env = dict(
            PATH="/usr/local/bin:/usr/bin",
            LANG="en_US.UTF-8",
            HOME=d + "/home",
            XDG_RUNTIME_DIR=d + "/rt",
            XDG_CURRENT_DESKTOP="KDE",
            KDE_FULL_SESSION="true",
            KDE_SESSION_VERSION="6",
            XDG_SESSION_TYPE="wayland",
            NEST=d,
        )
        jobs.append((
            d,
            subprocess.Popen(
                [
                    "timeout",
                    "-k",
                    "3",
                    "58",
                    "dbus-run-session",
                    f"--config-file={d}/bus.conf",
                    "--",
                    "kwin_wayland",
                    "--virtual",
                    "--width",
                    "1366",
                    "--height",
                    "768",
                    "--no-lockscreen",
                    "--no-global-shortcuts",
                    "--socket",
                    "fp-test",
                    "--exit-with-session",
                    d + "/inner",
                ],
                env=env,
                stdout=open(d + "/out", "w"),
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            ),
        ))
    bad = 0
    for d, p in jobs:
        p.wait()
        t = open(d + "/out", errors="replace").read()
        print("\n".join(re.findall(r"^(?:PASS|FAIL|Traceback|  File|\w+Error).*", t, re.M)))
        bad |= "the end" not in t or "FAIL" in t
        shutil.rmtree(d, ignore_errors=True)
    print("Проверки не пройдены" if bad else "Все проверки пройдены")
    sys.exit(bad)

from PyQt6.QtCore import QCoreApplication, QObject, pyqtClassInfo, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusInterface

N = os.environ["NEST"]
HOME = os.environ["HOME"]
app = QCoreApplication([])
bus = QDBusConnection.sessionBus()
items = []
said = []
wrong = []


@pyqtClassInfo("D-Bus Interface", "org.kde.StatusNotifierWatcher")
class Panel(QObject):
    """As much of a panel as an icon needs to believe in it."""

    StatusNotifierItemRegistered = pyqtSignal(str)
    StatusNotifierHostRegistered = pyqtSignal()
    StatusNotifierItemUnregistered = pyqtSignal(str)

    @pyqtSlot(str)
    def RegisterStatusNotifierItem(self, v):
        items.append(v)

    @pyqtSlot(str)
    def RegisterStatusNotifierHost(self, v):
        pass

    @pyqtProperty(bool)
    def IsStatusNotifierHostRegistered(self):
        return True

    @pyqtProperty(int)
    def ProtocolVersion(self):
        return 0


@pyqtClassInfo("D-Bus Interface", "org.test.Sink")
class Sink(QObject):
    @pyqtSlot(str)
    def take(self, v):
        said.append(v)


panel = Panel()
sink = Sink()
X = QDBusConnection.RegisterOption
bus.registerObject(
    "/StatusNotifierWatcher", panel, X.ExportAllSlots | X.ExportAllSignals | X.ExportAllProperties
)
bus.registerService("org.kde.StatusNotifierWatcher")
bus.registerObject("/", sink, X.ExportAllSlots)
bus.registerService("org.test.Sink")


def spin(sec, until=lambda: False):
    end = time.time() + sec
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(0.02)


def js(code, k=[0]):
    k[0] += 1
    said.clear()
    s = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
    p = f"{N}/probe{k[0]}.js"
    open(p, "w").write(
        "function tell(v) { callDBus('org.test.Sink', '/', 'org.test.Sink', 'take', JSON.stringify(v));"
        " }\nconst our = workspace.windowList().filter(w => w.normalWindow);\n"
        + code
    )
    s.call("loadScript", p, p)
    s.call("start")
    spin(3, lambda: said)
    s.call("unloadScript", p)
    return json.loads(said[0]) if said else None


def windows():
    for _ in range(3):
        v = js(
            "tell(our.map(w => ({title: w.caption, at: [w.frameGeometry.x, w.frameGeometry.y,"
            " w.frameGeometry.width, w.frameGeometry.height], small: w.minimized, hidden: w.skipTaskbar,"
            " active: workspace.activeWindow === w})))"
        )
        if v is not None:
            return v
    return []


def call(*a):
    r = subprocess.run(
        ["busctl", "--user", "call", *a], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
    )
    wrong.append(r.stderr.strip())
    return r.returncode == 0


def click():
    call(items[-1], "/StatusNotifierItem", "org.kde.StatusNotifierItem", "Activate", "ii", "0", "0")


def ask(*a):
    return call("org.cactus.FanPilot", "/app", "org.cactus.FanPilot", *a)


def read(p):
    try:
        with open(p) as f:
            return f.read()
    except OSError:
        return ""


def check(name, ok, note=""):
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)


def inside():
    return [
        v
        for v in subprocess.run(
            ["pgrep", "-f", ROOT + "/lib/ui.py"], capture_output=True, text=True
        ).stdout.split()
        if f"NEST={N}" in read(f"/proc/{v}/environ")
    ]


def hw(**k):
    open(N + "/hw.new", "w").write(json.dumps(k))
    os.replace(N + "/hw.new", N + "/hw.json")


for v in ("run", "log", "bin"):
    os.mkdir(f"{N}/{v}")
open(f"{N}/bin/notify-send", "w").write(f'#!/bin/sh\necho "$@" >> {N}/notes\n')
os.chmod(f"{N}/bin/notify-send", 0o755)
env = dict(
    os.environ,
    PATH=f"{N}/bin:" + os.environ["PATH"],
    FP_RUN=f"{N}/run",
    FP_LOG=f"{N}/log",
    FP_CONF=f"{N}/conf.json",
    FP_SCREENS="/nonexistent",
    FP_OTHERS="/nonexistent",
    PYTHONDONTWRITEBYTECODE="1",
)
service = subprocess.Popen([sys.executable, "-B", ROOT + "/tests/service.py", N], env=env)


def fan():
    try:
        return json.loads(read(N + "/run/state.json"))
    except ValueError:
        return {}


def middle():
    call(items[-1], "/StatusNotifierItem", "org.kde.StatusNotifierItem", "SecondaryActivate", "ii", "0", "0")


def on():
    return service.poll() is None and time.time() - fan().get("t", 0) < 4


def run(*a):
    return subprocess.Popen([sys.executable, "-B", ROOT + "/lib/tray.py", *a], env=env)


def one():
    return len(windows()) == 1


notes = lambda: read(N + "/notes")
seen = lambda: read(os.environ["XDG_RUNTIME_DIR"] + "/fan-pilot-visible")


def foreign(what):
    s = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
    open(N + "/other.js", "w").write("1;")
    s.call("loadScript", N + "/other.js", "other") if what else s.call("unloadScript", "other")
    s.call("start")


if sys.argv[1] == "1":
    foreign(True)
    t = run()
    spin(12, one)
    spin(1.5)
    q = windows()
    check(
        "one window with our name, size and focus",
        len(q) == 1
        and q[0]["title"] == "Fan Pilot"
        and q[0]["at"][2:] == [1240, 740]
        and q[0]["active"],
        q,
    )
    check("one icon in the tray", len(items) == 1, items)
    check(
        "the user's own Konsole state is not touched",
        not os.path.exists(HOME + "/.local/state/konsolestaterc"),
    )
    foreign(False)
    spin(0.3)  # KWin now has a free number in the middle: a click must still reach the right script
    click()
    spin(1)
    q = windows()
    check(
        "a click on the icon hides the active window", q[0]["small"] and q[0]["hidden"] and seen() == "0", q
    )
    click()
    spin(1)
    q = windows()
    check(
        "a click brings it back",
        not q[0]["small"] and not q[0]["hidden"] and q[0]["active"] and seen() == "1",
        q,
    )
    js("our.forEach(w => w.closeWindow()); tell(1)")
    spin(5, lambda: not windows())
    spin(1)
    check(
        "closing removes only the window",
        not windows() and not inside() and t.poll() is None and len(items) == 1,
    )
    check("... and the fan is still steered", on())
    ask("placed", "s", "30,20,1100,640")
    click()
    spin(10, one)
    spin(1.5)
    q = windows()
    check("a click opens a new one, in the old place", len(q) == 1 and q[0]["at"] == [30, 20, 1100, 640], q)
    [os.kill(int(v), signal.SIGTERM) for v in inside()]
    spin(5, lambda: not windows())
    check("leaving with Q removes only the window", not windows() and t.poll() is None)
    r = run()
    r.wait(10)
    spin(10, one)
    spin(1)
    check("a second start opens the window", one() and len(items) == 1)
    r = run()
    r.wait(10)
    spin(1.5)
    check("a third start opens no second one", one())
    # a window that is slow to go must not trip the icon on its way out
    [os.kill(int(v), signal.SIGSTOP) for v in inside()]
    check("it answers before it goes", ask("quit"), wrong[-1])
    spin(9, lambda: t.poll() is not None)
    spin(0.5)
    check("leaving from the menu while the window is slow to go", t.poll() == 0, t.poll())
    [os.kill(int(v), signal.SIGCONT) for v in inside()]
    spin(4, lambda: not windows() and not inside())
    check("... no icon, no window, nothing left", not windows() and not inside(), (windows(), inside()))
    check("... and the fan is still steered", on())
else:
    t = run("--tray")
    spin(6, lambda: items)
    spin(1)
    check("--tray: an icon without a window", len(items) == 1 and not windows() and t.poll() is None)
    check("it will start after login", "--tray" in read(HOME + "/.config/autostart/fan-pilot.desktop"))
    r = run("--tray")
    r.wait(10)
    spin(1)
    check("a second --tray changes nothing", not windows() and len(items) == 1)
    check("silent while nothing happens", notes() == "", notes())
    middle()
    spin(3, lambda: fan().get("mode") == "max")
    check("the middle button: full speed", fan().get("mode") == "max", fan())
    spin(1)
    middle()
    spin(3, lambda: fan().get("mode") == "auto")
    check("... and back", fan().get("mode") == "auto", fan())
    hw(temp=93, load=100)
    spin(20, notes)
    check(
        "tells about the heat, without a sound",
        "Перегрев процессора" in notes() and "suppress-sound:true" in notes(),
        (notes(), fan()),
    )
    spin(4)
    check("... once", notes().count("Перегрев процессора") == 1, notes())
    n = notes()
    os.makedirs(HOME + "/.config", exist_ok=True)
    open(HOME + "/.config/fan-pilot.json", "w").write('{"animation": 1, "autostart": 0, "notify": 0}')
    hw(temp="gone")
    spin(9, lambda: fan().get("trouble") == "blind")
    spin(4)
    check("no notifications when they are switched off", fan().get("trouble") == "blind" and notes() == n, notes())
    hw()
    click()
    spin(10, one)
    spin(1)
    check("a click opens the window", one())
    os.kill(t.pid, signal.SIGKILL)
    spin(6, lambda: not windows())
    check("a crash of the icon leaves no invisible window behind", not windows() and not inside())
    check("the fan is still steered", on())
service.kill()
print("the end", flush=True)
