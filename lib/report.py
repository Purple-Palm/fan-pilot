"""What Fan Pilot tells about its own work: the fans of this computer, how warm it was and how fast they turned on the last days, and
what has gone wrong. `fan-pilot report` shows it, and Purple Palm Dev Hub asks for it once a day if the user has allowed that.

Nothing is changed or sent by it. What it tells is listed here by name, so nothing else gets out by itself: no people, no programs, no
networks and no folders.
"""

import json, os
import fan, models

PREFS = os.path.expanduser("~/.config/fan-pilot.json")  # of the window: the models somebody has chosen


def chosen():
    try:
        with open(PREFS) as f:
            return {k: v for k, v in json.load(f)["fans"].items() if models.known(v)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def fans(s):
    """What stands in every socket; the model only if it is known."""
    said, own = chosen(), models.own(s.get("machine") or {})
    out = []
    for i, f in enumerate(f for f in s.get("fans") or () if not f["empty"]):
        name = said.get(f["id"]) or (own[i] if i < len(own) else None)
        out.append({k: f[k] for k in ("id", "chip", "label", "rpm", "top")} | dict(model=name and models.model(name)[0]))
    return out


def spread(seconds, step):
    """From {value: seconds}: the lowest, the mean and the highest value, and how many minutes were spent in each range of `step`."""
    v = sorted((int(k), s) for k, s in seconds.items() if s > 0)
    if not v:
        return None
    minutes = {}
    for k, s in v:
        minutes[k // step * step] = minutes.get(k // step * step, 0) + s / 60
    mean = sum(k * s for k, s in v) / sum(s for _, s in v)
    return dict(low=v[0][0], mean=round(mean), high=v[-1][0], minutes={str(k): round(m, 1) for k, m in minutes.items()})


def day(d):
    minutes = lambda t: {k: round(s / 60, 1) for k, s in t.items()}
    return dict(
        hours=round(sum(d["load"].values()) / 3600, 1), temp=spread(d["temp"], 10), load=spread(d["load"], 25), modes=minutes(d["mode"]),
        signs=minutes(d["signs"]), fans={k: spread(t, 500) for k, t in d["fans"].items()},
    )  # fmt: skip


def report():
    s, days = fan.state() or {}, fan.days()
    happened = [r for r in fan.events() if r["at"][:10] in days or not days]
    events = {}
    for r in happened:
        e = events.setdefault(r["what"], dict(times=0))
        e["times"] += 1
        if "seconds" in r:
            e["seconds"] = e.get("seconds", 0) + r["seconds"]
    now = {k: s.get(k) for k in ("steers", "sensor", "temp", "load", "rpm", "target", "cap", "asleep", "wakes", "wake_error", "trouble", "settings")}
    return dict(
        report=1, running=bool(s), **now, fans=fans(s), days={k: day(d) for k, d in days.items()}, events=events,
        errors=[f"{r['at']} {r.get('text', '')}"[:300] for r in happened if r["what"] == "error"][-5:],
    )  # fmt: skip
