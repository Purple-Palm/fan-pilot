"""Makes the pictures of the README: docs/*.png, the screens as the window paints them, with made-up numbers.
python3 tests/pictures.py [FOLDER]"""

import os, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.update(QT_QPA_PLATFORM="offscreen", HOME=tempfile.mkdtemp())  # without the settings of the user
sys.dont_write_bytecode = True
sys.path.insert(0, ROOT + "/lib")
from PyQt6.QtWidgets import QApplication

qt = QApplication([])
import ui, window

now = time.mktime((2026, 12, 26, 14, 40, 0, 0, 0, -1))
time.time = lambda: now
d = ui.pretended(now)
d.tasks = [(14.2, 11, "firefox"), (5.1, 1, "kwin_wayland"), (2.3, 3, "python3"), (1.4, 1, "plasmashell"), (0.6, 1, "pipewire")]
last = d.fast[-1]
laptop = dict(temp=last[1], soft=last[1], rpm=last[2], target=last[3], load=last[4], cores=[[v, 1400 + 14 * v] for v in map(round, d.cores[-1][1])])
chosen = ("noctua-nf-a14", "arctic-p12", "arctic-p12", "bequiet-silent-wings-4-140", 11, "noctua-nf-a8", "arctic-f12", "arctic-p14-slim", "noctua-nf-a12x25", "arctic-p12-pro")
many = ui.watched(now, (1240, 890, 910, 870, 1530, 1650, 640, 650, 1420, 980))
prefs = dict(ui.DEFAULTS, fans={f["id"]: m for f, m in zip(many["fans"], chosen)})
out = sys.argv[1] if len(sys.argv) > 1 else ROOT + "/docs"
for name, tab, live, more in (
    ("fan", 0, ui.example(now, **laptop), {}),
    ("fans", 0, many, dict(prefs=prefs)),
    ("model", 0, many, dict(prefs=prefs, choice=dict(id=many["fans"][0]["id"], at=26, first=9, text="", count=7))),
    ("processor", 1, ui.example(now, **laptop), {}),
    ("curve", 2, ui.example(now, **dict(laptop, mode="curve")), dict(point=2)),
):
    window.picture(ui.offscreen(tab, live=live, t=now, d=d, **more)).save(f"{out}/{name}.png")
    print(name)
