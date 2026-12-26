"""The real engine on a pretended laptop, in real time and in folders of its own: for the tests of the window and the icon.
python3 service.py FOLDER: runs until it is killed; FOLDER/hw.json changes the laptop: load, temp, nap, stuck, wakes.
With FP_HWMON and FP_DMI (sim.desktop) it is a computer whose fans can only be watched."""

import json, os, signal, sys, time

d = sys.argv[1]
os.environ.update(FP_RUN=d + "/run", FP_LOG=d + "/log", FP_CONF=d + "/conf.json")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sim import Fake, fp


def wish(k, default=None):
    try:
        with open(d + "/hw.json") as f:
            return json.load(f).get(k, default)
    except (OSError, ValueError):
        return default


hw = Fake(load=lambda s: wish("load", 7), odd=lambda s: wish("temp"), clock=time.time)
sleep = hw.asleep
hw.asleep = lambda: bool(wish("nap")) and hw.s() >= hw.awake_until or sleep()


def wake():
    if not wish("wakes", True):
        raise OSError(22, "Invalid argument")
    hw.dizzy = hw.s()
    hw.awake_until = hw.s() + 3600


hw.wake = wake
go = hw.go


def slowly(dt):
    hw.stuck = bool(wish("stuck"))
    go(dt)


hw.go = slowly
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
p = fp.Pilot(fp.Computer() if "FP_HWMON" in os.environ else hw)
try:
    p.run()
finally:
    p.leave()
