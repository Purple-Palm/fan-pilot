#!/usr/bin/env python3
"""fan-pilot-app: the icon in the tray and the window, on every desktop.

    fan-pilot-app          shows the window
    fan-pilot-app --tray   only the icon (that is how it starts after login)

The icon shows the temperature of the processor, and the bar below it how fast the fan turns. A click brings the window and
hides it again, the middle button gives the fan everything it has and takes it back, the menu has all the modes. Closing the
window closes only the window; and without this program the service goes on steering the fan as before.
"""

import os, sys, time
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QActionGroup, QColor, QIcon, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import fan, ui, window
from charts import heat
from fan import MODES, TOP, num


class Icon:
    """The icon, its menu, and the notifications."""

    def __init__(self, desk):
        self.desk = desk
        self.look = None
        self.top = 1800  # the highest speed of a fan that does not tell it: the highest one seen
        self.told = {}
        self.first = True
        m = desk.menu
        m.addAction("Открыть").triggered.connect(desk.show)
        m.addSeparator()
        self.group = QActionGroup(m)
        self.modes = {}
        for k, name in MODES.items():
            a = self.modes[k] = m.addAction(name)
            a.setCheckable(True)
            self.group.addAction(a)
            a.triggered.connect(lambda _, k=k: self.set(k))
        self.line = m.addSeparator()
        m.addAction("Выход").triggered.connect(desk.quit)
        desk.icon.activated.connect(self.clicked)
        self.refresh()
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)

    def clicked(self, why):
        if why == QSystemTrayIcon.ActivationReason.MiddleClick:  # the left button belongs to the window
            d = fan.state()
            if d and d.get("steers", True):
                self.set("max" if d["mode"] != "max" else d.get("before", "auto"))

    def set(self, mode):
        r = fan.send(cmd="set", mode=mode, who="трей")
        if not r.get("ok"):
            self.desk.say("Режим не изменён", "Служба Fan Pilot не отвечает.")
        QTimer.singleShot(150, self.refresh)

    def refresh(self):
        d = fan.state()
        steers = not d or d.get("steers", True)
        if d:
            m = d["mode"]
            temp = d["temp"]
            text = "—" if temp is None else f"{temp:.0f} °C"
            if d["rpm"] or steers:
                text += f" · {num(d['rpm'])} об/мин"
            if steers:
                text += f" · {MODES[m]}"
            self.modes[m].setChecked(True)
            self.top = max(self.top, d["rpm"])
            look = (None if temp is None else round(temp), round(d["rpm"] / (TOP if steers else self.top) * 16), m)
        else:
            text = "Служба не запущена"
            if self.group.checkedAction():
                self.group.setExclusive(False)
                self.group.checkedAction().setChecked(False)
                self.group.setExclusive(True)
            look = (None, 0, None)
        self.group.setVisible(steers)
        self.line.setVisible(steers)
        self.group.setEnabled(bool(d))
        self.desk.icon.setToolTip(f"Fan Pilot\n{text}")
        if look != self.look:
            self.look = look
            self.desk.icon.setIcon(picture(*look))
        self.news(d)

    # ── what is worth a notification ──
    def news(self, d):
        """Once for every trouble, and again only after it has been over for a while."""
        now = time.time()
        first, self.first = self.first, False
        if not d:
            return
        asleep = d["asleep"] or 0
        for key, on, tab, title, text in (  # tab: the key of the screen that shows more about it
            (
                "hot",
                d["hot"],
                "2",
                f"Перегрев процессора: {d['temp'] or 0:.0f} °C",
                "Проверьте, не закрыты ли вентиляционные отверстия.",
            ),
            (
                "still",
                d["trouble"] == "still",
                "1",
                "Кулер не вращается",
                "Проверьте, нет ли препятствия вращению.",
            ),
            (
                "blind",
                d["trouble"] == "blind",
                "2",
                "Нет данных о температуре",
                "До восстановления датчика кулером управляет прошивка.",
            ),
            (
                "deaf",
                asleep > 60,
                "1",
                "Контроллер кулера не отвечает",
                "Связь восстанавливается автоматически, до этого скорость не меняется.",
            ),
        ):
            if on:
                if now - self.told.get(key, 0) > 600 and not first and ui.load_prefs()["notify"]:
                    self.desk.say(title, text, "Открыть", tab)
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
            q.fillRect(left, top, round(full * speed / 16), bar, QColor(*ui.LOOK[mode].main))
        q.end()
        icon.addPixmap(px)
    return icon


def draw_icon(svg, png):
    """For install.sh: the picture of the program for desktops that do not take an SVG."""
    from PyQt6.QtSvg import QSvgRenderer

    im = QImage(256, 256, QImage.Format.Format_ARGB32)
    im.fill(0)
    q = QPainter(im)
    QSvgRenderer(svg).render(q)
    q.end()
    im.save(png)


def main():
    if "--icon" in sys.argv:
        draw_icon(*sys.argv[-2:])
        return
    if not window.screen():
        sys.exit("Окно открывается только в графическом сеансе. Команды для терминала: fan-pilot help")
    app = QApplication(sys.argv)

    def settle(prefs):
        """The settings that are about the icon."""
        desk.autostart(prefs["autostart"])
        desk.stay = bool(prefs["notify"])  # where there is no tray it goes on without a window, for the notifications

    def screens():
        data = ui.Data()
        data.start()
        return ui.App(data, saved=settle)

    desk = window.Desk("fan-pilot", "Fan Pilot", "org.cactus.FanPilot", screens, "fanpilot", "fan-pilot-app")
    if desk.first():
        settle(ui.load_prefs())
        icon = Icon(desk)
        desk.run()


if __name__ == "__main__":
    main()
