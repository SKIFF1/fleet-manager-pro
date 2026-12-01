"""Document scanning (PC): clean up a photo / scan of a document, read its text, suggest number and dates.

- Load: image files (JPG / PNG), the first page of a PDF, or a webcam frame (the screen does the capture).
- Clean-up: find the page in the photo (four corners) and straighten it (perspective), rotate by quarter turns,
  remove shadow / glare (divide by the blurred background) and stretch the contrast, so crumpled or dusty papers
  and windscreen stickers stay readable. Grey levels only: numpy on a QImage, no extra libraries.
- OCR: the text engine built into Windows (Windows.Media.Ocr; English / French with the Windows language packs).
  Its text only gives SUGGESTIONS for the document number and the dates: the user confirms them before saving.
"""
from __future__ import annotations

import asyncio
import re
from datetime import date

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QPolygonF, QTransform

Corners = list[tuple[float, float]]  # top-left, top-right, bottom-right, bottom-left


# ───────────────────────────── images ─────────────────────────────
def load(path: str) -> QImage:
    """An image file, or the first page of a PDF rendered at about 200 dpi."""
    if path.lower().endswith(".pdf"):
        from PySide6.QtPdf import QPdfDocument
        from PySide6.QtCore import QSize
        doc = QPdfDocument()
        doc.load(path)
        if doc.pageCount() < 1:
            raise ValueError("The PDF has no pages.")
        size = doc.pagePointSize(0)
        img = doc.render(0, QSize(int(size.width() * 200 / 72), int(size.height() * 200 / 72)))
        doc.close()
        return img
    img = QImage(path)
    if img.isNull():
        raise ValueError("This file is not an image the app can read (use JPG, PNG or PDF).")
    return img


def to_gray(img: QImage) -> np.ndarray:
    g = img.convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, bpl = g.width(), g.height(), g.bytesPerLine()
    arr = np.frombuffer(g.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)[:, :w]
    return arr.copy()


def from_gray(arr: np.ndarray) -> QImage:
    a = np.ascontiguousarray(arr.astype(np.uint8))
    h, w = a.shape
    return QImage(a.data, w, h, w, QImage.Format.Format_Grayscale8).copy()


def png_bytes(img: QImage, fmt: str = "PNG", quality: int = -1) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, fmt, quality)
    buf.close()
    return bytes(data.data())


def _box_blur(a: np.ndarray, r: int) -> np.ndarray:
    """Mean over a (2r+1)^2 window with integral images (fast, numpy only)."""
    p = np.pad(a.astype(np.float64), r + 1, mode="edge")
    s = p.cumsum(0).cumsum(1)
    k = 2 * r + 1
    h, w = a.shape
    total = s[k:k + h, k:k + w] - s[0:h, k:k + w] - s[k:k + h, 0:w] + s[0:h, 0:w]
    return total / (k * k)


def enhance(gray: np.ndarray) -> np.ndarray:
    """Shadow / glare removal and contrast stretch: text dark, paper white."""
    r = max(8, min(gray.shape) // 25)
    background = _box_blur(gray, r) + 1.0
    flat = np.clip(gray.astype(np.float64) / background * 235.0, 0, 255)
    lo, hi = np.percentile(flat, (2, 98))
    if hi - lo < 10:
        return flat.astype(np.uint8)
    return np.clip((flat - lo) / (hi - lo) * 255.0, 0, 255).astype(np.uint8)


def _otsu(a: np.ndarray) -> int:
    hist = np.bincount(a.ravel(), minlength=256).astype(np.float64)
    total = a.size
    w0 = np.cumsum(hist)
    m = np.cumsum(hist * np.arange(256))
    mt = m[-1]
    w1 = total - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mt * w0 / total - m) ** 2 / (w0 * w1)
    if np.all(np.isnan(between)):  # one grey level only (blank or covered picture)
        return int(a.ravel()[0]) if a.size else 128
    return int(np.nanargmax(between))


