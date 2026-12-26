#!/usr/bin/env python3
"""Runs all tests, several at once. The fan, the desktop and the settings of the user are not touched.

python3 tests/run.py            everything but the installer
python3 tests/run.py install    the installer and the uninstaller too, in a copy of the system in memory (asks sudo)
"""

import os, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = [sys.executable, "-B"]
JOBS = [("window: part " + n, PY + ["tests/test_ui.py", n]) for n in "1234"]
if shutil.which("kwin_wayland"):  # these need KDE Plasma, for a session of their own that nobody sees
    JOBS += [("icon: part " + n, PY + ["tests/test_tray.py", n]) for n in "1234"]
else:
    print("KDE Plasma is not installed: without the tests of the icon")
JOBS += [(f"engine: share {i + 1} of 4", PY + ["tests/test_pilot.py", f"{i}/4"]) for i in range(4)]
JOBS += [(f"every screen: share {i + 1} of 3", PY + ["lib/ui.py", "--self-test", f"{i}/3"]) for i in range(3)]


def job(name, command):
    start = time.time()
    r = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    passed = len(re.findall("^PASS", r.stdout, re.M))
    print(
        "FAIL" if r.returncode else "ok  ",
        f"{name}: {passed or 1} passed, {time.time() - start:.0f} s",
        flush=True,
    )
    if r.returncode:
        print(r.stdout)
    return not r.returncode


if "install" in sys.argv:
    JOBS.append(("installer", ["tests/test_install.sh"]))
with ThreadPoolExecutor(os.cpu_count()) as pool:
    good = list(pool.map(lambda j: job(*j), JOBS))
print("Все проверки пройдены" if all(good) else "Проверки не пройдены")
sys.exit(not all(good))
