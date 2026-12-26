"""Renders a Canvas (lib/draw.py) into a PNG the way Konsole would: Hack, block characters as exact rectangles."""
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter
app = QGuiApplication.instance() or QGuiApplication([])
QUAD = {"▘":1,"▝":2,"▀":3,"▖":4,"▌":5,"▞":6,"▛":7,"▗":8,"▚":9,"▐":10,"▜":11,"▄":12,"▙":13,"▟":14,"█":15}
def save(c, path, W=9, H=19, scale=1):
    im = QImage(c.w*W*scale+16, c.h*H*scale+16, QImage.Format.Format_RGB32); im.fill(QColor(11,14,23))
    q = QPainter(im); q.translate(8,8); q.scale(scale,scale)
    f = QFont("Hack"); f.setPixelSize(15); b = QFont(f); b.setBold(True)
    q.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    asc = QFontMetricsF(f).ascent()
    for y in range(c.h):
        for x in range(c.w):
            ch, fg, bg, bd = c.ch[y][x], c.fg[y][x], c.bg[y][x], c.bd[y][x]
            q.fillRect(QRectF(x*W, y*H, W, H), QColor(*bg))
            if ch == " ": continue
            col = QColor(*fg)
            if ch in QUAD:
                m = QUAD[ch]
                for k,(a,d) in enumerate(((0,0),(1,0),(0,1),(1,1))):
                    if m>>k & 1: q.fillRect(QRectF(x*W+a*W/2, y*H+d*H/2, W/2, H/2), col)
            elif "▁" <= ch <= "▇":
                h = (ord(ch)-0x2580)/8*H; q.fillRect(QRectF(x*W, y*H+H-h, W, h), col)
            elif ch in "▏▎▍▋▊▉":
                w = {"▏":1,"▎":2,"▍":3,"▋":5,"▊":6,"▉":7}[ch]/8*W; q.fillRect(QRectF(x*W, y*H, w, H), col)
            elif 0x2800 <= ord(ch) < 0x2900:
                m = ord(ch)-0x2800
                for k,(a,d) in enumerate(((0,0),(0,1),(0,2),(1,0),(1,1),(1,2),(0,3),(1,3))):
                    if m>>k & 1: q.fillRect(QRectF(x*W+W*(0.25+0.5*a)-1.1, y*H+H*(0.125+0.25*d)-1.1, 2.2, 2.2), col)
            else:
                q.setFont(b if bd else f); q.setPen(col); q.drawText(QRectF(x*W-3, y*H, W+6, H), int(Qt.AlignmentFlag.AlignCenter), ch)
    q.end(); im.save(path)
