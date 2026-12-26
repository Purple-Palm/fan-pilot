"""A pretended laptop for the tests: it warms up under load, its fan needs a moment, and its controller takes naps like the
real one. Nothing here touches the hardware."""

import importlib.machinery, importlib.util, math, os, random, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True


def engine():
    """bin/fan-pilot as a module"""
    l = importlib.machinery.SourceFileLoader("fan_pilot", ROOT + "/bin/fan-pilot")
    s = importlib.util.spec_from_loader("fan_pilot", l)
    m = importlib.util.module_from_spec(s)
    l.exec_module(m)
    return m


fp = engine()
fan = fp.fan


class Fake:
    steers, hot, sensor = True, fp.HOT, "k10temp"
    machine = dict(vendor="HP", product="HP Laptop 15-bw0xx", board="8332", portable=True)

    @property
    def all(self):
        return [dict(id="own", chip="", label="", rpm=self.shown, top=fan.TOP, empty=False)]

    def __init__(
        self,
        load=lambda t: 5,  # percent, by the seconds since the beginning
        naps=(),  # (from, to) in the same seconds: the controller does not serve the fan
        wakes=True,  # does the switch wake it?
        odd=None,  # by the seconds: a wrong reading of the sensor, or None for the true one
        stuck=False,  # the fan does not turn at all
        watts=14,  # what full load adds
        clock=None,  # a real clock instead of the pretended one
    ):
        self.t0 = self.t = clock() if clock else 1.8e9
        self.clock, self.watts = clock, watts
        self.want_load, self.naps, self.wakes, self.odd, self.stuck = load, naps, wakes, odd, stuck
        self.chip, self.sink = 46.0, 42.0
        self.taken, self.wanted, self.rpm = 0, 255, 2700.0
        self.shown = 2700
        self.dizzy = -9.0
        self.awake_until = -1.0
        self.calls = []
        self.refuses = 0

    def s(self):
        return self.t - self.t0

    def asleep(self):
        s = self.s()
        return any(a <= s < b for a, b in self.naps) and s >= self.awake_until

    def go(self, dt):
        """Time passes."""
        while dt > 1e-9:
            h = min(0.1, dt)
            dt -= h
            self.t += h
            watt = 2 + self.watts * self.want_load(self.s()) / 100
            away = 0.16 + 0.55 * (self.rpm / 5700) ** 0.7  # W/K, from the heat sink to the air
            self.sink += h * ((self.chip - self.sink) / 0.75 - away * (self.sink - 27)) / 28
            self.chip += h * (watt - (self.chip - self.sink) / 0.75) / 2.2
            if self.asleep():
                continue
            goal = fan.SPEED.get(self.wanted, 1500) if self.taken else 1500 + max(0, self.chip - 40) * 95
            goal = 0 if self.stuck else min(5700, goal)
            self.rpm += max(-1500 * h, min(1800 * h, goal - self.rpm))
            self.shown = 0 if self.s() - self.dizzy < 2 else round(self.rpm / 100) * 100

    def catch_up(self):
        if self.clock:
            self.go(max(0, self.clock() - self.t))

    # ── what the engine asks ──
    def now(self):
        return self.clock() if self.clock else self.t

    def temp(self):
        self.catch_up()
        v = self.odd(self.s()) if self.odd else None
        return None if v == "gone" else round(self.chip * 8) / 8 if v is None else v

    def look(self):
        self.catch_up()
        return dict(rpm=self.shown, taken=self.taken, wanted=self.wanted)

    def fan(self, v):
        self.answer()
        self.calls.append((round(self.s(), 1), v))
        self.taken, self.wanted = 1, v

    def auto(self):
        self.answer()
        self.calls.append((round(self.s(), 1), None))
        self.taken, self.wanted = 0, 255

    def answer(self):
        if self.refuses:
            self.refuses -= 1
            raise RuntimeError("прошивка ответила: Error: AE_NOT_FOUND")

    def wake(self):
        self.calls.append((round(self.s(), 1), "wake"))
        if not self.wakes:
            raise OSError(22, "Invalid argument")
        if self.asleep():
            self.awake_until = next(b for a, b in self.naps if a <= self.s() < b)
        self.dizzy = self.s()

    def load(self):
        v = self.want_load(self.s())
        r = random.Random(int(self.s()))
        top = 2700 if self.chip < 76 else 2300  # hot: it protects itself
        cores = [[max(0, min(100, round(v + r.uniform(-9, 9) * (0 < v < 100)))), min(top, 1400 + 13 * round(v))] for _ in range(4)]
        return round(v), cores, dict(load=round(v / 4), temp=round(self.sink), mhz=300), 2700


def desktop(d, fans=(1240, 890, 910, 870, 0, 640, 650, 0, 2100), name="nct6798", labels={}, vendor="ACME", board="1234", kind="3"):
    """The folders in which the kernel would tell about a computer nobody can steer: FP_HWMON and FP_DMI. fans: their speeds, 0: an
    empty socket. The first hwmon is the processor, the second the mainboard, the third the graphics card."""
    for path, text in {
        "dmi/sys_vendor": vendor, "dmi/board_name": board, "dmi/product_name": "Roadrunner", "dmi/chassis_type": kind,
        "hwmon/hwmon0/name": "k10temp", "hwmon/hwmon0/temp1_input": "61500", "hwmon/hwmon1/name": name,
        "hwmon/hwmon2/name": "amdgpu", "hwmon/hwmon2/temp1_input": "48000", "hwmon/hwmon2/fan1_input": "1530", "hwmon/hwmon2/fan1_max": "3300",
        **{f"hwmon/hwmon1/fan{i}_input": v for i, v in enumerate(fans, 1)}, **{f"hwmon/hwmon1/fan{i}_label": v for i, v in labels.items()},
    }.items():  # fmt: skip
        os.makedirs(os.path.dirname(f"{d}/{path}"), exist_ok=True)
        with open(f"{d}/{path}", "w") as f:
            f.write(f"{text}\n")
    return dict(FP_HWMON=d + "/hwmon", FP_DMI=d + "/dmi")


def daily(s):
    """An ordinary hour of a laptop: mostly a few percent, now and then a burst."""
    return 100 if s % 240 > 215 else 45 if s % 97 > 90 else 6 + 5 * math.sin(s / 7)
