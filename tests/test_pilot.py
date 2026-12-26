"""Runs the engine on a pretended laptop; nothing here touches the real one.
python3 test_pilot.py [i/n]: a share of the tests, to run several at once."""

import itertools, json, os, random, socket, subprocess, sys, tempfile, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sim import ROOT, Fake, daily, desktop, fan, fp
import report

real = print
fp.print = lambda *a, **k: None


class Case:
    """A pilot on a pretended laptop with folders of its own."""

    def __init__(self, conf=None, **k):
        self.d = tempfile.TemporaryDirectory()
        self.conf = self.d.name + "/conf.json"
        if conf is not None:
            with open(self.conf, "w") as f:
                f.write(conf if isinstance(conf, str) else json.dumps(conf))
        self.hw = Fake(**k)
        self.p = fp.Pilot(self.hw, self.d.name + "/log", self.d.name + "/run", self.conf)
        self.p.hw.auto()
        self.rows = []

    def go(self, seconds, each=None):
        for _ in range(round(seconds)):
            self.hw.go(1)
            self.p.tick()
            s = self.state()
            self.rows.append(s)
            assert all(v in (None, "wake") or type(v) is int and 0 <= v <= 54 for _, v in self.hw.calls)
            if each:
                each(s)
        return self.rows[-round(seconds) :]

    def set(self, **k):
        self.p.change(k, "тест")

    def state(self):
        with open(self.d.name + "/run/state.json") as f:
            return json.load(f)

    def events(self, what=None):
        try:
            with open(self.d.name + "/log/log.jsonl") as f:
                r = [json.loads(l) for l in f]
        except OSError:
            r = []
        return [e for e in r if what in (None, e["what"])]


def raises(f, *a, **k):
    try:
        f(*a, **k)
    except ValueError:
        return True
    return False


def scale():
    """steps, curves and the line of safety"""
    v = [v for v, _ in fan.SCALE]
    r = list(fan.SPEEDS)
    ok = v == sorted(set(v)) and r == sorted(set(r)) and v[-1] == 54
    ok &= all(fan.step(x) == y for y, x in fan.SCALE)
    ok &= all(fan.SPEED[fan.step(x)] >= x - 50 for x in range(0, 5701, 10))
    ok &= fan.step(4500) == 52 and fan.step(9999) == 54 and fan.nearest(4900) == 4400 and fan.nearest(5100) == 5600
    c = ((40, 1000), (60, 3000))
    ok &= [fan.along(c, t) for t in (0, 40, 50, 60, 99)] == [1000, 1000, 2000, 3000, 3000]
    ok &= [round(fan.floor(t)) for t in (74.9, 75, 80, 85, 120)] == [0, 2700, 4200, 5700, 5700]
    for k in fan.CURVES.values():
        ok &= fan.tidy(k) == [list(p) for p in k] and k[-1][1] == fan.TOP
    return ok and fan.tidy(fan.OWN) is not None


def factory():
    """the factory automatic is left alone, even when it is hot"""
    c = Case(load=lambda t: 100)
    c.go(400)
    return c.hw.calls == [(0.0, None)] and c.state()["target"] is None and c.state()["mode"] == "auto"


def presets():
    """quiet is quieter than cool, both are safe, and neither twitches"""
    out = {}
    for m in ("quiet", "cool"):
        c = Case(dict(mode=m), load=daily)
        r = c.go(1800)[200:]
        out[m] = sum(s["rpm"] for s in r) / len(r)
        way = [q for q, _ in itertools.groupby((s["target"] for s in r))]
        flips = sum((a < b) != (b < d) for a, b, d in zip(way, way[1:], way[2:]))
        out[m + "!"] = flips / (len(r) / 60), max(s["temp"] for s in r)
    ok = out["quiet"] < out["cool"] - 700 and out["quiet!"][0] < 2 and out["cool!"][0] < 2 and out["quiet!"][1] < 86
    return ok or real("    ", out)


def worst():
    """full load and the slowest wish: the line of safety holds the temperature"""
    ok = True
    for conf in (dict(mode="manual", rpm=0), dict(mode="quiet"), dict(mode="curve", curve=[[30, 0], [95, 0]])):
        c = Case(conf, load=lambda t: 100 if t > 60 else 3)
        r = c.go(600)
        ok &= max(s["temp"] for s in r) < 88 and all(s["target"] >= s["floor"] - 50 for s in r)
        ok &= conf["mode"] != "manual" or r[50]["rpm"] == 0
    return ok