def find_page(gray: np.ndarray) -> Corners | None:
    """Corners of the (bright) page in the photo, or None when the page fills the picture already."""
    h, w = gray.shape
    step = max(1, max(h, w) // 400)
    small = gray[::step, ::step]
    if small.size == 0 or int(small.max()) - int(small.min()) < 20:  # no contrast: nothing to find
        return None
    mask = small > _otsu(small)
    if mask.mean() > 0.92 or mask.mean() < 0.15:  # the page fills the photo, or nothing page-like
        return None
    ys, xs = np.nonzero(mask)
    s, d = xs + ys, xs - ys
    pts = [(xs[s.argmin()], ys[s.argmin()]), (xs[d.argmax()], ys[d.argmax()]),
           (xs[s.argmax()], ys[s.argmax()]), (xs[d.argmin()], ys[d.argmin()])]
    corners = [(float(x * step), float(y * step)) for x, y in pts]
    area = 0.5 * abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1])))
    return corners if area > 0.2 * w * h else None


def straighten(img: QImage, corners: Corners) -> QImage:
    """Perspective-correct the quadrilateral `corners` into an upright rectangle."""
    (tl, tr, br, bl) = corners
    width = int(max(np.hypot(tr[0] - tl[0], tr[1] - tl[1]), np.hypot(br[0] - bl[0], br[1] - bl[1])))
    height = int(max(np.hypot(bl[0] - tl[0], bl[1] - tl[1]), np.hypot(br[0] - tr[0], br[1] - tr[1])))
    src = QPolygonF([QPointF(*p) for p in corners])
    dst = QPolygonF([QPointF(0, 0), QPointF(width, 0), QPointF(width, height), QPointF(0, height)])
    t = QTransform()
    if not QTransform.quadToQuad(src, dst, t):
        return img
    out = QImage(width, height, QImage.Format.Format_RGB32)
    out.fill(Qt.GlobalColor.white)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setTransform(t)
    p.drawImage(0, 0, img)
    p.end()
    return out


def rotate(img: QImage, quarter_turns: int) -> QImage:
    return img.transformed(QTransform().rotate(90 * (quarter_turns % 4)))


def process(img: QImage, auto_crop: bool = True, clean: bool = True, quarter_turns: int = 0) -> tuple[QImage, bool]:
    """The cleaned-up scan, and whether a page was found and straightened."""
    cropped = False
    if auto_crop:
        corners = find_page(to_gray(img))
        if corners:
            img, cropped = straighten(img, corners), True
    if quarter_turns:
        img = rotate(img, quarter_turns)
    if clean:
        img = from_gray(enhance(to_gray(img)))
    return img, cropped


# ───────────────────────────── OCR ─────────────────────────────
def ocr_available() -> bool:
    try:
        from winrt.windows.media.ocr import OcrEngine  # noqa: F401
        return True
    except Exception:  # noqa: BLE001  not Windows, or the package is missing
        return False


def ocr_languages() -> list[str]:
    try:
        from winrt.windows.media.ocr import OcrEngine
        return [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
    except Exception:  # noqa: BLE001
        return []


async def _recognize(png: bytes, lang: str | None) -> str:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    engine = (OcrEngine.try_create_from_language(Language(lang)) if lang else None) \
        or OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("No Windows OCR language is installed (Settings > Time & language > Language).")
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def read_text(img: QImage, lang: str | None = None) -> str:
    """Text in the image (Windows OCR). Large scans are scaled to the engine's limit."""
    from winrt.windows.media.ocr import OcrEngine
    limit = int(OcrEngine.max_image_dimension or 2600)
    if max(img.width(), img.height()) > limit:
        img = img.scaled(limit, limit, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return asyncio.run(_recognize(png_bytes(img), lang))


# ───────────────────────────── suggestions from the text ─────────────────────────────
MONTHS = {m: i for i, names in enumerate((
    ("jan", "january", "janv", "janvier"), ("feb", "february", "fev", "fév", "fevrier", "février"),
    ("mar", "march", "mars"), ("apr", "april", "avr", "avril"), ("may", "mai"), ("jun", "june", "juin"),
    ("jul", "july", "juil", "juillet"), ("aug", "august", "aou", "aoû", "aout", "août"),
    ("sep", "sept", "september", "septembre"), ("oct", "october", "octobre"), ("nov", "november", "novembre"),
    ("dec", "december", "déc", "decembre", "décembre")), start=1) for m in names}
NUM_DATE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})\b|\b(\d{4})[./-](\d{1,2})[./-](\d{1,2})\b")
WORD_DATE = re.compile(r"\b(\d{1,2})(?:er)?\s+([A-Za-zéûÉÛ]{3,10})\.?\s+(\d{4})\b")
NUMBER = re.compile(r"\b(?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{4,24}\b")
EXPIRY_WORDS = ("expir", "valid", "valable", "until", "jusqu", "échéance", "echeance", "fin de validité", "au ")
ISSUE_WORDS = ("issued", "délivr", "deliv", "émis", "emis", "date of issue", "du ")


