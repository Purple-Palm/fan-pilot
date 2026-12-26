"""Checks the icon and the window in an invisible KDE session of its own (own home, bus, screen and a pretended laptop):
the desktop, the settings and the fan of the user are not touched. Needs KDE Plasma.
python3 test_tray.py [1|2|3|4]: one of the parts; without a number all at the same time (about 30 s)."""

import json, os, re, shutil, signal, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUS = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
</busconfig>"""
if "NEST" not in os.environ:  # outside: build the session and start this file in it
    jobs = []
    for n in sys.argv[1:] or "1234":
        d = tempfile.mkdtemp(prefix="fp-tray-")
        s = d + "/home/.local/share"
        os.makedirs(d + "/rt", 0o700)
        os.chmod(d, 0o755)
        with open(d + "/bus.conf", "w") as f:
            f.write(BUS)
        for a, b in (("fan-pilot.desktop", "applications"), ("fanpilot.svg", "icons/hicolor/scalable/apps")):
            os.makedirs(f"{s}/{b}")
            shutil.copy(f"{ROOT}/share/{a}", f"{s}/{b}")
        with open(d + "/inner", "w") as f:
            f.write(f"#!/bin/sh\nexec {sys.executable} -B {os.path.abspath(__file__)} {n}\n")
        os.chmod(d + "/inner", 0o755)
        env = dict(
            PATH="/usr/local/bin:/usr/bin",
            LANG="C.UTF-8",
            HOME=d + "/home",
            XDG_RUNTIME_DIR=d + "/rt",
            XDG_CURRENT_DESKTOP="KDE",
            KDE_FULL_SESSION="true",
            KDE_SESSION_VERSION="6",
            XDG_SESSION_TYPE="wayland",
            NEST=d,
        )
        command = f"timeout -k 3 58 dbus-run-session --config-file={d}/bus.conf -- kwin_wayland --virtual --width 1366 --height 768"
        command += f" --no-lockscreen --no-global-shortcuts --socket fp-test --exit-with-session {d}/inner"
        with open(d + "/out", "w") as out:
            jobs.append((d, subprocess.Popen(command.split(), env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)))
    bad = 0
    for d, p in jobs:
        p.wait()
        with open(d + "/out", errors="replace") as f:
            t = f.read()
        print("\n".join(re.findall(r"^(?:PASS|FAIL|Traceback|  File|\w+Error).*", t, re.M)))
        if "the end" not in t:
            print("FAIL the session has ended too early:", t[-1500:])
        bad |= "the end" not in t or "FAIL" in t
        shutil.rmtree(d, ignore_errors=True)
    print("Проверки не пройдены" if bad else "Все проверки пройдены")
    sys.exit(bad)

from PyQt6.QtCore import QCoreApplication, QObject, pyqtClassInfo, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusInterface

N = os.environ["NEST"]
HOME = os.environ["HOME"]
PART = sys.argv[1]
app = QCoreApplication([])
bus = QDBusConnection.sessionBus()
items = []
said = []
wrong = []
notes = []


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


@pyqtClassInfo("D-Bus Interface", "org.freedesktop.Notifications")
class Notes(QObject):
    """Whoever shows the notifications on a real desktop."""

    ActionInvoked = pyqtSignal("uint", str)

    @pyqtSlot(str, "uint", str, str, str, "QStringList", "QVariantMap", int, result="uint")
    def Notify(self, who, old, art, title, text, buttons, hints, wait):
        notes.append(dict(who=who, title=title, text=text, buttons=buttons, hints=hints))
        return 7


@pyqtClassInfo("D-Bus Interface", "org.test.Sink")
class Sink(QObject):
    @pyqtSlot(str)
    def take(self, v):
        said.append(v)


panel, desk, sink = Panel(), Notes(), Sink()
X = QDBusConnection.RegisterOption
ALL = X.ExportAllSlots | X.ExportAllSignals | X.ExportAllProperties
if PART != "3":  # the third part is a desktop without a tray, such as GNOME
    bus.registerObject("/StatusNotifierWatcher", panel, ALL)
    bus.registerService("org.kde.StatusNotifierWatcher")
bus.registerObject("/org/freedesktop/Notifications", desk, ALL)
bus.registerService("org.freedesktop.Notifications")
bus.registerObject("/", sink, X.ExportAllSlots)
bus.registerService("org.test.Sink")


def spin(sec, until=lambda: False):
    end = time.time() + sec
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(0.02)


probes = iter(range(1000))


def js(code):
    said.clear()
    s = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
    p = f"{N}/probe{next(probes)}.js"
    with open(p, "w") as f:
        f.write(
            "function tell(v) { callDBus('org.test.Sink', '/', 'org.test.Sink', 'take', JSON.stringify(v)); }\n"
            "const our = workspace.windowList().filter(w => w.normalWindow);\n" + code
        )
    s.call("loadScript", p, p)
    s.call("start")
    spin(3, lambda: said)
    s.call("unloadScript", p)
    return json.loads(said[0]) if said else None


def every(v):
    """All dictionaries of properties in a menu."""
    if isinstance(v, dict) and "data" in v and "type" in v and not isinstance(v["data"], (dict, list)):
        return
    if isinstance(v, dict):
        if any(k in v for k in ("label", "visible", "enabled")):
            yield v
        for q in v.values():
            yield from every(q)
    elif isinstance(v, list):
        for q in v:
            yield from every(q)


def windows():
    for _ in range(3):
        v = js(
            "tell(our.map(w => ({title: w.caption, file: w.desktopFileName, size: [w.frameGeometry.width, w.frameGeometry.height],"
            " small: w.minimized, active: workspace.activeWindow === w})))"
        )
        if v is not None:
            return v
    return []


def call(*a):
    """The program may ask the panel something before it answers, so the panel must go on meanwhile."""
    r = subprocess.Popen(["busctl", "--user", "call", *a], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    spin(10, lambda: r.poll() is not None)
    wrong.append(r.communicate()[1].strip())
    return r.returncode == 0


def click(what="Activate"):
    call(items[-1], "/StatusNotifierItem", "org.kde.StatusNotifierItem", what, "ii", "0", "0")


def tell(*a):
    """What the icon answers, as busctl writes it."""
    return subprocess.run(["busctl", "--user", *a], capture_output=True, text=True).stdout


def read(p):
    try:
        with open(p) as f:
            return f.read()
    except OSError:
        return ""


def check(name, ok, note=""):
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)


def hw(**k):
    with open(N + "/hw.new", "w") as f:
        f.write(json.dumps(k))
    os.replace(N + "/hw.new", N + "/hw.json")


def prefs(**k):
    os.makedirs(HOME + "/.config", exist_ok=True)
    with open(HOME + "/.config/fan-pilot.json", "w") as f:
        f.write(json.dumps(dict(dict(animation=1, autostart=1, notify=1), **k)))


for v in ("run", "log"):
    os.mkdir(f"{N}/{v}")
env = dict(
    os.environ,
    FP_RUN=f"{N}/run",
    FP_LOG=f"{N}/log",
    FP_CONF=f"{N}/conf.json",
    FP_OTHERS="/nonexistent",
    PYTHONDONTWRITEBYTECODE="1",
)
if PART == "4":  # a computer whose fans can only be watched
    sys.path.insert(0, ROOT + "/tests")
    from sim import desktop

    env |= desktop(N, labels={1: "cpu_fan"})
service = subprocess.Popen([sys.executable, "-B", ROOT + "/tests/service.py", N], env=env)


def fan():
    try:
        return json.loads(read(N + "/run/state.json"))
    except ValueError:
        return {}


def on():
    return service.poll() is None and time.time() - fan().get("t", 0) < 4


def run(*a):
    return subprocess.Popen([sys.executable, "-B", ROOT + "/lib/tray.py", *a], env=env)


def one():
    return len(windows()) == 1


opened = lambda: os.path.exists(os.environ["XDG_RUNTIME_DIR"] + "/fan-pilot-visible")
close = lambda: js("our.forEach(w => w.closeWindow()); tell(1)")

if PART == "1":
    t = run()
    spin(12, one)
    spin(1.5)
    q = windows()
    check(
        "one window with our name, our picture in the taskbar, the usual size and the focus",
        [(v["title"], v["file"], v["size"], v["active"]) for v in q] == [("Fan Pilot", "fan-pilot", [1231, 722], True)],
        q,
    )
    check("one icon in the tray", len(items) == 1, items)
    check("the installer can see that the window is open", opened())
    click()
    spin(4, lambda: not windows())
    check("a click on the icon hides the active window", not windows() and t.poll() is None and opened(), windows())
    click()
    spin(4, one)
    spin(0.5)
    q = windows()
    check("a click brings it back to the front", len(q) == 1 and q[0]["active"], q)
    js("our.forEach(w => { w.frameGeometry = {x: 30, y: 20, width: 1100, height: 640}; }); tell(1)")
    spin(1)
    size = [v["size"] for v in windows()]
    close()
    spin(5, lambda: not windows())
    spin(0.5)
    check("closing removes only the window", not windows() and t.poll() is None and not opened())
    check("… and the fan is still steered", on())
    click()
    spin(10, one)
    spin(1)
    q = windows()
    check("a click opens a new one in the old size", [v["size"] for v in q] == size == [[1100, 640]], (q, size))
    close()
    spin(5, lambda: not windows())
    r = run()
    r.wait(10)
    spin(10, one)
    spin(1)
    check("a second start opens the window of the first", one() and len(items) == 1 and r.returncode == 0)
    r = run()
    r.wait(10)
    spin(1.5)
    check("a third start opens no second one", one())
    check("it answers before it goes", call("org.cactus.FanPilot", "/app", "org.cactus.FanPilot", "quit"), wrong[-1])
    spin(5, lambda: t.poll() is not None)
    spin(0.5)
    check("… no icon, no window, nothing left", t.poll() == 0 and not windows() and not opened(), (t.poll(), windows()))
    check("… and the fan is still steered", on())
elif PART == "2":
    t = run("--tray")
    spin(6, lambda: items)
    spin(1)
    check("--tray: an icon without a window", len(items) == 1 and not windows() and t.poll() is None)
    check("it will start after login", "fan-pilot-app --tray" in read(HOME + "/.config/autostart/fan-pilot.desktop"))
    r = run("--tray")
    r.wait(10)
    spin(1)
    check("a second --tray changes nothing", not windows() and len(items) == 1)
    check("silent while nothing happens", not notes, notes)
    click("SecondaryActivate")
    spin(3, lambda: fan().get("mode") == "max")
    check("the middle button: full speed", fan().get("mode") == "max", fan())
    spin(1)
    click("SecondaryActivate")
    spin(3, lambda: fan().get("mode") == "auto")
    check("… and back", fan().get("mode") == "auto", fan())
    hw(temp=93, load=100)
    spin(20, lambda: notes)
    check(
        "tells about the heat, without a sound",
        notes and notes[0]["title"].startswith("Перегрев процессора") and notes[0]["hints"].get("suppress-sound") is True,
        (notes, fan()),
    )
    spin(4)
    check("… once", len(notes) == 1, notes)
    desk.ActionInvoked.emit(7, "default")
    spin(10, one)
    check("a click on it opens the window", one())
    close()
    prefs(autostart=0, notify=0)
    hw(temp="gone")
    spin(9, lambda: fan().get("trouble") == "blind")
    spin(4)
    check("no notifications when they are switched off", fan().get("trouble") == "blind" and len(notes) == 1, notes)
    hw()
    click()
    spin(10, one)
    spin(1)
    check("a click on the icon opens the window", one())
    os.kill(t.pid, signal.SIGKILL)
    spin(6, lambda: not windows())
    check("a crash leaves nothing on the screen, and the fan is still steered", not windows() and on())
elif PART == "4":
    os.makedirs(HOME + "/.local/state", exist_ok=True)
    with open(HOME + "/.local/state/fan-pilot.json", "w") as f:
        f.write('{"window": [30, 20, 1100, 640]}')  # as the version in Konsole kept it
    t = run()
    spin(12, one)
    spin(1.5)
    q = windows()
    check("what an earlier version has kept does no harm", [v["size"] for v in q] == [[1231, 722]], q)
    v = json.loads(tell("--json=short", "get-property", items[-1], "/StatusNotifierItem", "org.kde.StatusNotifierItem", "ToolTip"))["data"][2:]
    check("nothing to steer: the icon tells temperature and speed, not a mode", "62 °C · 1\u202f240 об/мин" in "".join(v) and "Автомат" not in "".join(v), v)
    menu = tell("get-property", items[-1], "/StatusNotifierItem", "org.kde.StatusNotifierItem", "Menu").split('"')[1]
    v = tell("--json=short", "call", items[-1], menu, "com.canonical.dbusmenu", "GetLayout", "iias", "0", "--", "-1", "0")
    seen = [p["label"]["data"] for p in every(json.loads(v)) if "label" in p and p.get("visible", {}).get("data", True) and p.get("type", {}).get("data") != "separator"]
    check("… and its menu has no modes", [v.replace("_", "") for v in seen] == ["Открыть", "Выход"], (seen, v))
    click("SecondaryActivate")
    spin(1.5)
    check("… nor does the middle button do anything", fan().get("mode") == "auto" and not notes, (fan(), notes))
    t.terminate()
else:
    t = run()
    spin(12, one)
    spin(1)
    check("without a tray: the window is there", one() and not items)
    close()
    spin(5, lambda: not windows())
    spin(1)
    check("it goes on after the window is closed, because of the notifications", t.poll() is None and not windows())
    hw(temp=93, load=100)
    spin(20, lambda: notes)
    check("… and tells about the heat", bool(notes), fan())
    r = run()
    r.wait(10)
    spin(10, one)
    check("the next start opens the window again", one())
    t.terminate()
    t.wait(10)
    prefs(notify=0)
    t = run()
    spin(12, one)
    spin(1)
    close()
    spin(5, lambda: t.poll() is not None)
    check("without notifications it ends together with the window", t.poll() == 0, t.poll())
    check("… and the fan is still steered", on())
service.kill()
print("the end", flush=True)