def at_once():
    """modes, the maximum and a speed by hand act in the same second"""
    c = Case()
    c.go(20)
    c.set(mode="max")
    a = c.go(1)[0]["target"]
    c.set(mode="manual", rpm=1200)
    b = c.go(1)[0]["target"]
    c.set(rpm=3500)
    d = c.go(1)[0]["target"]
    c.set(mode="auto")
    e = c.go(1)[0]["target"]
    modes = [(r["mode"], r["who"]) for r in c.events("mode")]
    return [a, b, d, e] == [5700, 1200, 3500, None] and modes == [("max", "тест"), ("manual", "тест"), ("auto", "тест")]


def gently():
    """a curve follows a sudden load within seconds and calms down slowly"""
    c = Case(dict(mode="cool"), load=lambda t: 100 if 100 < t < 160 else 4)
    r = c.go(400)
    up = next(i for i, s in enumerate(r) if i > 100 and s["target"] > r[95]["target"] + 500) - 100
    top = max(s["target"] for s in r)
    down = next(i for i, s in enumerate(r) if i > 162 and s["target"] < top - 500) - 160
    fall = max(a["target"] - b["target"] for a, b in zip(r[161:], r[162:]))
    ok = up <= 8 and down >= 5 and fall <= 1200  # the fan itself has nothing between 5600 and 4400
    return ok or real("    ", up, down, fall, top)


def naps():
    """a sleeping controller is woken after three seconds and then follows"""
    c = Case(dict(mode="manual", rpm=2300), naps=[(30, 140), (200, 290)])
    c.go(40)
    c.set(rpm=4400)
    r = c.go(12)
    woke = [t for t, v in c.hw.calls if v == "wake"]
    ok = len(woke) == 1 and 42 <= woke[0] <= 45 and r[-1]["rpm"] == 4400 and r[-1]["asleep"] is None
    ok &= any(s["asleep"] is not None for s in r) and len(c.events("asleep")) == 1 and r[-1]["wakes"] == 1
    c.go(300)  # the second nap does no harm: nothing has to change
    return ok and len([v for _, v in c.hw.calls if v == "wake"]) == 1


def deaf():
    """if it cannot be woken, that is said, and it goes on trying"""
    c = Case(dict(mode="manual", rpm=2300), naps=[(20, 160)], wakes=False)
    c.go(30)
    c.set(rpm=5000)
    r = c.go(100)
    tries = [t for t, v in c.hw.calls if v == "wake"]
    ok = r[-1]["asleep"] > 90 and "Invalid" in r[-1]["wake_error"] and 5 <= len(tries) <= 12
    ok &= len(c.events("deaf")) == 1
    c.go(60)
    return ok and c.state()["asleep"] is None and c.state()["rpm"] == 5600


def lazy():
    """hot, and the factory automatic asleep at a low speed: woken too"""
    c = Case(load=lambda t: 100 if t > 30 else 3, naps=[(25, 600)])
    c.go(400)
    woke = [t for t, v in c.hw.calls if v == "wake"]
    return bool(woke) and c.state()["rpm"] > 3500 and all(v != 1 for _, v in c.hw.calls)


def nonsense():
    """single wrong readings change nothing, a real jump is believed after two"""
    wrong = {50: 0, 51: -49, 90: 99, 120: 7}
    c = Case(dict(mode="cool"), odd=lambda s: wrong.get(round(s)))
    r = c.go(200)
    ok = max(s["temp"] for s in r) < 60 and min(s["temp"] for s in r) > 30
    ok &= max(abs(a["target"] - b["target"]) for a, b in zip(r[20:], r[21:])) <= 400
    c = Case(dict(mode="cool"), odd=lambda s: 85 if s > 50 else None)
    r = c.go(60)
    return ok and r[50]["temp"] < 60 and r[53]["temp"] == 85 and r[55]["target"] == 5700


