"""What is known about the fan, shared by the service, the window and the icon: its speeds, the modes, the line of safety,
the settings with their limits, and how to talk to the service.
"""

import json, os, re, socket, time

RUN = os.environ.get("FP_RUN", "/run/fan-pilot")
LOG = os.environ.get("FP_LOG", "/var/log/fan-pilot")

# What the controller makes of a number, measured on 2026-12-25: command, revolutions per minute. The fan has nothing between
# 4400 and 5600. Above 54 it turns slower again, so nothing higher is ever sent.
SCALE = (
    (0, 0),
    (3, 500),
    (6, 800),
    (9, 1200),
    (12, 1500),
    (15, 1700),
    (17, 1800),
    (18, 1900),
    (20, 2000),
    (21, 2100),
    (22, 2200),
    (24, 2300),
    (25, 2400),
    (26, 2500),
    (29, 2600),
    (32, 2700),
    (33, 2900),
    (34, 3000),
    (36, 3100),
    (38, 3300),
    (39, 3400),
    (40, 3500),
    (41, 3700),
    (42, 3800),
    (43, 3900),
    (45, 4100),
    (46, 4200),
    (47, 4300),
    (50, 4400),
    (52, 5600),
    (54, 5700),
)
SPEEDS = tuple(r for _, r in SCALE)
SPEED = dict(SCALE)
TOP = SPEEDS[-1]

MODES = dict(
    auto="Автоматический",
    quiet="Тихий",
    cool="Усиленный",
    max="Максимальный",
    manual="Ручной",
    curve="По кривой",
)
# temperature of the processor, revolutions per minute; straight lines in between
CURVES = dict(
    quiet=((45, 1200), (60, 1800), (70, 2600), (78, 3700), (85, TOP)),
    cool=((40, 2500), (50, 3400), (60, 4400), (68, TOP)),
)
OWN = ((40, 1500), (55, 2300), (65, 3100), (75, 4200), (85, TOP))
# how the fan follows a curve: seconds of averaging while it gets warmer and cooler, then revolutions per second up and down
PACE = ((1.5, 8, 1500, 300), (4, 20, 800, 120), (8, 45, 400, 60))

# name: default, lowest, highest. The limits are here, on the side of the service, so no window can ask for something unsafe.
LIMITS = dict(rpm=(2500, 0, TOP), pace=(1, 0, 2), guard=(75, 65, 80), keep=(1, 0, 1))
HEAT = 30, 95  # the temperatures a curve may speak of
POINTS = 2, 8


def step(rpm):
    """The lowest command that gives this speed."""
    return next((v for v, r in SCALE if r >= rpm - 50), SCALE[-1][0])


def nearest(rpm):
    return min(SPEEDS, key=lambda r: abs(r - rpm))


def along(points, t):
    """The speed a curve wants at this temperature."""
    if t <= points[0][0]:
        return points[0][1]
    for (a, x), (b, y) in zip(points, points[1:]):
        if t <= b:
            return x + (y - x) * (t - a) / (b - a)
    return points[-1][1]


def floor(t, guard=75):
    """The line of safety: nobody gets a slower fan than this. Full speed ten degrees above its beginning."""
    return 0 if t < guard else min(TOP, 2700 + (TOP - 2700) * (t - guard) / 10)


def tidy(points):
    """A curve somebody has sent, or None if it is not one: temperatures rise, speeds do not fall."""
    try:
        p = [(int(t), int(r)) for t, r in points]
    except (TypeError, ValueError, OverflowError):
        return None
    ok = (
        POINTS[0] <= len(p) <= POINTS[1]
        and all(HEAT[0] <= t <= HEAT[1] and 0 <= r <= TOP for t, r in p)
        and all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(p, p[1:]))
    )
    return [list(v) for v in p] if ok else None


def settings(d=None):
    """All settings; whatever is missing or makes no sense in `d` gets its default."""
    d = d if isinstance(d, dict) else {}
    s = {
        k: max(lo, min(hi, d[k])) if type(d.get(k)) is int else v for k, (v, lo, hi) in LIMITS.items()
    }
    s["mode"] = d.get("mode") if d.get("mode") in MODES else "auto"
    s["curve"] = tidy(d.get("curve")) or [list(v) for v in OWN]
    return s


def merge(old, new):
    """`old` settings with the changes somebody asks for; raises ValueError when one of them is not allowed."""
    s = dict(old)
    for k, v in new.items():
        if k == "mode":
            ok = v in MODES if isinstance(v, str) else False
        elif k == "curve":
            v = tidy(v)
            ok = v is not None
        else:
            ok = k in LIMITS and type(v) is int and LIMITS[k][1] <= v <= LIMITS[k][2]
        if not ok:
            raise ValueError(f"Недопустимое значение: {k}")
        s[k] = v
    return s


