"""Scanning: page detection + straightening, clean-up, OCR suggestions (OCR part runs where Windows OCR is present)."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))  # text needs fonts
from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPolygonF, QTransform  # noqa: E402

from fleet_manager import scanner  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication([])

LINES = ["SONAS - ASSURANCE AUTOMOBILE", "Police No: SON-482913", "Vehicule: HRS-001 ABC 1234",
         "Delivre le 01/01/2026", "Valable jusqu'au 31/12/2027"]


def certificate() -> QImage:
    page = QImage(1200, 800, QImage.Format.Format_RGB32)
    page.fill(Qt.GlobalColor.white)
    p = QPainter(page)
    p.setFont(QFont("Arial", 34))
    p.setPen(QColor(20, 20, 20))
    for i, text in enumerate(LINES):
        p.drawText(70, 130 + i * 125, text)
    p.end()
    return page


def photo_of(page: QImage) -> QImage:
    """The page lying at an angle on a dark desk, with a shadow across it."""
    photo = QImage(1800, 1400, QImage.Format.Format_RGB32)
    photo.fill(QColor(40, 38, 35))
    src = QPolygonF([QPointF(0, 0), QPointF(1200, 0), QPointF(1200, 800), QPointF(0, 800)])
    dst = QPolygonF([QPointF(260, 210), QPointF(1520, 300), QPointF(1460, 1180), QPointF(220, 1060)])
    t = QTransform()
    assert QTransform.quadToQuad(src, dst, t)
    p = QPainter(photo)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setTransform(t)
    p.drawImage(0, 0, page)
    p.resetTransform()
    p.fillRect(900, 0, 900, 1400, QColor(0, 0, 0, 70))  # shadow
    p.end()
    return photo


def test_page_found_and_straightened():
    photo = photo_of(certificate())
    corners = scanner.find_page(scanner.to_gray(photo))
    assert corners is not None
    for (x, y), (ex, ey) in zip(corners, ((260, 210), (1520, 300), (1460, 1180), (220, 1060))):
        assert abs(x - ex) < 25 and abs(y - ey) < 25
    out, cropped = scanner.process(photo)
    assert cropped and 1150 < out.width() < 1350 and 780 < out.height() < 950
    g = scanner.to_gray(out)
    assert np.percentile(g, 50) > 200  # paper white after clean-up, shadow gone
    assert scanner.find_page(scanner.to_gray(certificate())) is None  # already a flat page
    blank = scanner.from_gray(np.full((60, 80), 200, dtype=np.uint8))  # covered lens / blank sheet: no crash
    assert scanner.find_page(scanner.to_gray(blank)) is None and scanner.process(blank)[0].width() == 80


def test_suggestions_from_text():
    text = "\n".join(LINES)
    s = scanner.suggest(text)
    assert s["numbers"][0] == "SON-482913"
    assert (s["expiry"], s["issue"]) == ("2027-12-31", "2026-01-01")
    assert scanner.dates_in("valable jusqu'au 5 mars 2028")[0][0] == "2028-03-05"
    assert scanner.suggest(text, ["HRS-001"])["numbers"][0] == "HRS-001"
    assert scanner.matches_in(text, ["SON-482913", "XYZ-1", "ABC1234"]) == {"SON-482913": "SON-482913",
                                                                               "ABC1234": "ABC1234"}
    assert "HRS-001" in scanner.matches_in("Vehicule: HRS-OOI", ["HRS-001"])  # OCR misread 0 as O


@pytest.mark.skipif(not scanner.ocr_available(), reason="Windows OCR not available here")
def test_ocr_reads_the_photo():
    out, _ = scanner.process(photo_of(certificate()))
    text = scanner.read_text(out)
    s = scanner.suggest(text)
    assert "SON-482913" in s["numbers"], text
    assert s["expiry"] == "2027-12-31", text