def blind():
    """no sensor: the firmware takes over, and gives back when it returns"""
    c = Case(dict(mode="manual", rpm=1500), odd=lambda s: "gone" if 30 < s < 80 else None)
    r = c.go(120)
    ok = r[32]["target"] == 1500 and r[40]["target"] is None and r[40]["trouble"] == "blind"
    return ok and r[-1]["target"] == 1500 and r[-1]["trouble"] is None and len(c.events("blind")) == 1


def asking():
    """another program asks for a faster fan"""
    c = Case(dict(mode="quiet"))
    slow = c.go(30)[-1]["target"]
    c.p.ask("overdrive", 3500, 10)
    r = c.go(20)
    ok = slow < 2000 and r[0]["target"] == 3500 and r[8]["target"] == 3500 and r[-1]["target"] < 2000
    ok &= r[0]["asks"] == [dict(who="overdrive", rpm=3500, left=9.0)] and r[-1]["asks"] == []
    c.set(mode="auto")  # the factory automatic lends the fan and gets it back
    c.go(5)
    c.p.ask("overdrive", 3500, 10)
    r = c.go(20)
    ok &= r[0]["target"] >= 3500 and r[-1]["target"] is None and c.hw.calls[-1][1] is None
    c.p.ask("overdrive", 3500, 10)
    c.go(2)
    c.p.ask("overdrive", 0, 0)
    ok &= c.go(1)[0]["target"] is None
    c.set(mode="manual", rpm=5000)
    c.p.ask("a", 1000, 60)
    ok &= c.go(1)[0]["target"] == 5600  # a lower wish slows nothing down
    for i in range(15):
        c.p.ask(f"x{i}", 100, 60)
    ok &= raises(c.p.ask, "one too many", 100, 60)
    for a in (("", 1, 1), ("a", -1, 1), ("a", 1, 61), ("a", "x", 1), ("a", True, 1), (5, 1, 1), ("a\n", 1, 1), ("a" * 41, 1, 1), ("a", float("nan"), 1), ("a", 1, float("nan"))):
        ok &= raises(c.p.ask, *a)
    return ok


def limits():
    """nothing unsafe or senseless gets into the settings"""
    c = Case()
    bad = (
        dict(mode="turbo"), dict(mode=5), dict(mode=["max"]), dict(rpm=-1), dict(rpm=5701), dict(rpm=True), dict(rpm=2000.0), dict(rpm="2000"),
        dict(pace=3), dict(guard=81), dict(guard=64), dict(keep=2), dict(what=1), dict(cmd="x"),
        dict(curve=[]), dict(curve=[[40, 1000]]), dict(curve=[[40, 1000], [40, 2000]]), dict(curve=[[50, 1000], [40, 2000]]),
        dict(curve=[[40, 2000], [50, 1000]]), dict(curve=[[29, 0], [50, 1000]]), dict(curve=[[40, 0], [96, 1000]]),
        dict(curve=[[40, 0], [90, 5800]]), dict(curve=[[i, i] for i in range(40, 49)]), dict(curve="abc"), dict(curve=[[1, 2, 3]]),
        dict(curve=[[40, float("inf")], [50, 1]]), dict(curve={"a": 1}), dict(curve=None),
    )
    before = json.dumps(c.p.set_up)
    ok = all(raises(c.p.change, b) for b in bad) and json.dumps(c.p.set_up) == before
    ok &= raises(c.p.change, dict(mode="max", rpm=-5)) and c.p.set_up["mode"] == "auto"  # all or nothing
    for text in ("", "null", "[]", "{", '{"mode": 5, "rpm": "x", "curve": [[1]], "pace": 99, "guard": -3}', "\0" * 50):
        s = Case(text).p.set_up
        ok &= s["mode"] == "auto" and s["rpm"] == 2500 and s["curve"] == [list(v) for v in fan.OWN]
        ok &= s["guard"] in (65, 75) and s["pace"] in (1, 2)
    return ok


