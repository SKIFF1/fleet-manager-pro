"""Draw the Fleet Manager Pro icon and write the .ico (Windows) and .png (window / Android) versions.

Run:  python packaging/make_icon.py
"""
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "fleet_manager" / "assets"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 256.0
    bg = QLinearGradient(0, 0, size, size)
    bg.setColorAt(0, QColor("#12324a"))
    bg.setColorAt(1, QColor("#0a1422"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(bg))
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 52 * s, 52 * s)
    teal = QColor("#3dd6c6")
    # truck: cargo box + cab with window
    body = QPainterPath()
    body.addRoundedRect(QRectF(40 * s, 82 * s, 108 * s, 78 * s), 10 * s, 10 * s)
    cab = QPainterPath()
    cab.moveTo(152 * s, 104 * s)
    cab.lineTo(190 * s, 104 * s)
    cab.lineTo(216 * s, 132 * s)
    cab.lineTo(216 * s, 160 * s)
    cab.lineTo(152 * s, 160 * s)
    cab.closeSubpath()
    p.setBrush(teal)
    p.drawPath(body)
    p.drawPath(cab)
    p.setBrush(QColor("#0d1b2b"))
    win = QPainterPath()
    win.moveTo(164 * s, 114 * s)
    win.lineTo(186 * s, 114 * s)
    win.lineTo(203 * s, 133 * s)
    win.lineTo(164 * s, 133 * s)
    win.closeSubpath()
    p.drawPath(win)
    # wheels
    for cx in (78, 186):
        p.setBrush(QColor("#0d1b2b"))
        p.drawEllipse(QPointF(cx * s, 166 * s), 22 * s, 22 * s)
        p.setBrush(QColor("#e6edf7"))
        p.drawEllipse(QPointF(cx * s, 166 * s), 10 * s, 10 * s)
    # speed lines
    p.setPen(QPen(QColor("#5b9cff"), 9 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for y, x0 in ((104, 16), (124, 24)):
        if size >= 32:
            p.drawLine(QPointF(x0 * s, y * s), QPointF((x0 + 14) * s, y * s))
    p.end()
    return img


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 - needed for QPainter fonts
    ASSETS.mkdir(parents=True, exist_ok=True)
    draw(512).save(str(ASSETS / "icon.png"))
    ok = draw(256).save(str(ASSETS / "icon.ico"))  # Qt's ICO writer (qico plugin)
    print("icon.png and icon.ico written" if ok else "PNG written; ICO writer unavailable")
    android = ROOT / "android" / "app" / "src" / "main" / "res"
    for folder, px in (("mipmap-mdpi", 48), ("mipmap-hdpi", 72), ("mipmap-xhdpi", 96), ("mipmap-xxhdpi", 144),
                       ("mipmap-xxxhdpi", 192)):
        d = android / folder
        d.mkdir(parents=True, exist_ok=True)
        draw(px).save(str(d / "ic_launcher.png"))
    print("Android launcher icons written")


if __name__ == "__main__":
    main()
