"""Draw the Fleet Manager Pro "FMP" icon and write the .ico (Windows), .png (window, login) and Android icons.

Run:  python packaging/make_icon.py

Windows picks a different size for the taskbar (16-48 px), Explorer, the desktop and Start, so the .ico holds
every standard size, each drawn for its size (letters are made bolder and larger on the small ones).
"""
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter, \
    QPainterPath

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "fleet_manager" / "assets"
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
TEAL = QColor("#3dd6c6")


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    small = size <= 24
    m = 0 if small else size * 0.03  # small icons use the whole square
    tile = QRectF(m, m, size - 2 * m, size - 2 * m)
    bg = QLinearGradient(0, 0, size, size)
    bg.setColorAt(0, QColor("#14405a"))
    bg.setColorAt(1, QColor("#081320"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(bg))
    p.drawRoundedRect(tile, tile.width() * (0.16 if small else 0.22), tile.width() * (0.16 if small else 0.22))

    # "FMP": as wide as the tile allows, heavy weight, slightly condensed so three letters fit at 16 px
    font = QFont("Segoe UI")
    font.setWeight(QFont.Weight.Black)
    font.setStretch(QFont.Stretch.SemiCondensed if small else QFont.Stretch.Unstretched)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 92 if small else 96)
    text_w = tile.width() * (0.94 if small else 0.80)
    font.setPixelSize(100)
    w100 = QFontMetricsF(font).horizontalAdvance("FMP")
    font.setPixelSize(max(6, int(100 * text_w / w100)))
    fm = QFontMetricsF(font)
    path = QPainterPath()
    tw = fm.horizontalAdvance("FMP")
    bar_h = 0 if size < 32 else tile.height() * 0.07
    gap = 0 if size < 32 else tile.height() * 0.07
    block = fm.capHeight() + gap + bar_h
    top = tile.top() + (tile.height() - block) / 2
    path.addText(tile.left() + (tile.width() - tw) / 2, top + fm.capHeight(), font, "FMP")
    p.setBrush(QColor("#ffffff"))
    p.drawPath(path)
    if bar_h:  # teal accent bar under the letters
        p.setBrush(TEAL)
        bw = tw * 0.62
        p.drawRoundedRect(QRectF(tile.center().x() - bw / 2, top + fm.capHeight() + gap, bw, bar_h), bar_h / 2,
                          bar_h / 2)
    elif size >= 20:  # small: teal underline as a thin line
        p.setBrush(TEAL)
        p.drawRect(QRectF(tile.left() + size * 0.2, tile.bottom() - size * 0.14, size * 0.6, max(1.0, size * 0.07)))
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(data)


def write_ico(path: Path, sizes: tuple[int, ...] = ICO_SIZES) -> None:
    """Multi-size .ico with PNG-compressed images (supported by Windows Vista and later)."""
    images = [png_bytes(draw(s)) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for s, data in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(head + entries + b"".join(images))


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 - needed for QPainter fonts
    ASSETS.mkdir(parents=True, exist_ok=True)
    draw(512).save(str(ASSETS / "icon.png"))
    write_ico(ASSETS / "icon.ico")
    print(f"icon.png and icon.ico ({len(ICO_SIZES)} sizes) written")
    android = ROOT / "android" / "app" / "src" / "main" / "res"
    for folder, px in (("mipmap-mdpi", 48), ("mipmap-hdpi", 72), ("mipmap-xhdpi", 96), ("mipmap-xxhdpi", 144),
                       ("mipmap-xxxhdpi", 192)):
        d = android / folder
        d.mkdir(parents=True, exist_ok=True)
        draw(px).save(str(d / "ic_launcher.png"))
    print("Android launcher icons written")


if __name__ == "__main__":
    main()