def anything():
    """random wishes at random temperatures: always a known command, never below the line of safety"""
    r = random.Random(5)
    ok = True
    for _ in range(6):
        heat = [r.choice((0, 5, 30, 60, 100)) for _ in range(20)]
        c = Case(load=lambda t: heat[int(t / 20) % 20], naps=[(r.randrange(300), r.randrange(300, 400))])
        for _ in range(60):
            k = r.randrange(6)
            if k == 0:
                c.set(mode=r.choice(list(fan.MODES)))
            elif k == 1:
                c.set(rpm=r.randrange(5701))
            elif k == 2:
                t = sorted(r.sample(range(30, 96), r.randrange(2, 9)))
                c.set(curve=[[a, b] for a, b in zip(t, sorted(r.randrange(5701) for _ in t))])
            elif k == 3:
                c.p.ask("x", r.randrange(6000), r.randrange(61))
            elif k == 4:
                c.set(pace=r.randrange(3), guard=r.randrange(65, 81))
            for s in c.go(r.randrange(1, 9)):
                ok &= s["target"] is None and s["mode"] == "auto" or s["target"] is not None and s["target"] >= s["floor"] - 50
    return ok


def meddling():
    """somebody else changes the fan, or the laptop has slept: put right within seconds"""
    c = Case(dict(mode="manual", rpm=3000))
    c.go(20)
    c.hw.taken, c.hw.wanted = 0, 255
    a = c.go(3)
    ok = c.hw.taken == 1 and c.hw.wanted == fan.step(3000)
    c.hw.wanted = 9
    c.go(3)
    ok &= c.hw.wanted == fan.step(3000)
    c.set(mode="auto")
    c.go(10)
    c.hw.taken, c.hw.wanted = 1, 3
    c.go(3)
    c.hw.t += 30000  # a night in the bag
    c.go(3)
    return ok and c.hw.taken == 0 and c.state()["target"] is None


def saving():
    """a slider moves the fan at once and is written to the disk once"""
    c = Case(dict(mode="manual", rpm=2000))
    writes = []
    old = fp.put
    fp.put = lambda p, *a, **k: (writes.append(p), old(p, *a, **k))
    try:
        for v in range(2000, 4000, 200):
            c.set(rpm=v)
            c.go(1)
        c.go(10)
        n = sum(p == c.conf for p in writes)
        with open(c.conf) as f:
            kept = json.load(f)
        c.set(rpm=1000)
        c.go(1)
        c.p.leave()
        with open(c.conf) as f:
            last = json.load(f)
    finally:
        fp.put = old
    again = fp.Pilot(Fake(), c.d.name + "/log", c.d.name + "/run", c.conf).set_up
    with open(c.conf, "w") as f:
        json.dump(dict(last, keep=0), f)
    fresh = fp.Pilot(Fake(), c.d.name + "/log", c.d.name + "/run", c.conf).set_up
    return (n <= 4 and kept["rpm"] == 3800 and last["rpm"] == 1000 and again["mode"] == "manual" and again["rpm"] == 1000
            and fresh["mode"] == "auto" and fresh["rpm"] == 1000 or real("    ", n, kept, last))


def standing():
    """a fan that does not turn is reported, once"""
    c = Case(dict(mode="manual", rpm=3000), stuck=True)
    c.hw.rpm = c.hw.shown = 0
    r = c.go(60)
    ok = r[-1]["trouble"] == "still" and len(c.events("still")) == 1
    c.hw.stuck = False
    r = c.go(20)
    return ok and r[-1]["trouble"] is None and len(c.events("turns")) == 1


def heat():
    """overheating gets into the journal with its top and its length"""
    c = Case(load=lambda t: 100, odd=lambda s: 93.0 if 60 < s < 100 else 70.0)
    r = c.go(130)
    e = c.events("cooled")
    return len(c.events("hot")) == 1 and len(e) == 1 and e[0]["top"] == 93 and 30 <= e[0]["seconds"] <= 45 and r[80]["hot"] and not r[-1]["hot"]


def braking():
    """hot and slower than allowed under full load: that is said, and not when it is merely idle or cool"""
    c = Case(dict(mode="quiet"), load=lambda t: 100 if 30 < t < 300 else 5, watts=22)
    r = c.go(400)
    hot = [s["cap"] for s in r if s["temp"] > 77 and s["load"] == 100]
    c = Case(dict(mode="max"), load=lambda t: 100)
    cool = {s["cap"] for s in c.go(200)}
    return sum(v == 2300 for v in hot) > len(hot) * 0.8 > 5 and not r[20]["cap"] and not r[-1]["cap"] and cool == {0}