def _iso(y: int, m: int, d: int) -> str | None:
    try:
        return date(y if y > 99 else 2000 + y, m, d).isoformat()
    except ValueError:
        return None


def dates_in(text: str) -> list[tuple[str, str]]:
    """[(iso date, the line it was on)] for every date written as 31/12/2026, 2026-12-31 or 31 décembre 2026."""
    out = []
    for line in text.splitlines():
        for m in NUM_DATE.finditer(line):
            iso = _iso(int(m[3]), int(m[2]), int(m[1])) if m[1] else _iso(int(m[4]), int(m[5]), int(m[6]))
            if iso:
                out.append((iso, line))
        for m in WORD_DATE.finditer(line):
            month = MONTHS.get(m[2].lower().rstrip("."))
            iso = _iso(int(m[3]), month, int(m[1])) if month else None
            if iso:
                out.append((iso, line))
    return out


def suggest(text: str, expected_numbers: list[str] | None = None) -> dict[str, object]:
    """Suggested document numbers (most likely first), expiry date and issue date from OCR text."""
    upper = text.upper()
    numbers: list[str] = []
    for m in NUMBER.finditer(upper):
        tok = m.group(0).strip("-/")
        if len(re.sub(r"\D", "", tok)) >= 3 and not NUM_DATE.fullmatch(tok) and tok not in numbers:
            numbers.append(tok)
    if expected_numbers:  # numbers the vault expects come first (recheck)
        from .verifier import norm
        known = {norm(e) for e in expected_numbers if e}
        numbers.sort(key=lambda n: norm(n) not in known)
    found = dates_in(text)
    expiry = next((iso for iso, line in found if any(w in line.lower() for w in EXPIRY_WORDS)), None)
    issue = next((iso for iso, line in found if any(w in line.lower() for w in ISSUE_WORDS)), None)
    dates = sorted({iso for iso, _ in found})
    if not expiry and dates:
        expiry = dates[-1]  # the latest date on a licence / certificate is usually its expiry
    if not issue and len(dates) > 1:
        issue = dates[0]
    return {"numbers": numbers[:8], "expiry": expiry, "issue": issue if issue != expiry else None, "dates": dates}


OCR_LOOKALIKES = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1"})


def lookalike(text: str) -> str:
    """Letters OCR confuses with digits read as those digits (HRS-OOI and HRS-001 compare equal)."""
    from .verifier import norm
    return norm(text).translate(OCR_LOOKALIKES)


def matches_in(text: str, expected: list[str], mode: str = "EXACT") -> dict[str, str]:
    """Which expected document numbers appear in the OCR text: {expected: number as read}. OCR look-alikes
    (O / 0, I / L / 1) count as the same character, so a misread 0 does not hide a matching document."""
    from .verifier import norm
    out = {}
    tokens = [m.group(0) for m in NUMBER.finditer(text.upper())]
    joined = lookalike(text)
    for exp in expected:
        if not exp:
            continue
        want = lookalike(exp)
        hit = next((t for t in tokens if (lookalike(t)[-6:] == want[-6:] if mode == "LAST_6" else lookalike(t) == want)),
                   None)
        if hit is None and want and want in joined:  # number split over spaces by the OCR
            hit = exp
        if hit:
            out[exp] = hit
    return out