# ── for those who are not the service ──
def state(old=5):
    """What the service has written during the last seconds, or None if it does not run."""
    try:
        with open(os.path.join(RUN, "state.json")) as f:
            d = json.load(f)
        return d if abs(time.time() - d["t"]) < old else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def send(**what):
    """One wish to the service; its answer as a dict. No root needed."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(os.path.join(RUN, "control"))
            s.sendall(json.dumps(what).encode() + b"\n")
            got = b""
            while not got.endswith(b"\n"):
                part = s.recv(65536)
                if not part:
                    break
                got += part
        return json.loads(got)
    except (OSError, ValueError):
        return dict(ok=False, error="Служба Fan Pilot не отвечает")


def history():
    """[(time, temperature, speed, wanted speed or None, load, mode), ...] of the last hours."""
    out = []
    try:
        with open(os.path.join(RUN, "history.csv")) as f:
            for line in f:
                p = line.rstrip("\n").split(",")
                if len(p) == 6 and line.endswith("\n"):
                    out.append((
                        float(p[0]),
                        float(p[1]),
                        int(p[2]),
                        int(p[3]) if p[3] else None,
                        int(p[4]),
                        p[5],
                    ))
    except (OSError, ValueError):
        pass
    return out


WHEN = re.compile(r"\d{4}-(0[1-9]|1[0-2])-\d\d \d\d:\d\d")


def events():
    """What has happened, oldest first."""
    out = []
    for name in ("log.jsonl.1", "log.jsonl"):
        try:
            with open(os.path.join(LOG, name), encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        if WHEN.match(r["at"]) and words(r):  # what cannot be told is no record
                            out.append(r)
                    except (ValueError, KeyError, TypeError):
                        pass
        except OSError:
            pass
    return out


def days(log=None):
    """What the service has counted on the last days it ran: {day: {"temp": {degree: seconds}, "load": {percent: seconds}, "mode": ...,
    "signs": {"hot", "slowed" or "asleep": seconds}, "fans": {id: {speed: seconds}}}}."""
    count = lambda t, name=str: {name(k): float(v) for k, v in t.items()}
    number = lambda k: str(int(k))
    try:
        with open(os.path.join(log or LOG, "days.json")) as f:
            return {
                day: dict(
                    temp=count(d["temp"], number), load=count(d["load"], number), mode=count(d["mode"]), signs=count(d["signs"]),
                    fans={k: count(t, number) for k, t in d["fans"].items()},
                )
                for day, d in json.load(f).items()
            }  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def num(v):
    """5700 -> 5 700, with a narrow space that never breaks a line."""
    return f"{v:,.0f}".replace(",", "\u202f").replace("-", "−")


def times(n):
    """1 раз, 2 раза, 5 раз"""
    return f"{n} раза" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} раз"


def lasted(sec):
    sec = int(sec)
    if sec < 90:
        return f"{sec} с"
    m = round(sec / 60)
    return f"{m} мин" if m < 100 else f"{m // 60} ч {m % 60:02d} мин"


def first(fans):
    """The fan the charts and the icon speak of: the one of the processor, otherwise the fastest."""
    turning = [f for f in fans if f["rpm"]]
    mine = [f for f in turning if f["id"] == "own" or "cpu" in f["label"].lower() or "proc" in f["label"].lower()]
    return mine[0] if mine else max(turning, key=lambda f: f["rpm"], default=None)


# who has changed the mode, as the journal names it
WHO = {"окно": "в окне программы", "трей": "через значок в трее", "команда": "командой"}


def program(who):
    """The name of a program that asks for a speed."""
    return "Overdrive" if who == "overdrive" else str(who)


def words(r):
    """An event in plain words: title, details."""
    w = r["what"]
    if w == "start":
        if r.get("mode") is None:
            return "Запуск", "Служба запущена, доступно только наблюдение"
        return "Запуск", f"Служба запущена, режим «{MODES.get(r.get('mode'), '?')}»"
    if w == "stop":
        return "Остановка", "Служба остановлена" + (", управление передано прошивке" if r.get("steers", True) else "")
    if w == "mode":
        m = r.get("mode")
        more = f", {num(r['rpm'])} об/мин" if m == "manual" and "rpm" in r else ""
        who = f", выбран {WHO.get(r['who'], r['who'])}" if r.get("who") else ""
        return "Режим", f"«{MODES.get(m, '?')}»{more}{who}"
    if w == "hot":
        speed = "" if r["rpm"] is None else f", кулер {num(r['rpm'])} об/мин"
        return "Перегрев", f"Процессор {r['temp']:.0f} °C{speed}"
    if w == "cooled":
        return "Охлаждение", f"Перегрев устранён за {lasted(r['seconds'])}, максимум {r['top']:.0f} °C"
    if w == "ask":
        return "Запрос", f"{program(r.get('who', '?'))}: не ниже {num(r['rpm'])} об/мин"
    if w == "asleep":
        return "Контроллер", f"Связь восстановлена, перерыв {lasted(r['seconds'])}"
    if w == "deaf":
        return "Контроллер", f"Не отвечает {lasted(r['seconds'])}, связь восстанавливается"
    if w == "still":
        return "Кулер", "Не вращается, хотя скорость задана"
    if w == "turns":
        return "Кулер", "Вращение возобновлено"
    if w == "blind":
        return "Датчик", "Нет данных о температуре, управление передано прошивке"
    if w == "sees":
        return "Датчик", "Данные о температуре снова поступают"
    if w == "error":
        return "Ошибка", str(r.get("text", ""))
    return str(w), str(r.get("text", ""))