def records():
    """history every five seconds, only the last twelve hours; the journal does not grow without end"""
    c = Case(dict(mode="quiet"))
    c.go(61)
    fan.RUN, old = c.d.name + "/run", fan.RUN
    try:
        h = fan.history()
        ok = 11 <= len(h) <= 13 and h[0][5] == "quiet" and 40 <= h[-1][0] - h[0][0] <= 61
        path = c.d.name + "/run/history.csv"
        now = c.hw.now()
        with open(path, "w") as f:
            f.writelines(f"{now - 14 * 3600 + i * 5:.0f},50.0,2000,,5,auto\n" for i in range(14 * 720))
        c.p.forget(path, now)
        h = fan.history()
        ok &= abs(len(h) - 12 * 720) < 5 and now - h[0][0] <= fp.KEEP
    finally:
        fan.RUN = old
    for i in range(6000):
        c.p.note("error", text="x" * 100)
    size = sum(os.path.getsize(c.d.name + "/log/" + n) for n in os.listdir(c.d.name + "/log"))
    return ok and size < 900_000


def counting():
    """every day is counted: how warm it was and how fast the fan turned; three days are kept, also over a restart"""
    c = Case(dict(mode="manual", rpm=3000), load=lambda s: 60, naps=((100, 160),), wakes=False)
    path = c.d.name + "/log/days.json"

    def later(s):
        c.hw.t, c.hw.t0 = c.hw.t + s, c.hw.t0 + s

    day = lambda: time.strftime("%F", time.localtime(c.hw.t))
    later(86400 - 330 - (c.hw.t - time.mktime((*time.localtime(c.hw.t)[:3], 0, 0, 0, 0, 0, -1))))  # shortly before midnight
    c.go(50)
    ok, one = not os.path.exists(path) or len(fan.days(c.p.log)) == 1, day()
    c.go(60)
    c.set(rpm=2000)  # while the controller sleeps
    c.go(215)
    a = fan.days(c.p.log)[one]
    ok &= list(a["mode"]) == ["manual"] and a["load"] == {"60": sum(a["mode"].values())} and 300 <= a["load"]["60"] <= 331
    ok &= a["fans"]["own"]["3000"] > 100 < a["fans"]["own"]["2000"] and abs(sum(a["temp"].values()) - a["load"]["60"]) < 1 and 30 < a["signs"]["asleep"] < 60
    c.go(100)
    two = day()
    c.p.leave()
    before = fan.days(c.p.log)
    c.p = fp.Pilot(c.hw, c.d.name + "/log", c.d.name + "/run", c.conf)
    c.go(60)
    c.p.leave()
    ok &= two > one and list(before) == [one, two] and 50 < fan.days(c.p.log)[two]["load"]["60"] - before[two]["load"]["60"] < 65
    for _ in range(2):
        later(86400)
        c.go(20)
    c.p.leave()
    ok &= len(fan.days(c.p.log)) == 3 and one not in fan.days(c.p.log)
    later(-9e8)  # the battery of the clock is empty
    c.go(20)
    later(9e8)
    c.go(20)
    c.p.leave()
    ok &= len(fan.days(c.p.log)) == 3 and list(fan.days(c.p.log))[-1] == day()
    for text in "", "[]", "null", '{"2026-12-26": []}', '{"2026-12-26": {"temp": 5}}', '{"2026-12-26": {"temp": {"x": 1}, "load": {}, "mode": {}, "signs": {}, "fans": {}}}':
        with open(path, "w") as f:
            f.write(text)
        ok &= fan.days(c.p.log) == {}
        fp.Pilot(c.hw, c.d.name + "/log", c.d.name + "/run", c.conf).tick()
    return ok


def telling():
    """the report: fans with their models, days in few numbers, what went wrong; nothing about people and programs"""
    old = fan.RUN, fan.LOG, fan.state, report.PREFS, fp.HWMON, fp.DMI
    c = Case(dict(mode="quiet"), load=daily, odd=lambda s: 93.0 if 60 < s < 100 else None, naps=((200, 230),))
    c.go(150)
    c.p.ask("Тайная программа", 4000, 5)
    c.set(mode="cool")
    c.go(450)
    c.p.note("error", text="OSError: [Errno 5] Input/output error")
    c.p.remember(c.hw.now())
    try:
        fan.RUN, fan.LOG, fan.state = c.d.name + "/run", c.d.name + "/log", c.state
        report.PREFS = c.d.name + "/prefs.json"
        r = report.report()
        d = r["days"][max(r["days"])]
        ok = r["running"] and r["steers"] and [f["model"] for f in r["fans"]] == ["HP 925012-001"] and set(d["modes"]) == {"quiet", "cool"}
        ok &= d["temp"]["low"] < d["temp"]["mean"] < d["temp"]["high"] == 93 and abs(sum(d["temp"]["minutes"].values()) - 10) < 0.5
        ok &= d["fans"]["own"]["low"] < d["fans"]["own"]["mean"] < d["fans"]["own"]["high"] <= 5700 and d["hours"] == 0.2 and d["signs"]["hot"] > 0.4
        ok &= r["events"]["asleep"]["times"] == 1 and r["events"]["asleep"]["seconds"] > 0 and len(r["errors"]) == 1 and "Errno 5" in r["errors"][0]
        ok &= "Тайная" not in json.dumps(r, ensure_ascii=False) and "тест" not in json.dumps(r, ensure_ascii=False)

        there = desktop(c.d.name, labels={1: "cpu_fan"})
        fp.HWMON, fp.DMI = there["FP_HWMON"], there["FP_DMI"]
        with tempfile.TemporaryDirectory() as e:
            p = fp.Pilot(fp.Computer(), e + "/log", e + "/run", e + "/conf.json")
            now = time.time()
            p.hw.now = lambda: now
            for _ in range(400):
                now += 1
                p.tick()
            ids = [f["id"] for f in p.picture()["fans"]]
            with open(report.PREFS, "w") as f:
                json.dump(dict(fans={ids[0]: "noctua-nf-a14", ids[1]: 11, ids[2]: "nonsense", ids[3]: None}), f)
            fan.LOG, fan.state = e + "/log", p.picture
            r = report.report()
            ok &= [f["model"] for f in r["fans"]] == ["Noctua NF-A14", "Осевой, 11 лопастей"] + [None] * 6 and r["steers"] is False and r["sensor"] == "k10temp"
            ok &= len(r["days"][max(r["days"])]["fans"]) == 8 and len(json.dumps(r)) < 9000
            env = dict(os.environ, FP_RUN=e + "/run", FP_LOG=e + "/log", HOME=e)
            run = subprocess.run([ROOT + "/bin/fan-pilot", "report", "--json"], env=env, capture_output=True, text=True)
            ok &= not run.returncode and run.stdout.count("\n") == 1 and json.loads(run.stdout)["days"] == r["days"]
            env.update(FP_LOG=e + "/nothing", FP_RUN=e + "/nothing")
            run = subprocess.run([ROOT + "/bin/fan-pilot", "report"], env=env, capture_output=True, text=True)
            r = json.loads(run.stdout)
        return ok and not run.returncode and r["running"] is False and not r["fans"] + r["errors"] and not r["days"]
    finally:
        fan.RUN, fan.LOG, fan.state, report.PREFS, fp.HWMON, fp.DMI = old


def talking():
    """the socket: wishes, answers, rude visitors"""
    c = Case(clock=time.time)
    stop = []
    t = threading.Thread(target=lambda: c.p.run(lambda: bool(stop)), daemon=True)
    old, fan.RUN = fan.RUN, c.d.name + "/run"
    try:
        t.start()
        end = time.time() + 5
        while not fan.state() and time.time() < end:
            time.sleep(0.05)
        path = fan.RUN + "/control"

        def raw(b, close=True):
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(4)
                s.connect(path)
                s.sendall(b)
                if close:
                    s.shutdown(socket.SHUT_WR)
                return s.recv(65536)

        a = time.time()
        r = fan.send(cmd="set", mode="max", who="окно")
        while (fan.state() or {}).get("target") != 5700 and time.time() < a + 3:
            time.sleep(0.005)
        quick = time.time() - a
        ok = r["ok"] and r["settings"]["mode"] == "max" and quick < 0.3
        ok &= not fan.send(cmd="set", mode="turbo")["ok"] and not fan.send(cmd="fly")["ok"]
        ok &= fan.send(cmd="ask", who="overdrive", rpm="60%", seconds=10)["ok"]
        ok &= fan.send(cmd="state")["state"]["asks"][0]["rpm"] == 3420
        for b in (b"", b"\n", b"{", b"[1]\n", b"\xff\xfe\n", b"null\n", b"[" * 5000 + b"\n", b"x" * 20000, b'{"cmd": "ask"}\n', b'{"cmd":"ask","who":"a","rpm":"%","seconds":1}\n', b'{"cmd":"set","\\ud800":1}\n'):
            try:
                ok &= not json.loads(raw(b))["ok"]
            except (OSError, ValueError):
                pass  # hung up on: also an answer
        sleepy = socket.socket(socket.AF_UNIX)
        sleepy.connect(path)  # says nothing at all
        before = fan.state()["t"]
        time.sleep(1.6)
        ok &= fan.state()["t"] > before  # the fan does not wait for it
        ok &= fan.send(cmd="set", mode="auto")["ok"]
        sleepy.close()
        stop.append(1)
        c.p.poke.set()
        t.join(3)
        c.p.leave()
        return (ok and not t.is_alive() and not os.path.exists(path) and fan.state() is None and c.hw.taken == 0) or real("    ", quick)
    finally:
        fan.RUN = old


def set_back():
    """the clock is set back an hour: the controller is still woken, and a wish does not last an hour longer"""
    c = Case(dict(mode="manual", rpm=3000), naps=((60, 200),))
    c.go(50)
    c.p.ask("x", 5000, 20)
    c.hw.t, c.hw.t0 = c.hw.t - 3600, c.hw.t0 - 3600
    a = c.go(8)
    b = c.go(20)
    c.set(rpm=2000)  # while it sleeps
    d = c.go(12)
    return a[-1]["asks"] and a[-1]["target"] >= 5000 and not b[-1]["asks"] and c.p.wakes >= 1 and abs(d[-1]["rpm"] - 2000) < 300 or real("    ", a[-1]["asks"], b[-1]["asks"], c.p.wakes, d[-1]["rpm"])


def failing():
    """an error now and then is survived, a lasting one gives the fan back"""
    c = Case(dict(mode="manual", rpm=3000), clock=time.time)
    c.hw.refuses = 2
    look, n = c.hw.look, []

    def flaky():
        n.append(1)
        if len(n) in (2, 3):
            raise OSError("Input/output error")
        if len(n) > 5:
            raise OSError("gone")
        return look()

    c.hw.look = flaky
    c.p.hw.auto = lambda f=c.hw.auto: f() if not c.hw.refuses else None
    c.hw.refuses = 0
    c.p.period = 0.1
    end = time.time() + 5
    try:
        c.p.run(lambda: time.time() > end)
        return False
    except OSError:
        c.p.leave()
    e = c.events("error")
    return c.hw.taken == 0 and len(e) == 2 and "gone" in e[1]["text"] and not os.path.exists(c.d.name + "/run/state.json")


def strangers():
    """an unknown laptop gets no command at all"""
    old = fp.dmi
    fp.dmi = lambda n: dict(sys_vendor="ACME", board_name="1234", product_name="Roadrunner")[n]
    try:
        try:
            fp.Laptop()
            return False
        except SystemExit as e:
            ok = "Roadrunner" in str(e) and "команды кулеру не отправляются" in str(e)
        fp.dmi = lambda n: ""
        return ok and "модель неизвестна" in fp.stranger()
    finally:
        fp.dmi = old


def everyone():
    """all fans of a computer, whatever their drivers say"""
    with tempfile.TemporaryDirectory() as d:
        old = fp.HWMON
        fp.HWMON = desktop(d, labels={1: "cpu_fan", 5: "pump"})["FP_HWMON"]
        try:
            f = fp.Fans()
            a = f.look(0)
            ok = [v["rpm"] for v in a] == [1240, 890, 910, 870, 0, 640, 650, 0, 2100, 1530] and [v["top"] for v in a] == [None] * 9 + [3300]
            ok &= [v["empty"] for v in a] == [False] * 7 + [True] + [False] * 2  # a label means that there is something
            ok &= len({v["id"] for v in a}) == 10 and fan.first(a)["label"] == "cpu_fan" and fan.first(a[1:])["rpm"] == 2100
            put = lambda name, text: open(f"{fp.HWMON}/hwmon1/{name}", "w").write(text)
            put("fan8_input", "700\n")
            ok &= f.look(1)[7]["empty"] is False
            put("fan8_input", "0\n")
            put("fan1_input", "nonsense")
            put("fan2_input", "-5")
            os.remove(fp.HWMON + "/hwmon1/fan3_input")
            a = f.look(2)
            ok &= [v["rpm"] for v in a[:3]] == [None, 0, None] and a[7]["empty"] is False  # it has turned before
            ok &= len(f.look(29)) == 10 and len(f.look(31)) == 9  # looked for again twice a minute
            os.rename(fp.HWMON + "/hwmon1", fp.HWMON + "/hwmon7")
            return ok and [v["id"] for v in f.look(62)][-1] == a[8]["id"] and f.look(63)[-1]["rpm"] == 2100 and not fp.Fans(("nct6798", "amdgpu")).look(0)
        finally:
            fp.HWMON = old


def watching():
    """on an unknown computer the fans are only watched"""
    with tempfile.TemporaryDirectory() as d:
        old = fp.HWMON, fp.DMI
        there = desktop(d)
        fp.HWMON, fp.DMI = there["FP_HWMON"], there["FP_DMI"]
        try:
            hw = fp.Computer()
            with open(d + "/conf.json", "w") as f:
                json.dump(dict(mode="max", rpm=3000), f)
            p = fp.Pilot(hw, d + "/log", d + "/run", d + "/conf.json")
            t = [time.time()]
            hw.now = lambda: t[0]
            for i in range(20):
                t[0] += 1
                p.tick()
            s = json.load(open(d + "/run/state.json"))
            ok = s["steers"] is False and s["mode"] == "auto" and s["target"] is None and s["temp"] == 61.5 and s["trouble"] is None and s["rpm"] == 2100
            ok &= len(s["fans"]) == 10 and s["machine"] == dict(vendor="ACME", product="Roadrunner", board="1234", portable=False)
            ok &= raises(p.change, dict(mode="max")) and raises(p.ask, "x", 3000, 10) and "Наблюдение" in p.brief()
            with open(fp.HWMON + "/hwmon0/temp1_input", "w") as f:
                f.write("99000")
            for i in range(20):
                t[0] += 1
                p.tick()
            ok &= json.load(open(d + "/run/state.json"))["hot"] is True
            os.remove(fp.HWMON + "/hwmon0/temp1_input")  # no sensor at all
            for i in range(20):
                t[0] += 1
                p.tick()
            s = json.load(open(d + "/run/state.json"))
            p.leave()
            with open(d + "/conf.json") as f:
                return ok and s["temp"] is None and s["trouble"] is None and json.load(f)["mode"] == "max"
        finally:
            fp.HWMON, fp.DMI = old


def talks():
    """every event has words"""
    many = dict(mode="quiet", rpm=3000, temp=91.4, seconds=125, top=95, who="overdrive", text="x")
    ok = True
    for w in "start stop mode hot cooled ask asleep deaf still turns blind sees error new".split():
        for more in {}, dict(mode=None, steers=False, rpm=None if w == "hot" else 0):  # and of a computer that is only watched
            a, b = fan.words(dict(many, what=w, **more))
            ok &= bool(a) and "None" not in a + b and "{" not in b
    return ok and fan.num(5700) == "5\u202f700" and fan.lasted(61 * 100) == "1 ч 42 мин"


TESTS = [scale, factory, presets, worst, at_once, gently, naps, deaf, lazy, nonsense, blind, asking, limits, anything, meddling,
         saving, standing, heat, braking, records, counting, telling, talking, set_back, failing, strangers, everyone, watching, talks]
i, n = map(int, next((a for a in sys.argv[1:] if "/" in a), "0/1").split("/"))
only = [a for a in sys.argv[1:] if "/" not in a]
bad = 0
for t in TESTS[i::n]:
    if only and t.__name__ not in only:
        continue
    a = time.time()
    try:
        ok = bool(t())
    except Exception as e:
        import traceback

        traceback.print_exc()
        ok = False
    bad += not ok
    real("PASS" if ok else "FAIL", f"{t.__name__}: {t.__doc__}", f"({time.time() - a:.1f} s)" if time.time() - a > 2 else "", flush=True)
sys.exit(bool(bad))
