import csv
import math
import random
from datetime import date, datetime, timedelta
from typing import Callable

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QFileDialog, QMessageBox, QSplitter, QVBoxLayout, QWidget

from ..analytics import Analytics
from ..config import C
from ..database import Database, haversine_km
from .responsive import FlowLayout
from .common import button, fill_table, label, make_table

class TrackView(QWidget):
    """Lightweight track plot: speed-coloured path on a grid, start (green) and latest position (pulse)."""

    def __init__(self) -> None:
        super().__init__()
        self.points: list[tuple[float, float]] = []
        self.speeds: list[float] = []
        self.limit = 0.0
        self.caption = ""
        self.setMinimumSize(360, 280)

    def set_points(self, pts: list[tuple[float, float]], speeds: list[float] | None = None,
                   limit: float = 0.0, caption: str = "") -> None:
        self.points, self.speeds, self.limit, self.caption = pts, speeds or [], limit, caption
        self.update()

    def _seg_colour(self, speed: float) -> QColor:
        if self.limit and speed > self.limit:
            return QColor(C["bad"])
        if speed < 5:
            return QColor(C["idle"])
        return QColor(C["accent"])

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#0b1320"))
        p.setPen(QPen(QColor("#152235"), 1))
        for x in range(0, self.width(), 40):
            p.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 40):
            p.drawLine(0, y, self.width(), y)
        if len(self.points) < 2:
            p.setPen(QColor(C["muted"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No GPS track for this vehicle yet")
            return
        lats, lons = [a for a, _ in self.points], [b for _, b in self.points]
        la0, la1, lo0, lo1 = min(lats), max(lats), min(lons), max(lons)
        kx = math.cos(math.radians((la0 + la1) / 2))
        m = 34
        w, h = max(self.width() - 2 * m, 1), max(self.height() - 2 * m, 1)
        sc = min(w / max((lo1 - lo0) * kx, 1e-6), h / max(la1 - la0, 1e-6))
        ox = m + (w - (lo1 - lo0) * kx * sc) / 2
        oy = m + (h - (la1 - la0) * sc) / 2

        def xy(pt: tuple[float, float]) -> QPointF:
            return QPointF(ox + (pt[1] - lo0) * kx * sc, self.height() - oy - (pt[0] - la0) * sc)

        speeds = self.speeds if len(self.speeds) == len(self.points) else [30.0] * len(self.points)
        for a, b, spd in zip(self.points, self.points[1:], speeds[1:]):
            p.setPen(QPen(self._seg_colour(spd), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(xy(a), xy(b))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["ok"]))
        p.drawEllipse(xy(self.points[0]), 5, 5)
        end = xy(self.points[-1])
        halo = QColor(C["blue"])
        halo.setAlpha(60)
        p.setBrush(halo)
        p.drawEllipse(end, 14, 14)
        p.setBrush(QColor(C["blue"]))
        p.drawEllipse(end, 6, 6)
        # scale bar + legend
        km_w = haversine_km((la0, lo0), (la0, lo1)) or 0.0
        p.setPen(QColor(C["muted"]))
        if km_w:
            p.drawText(12, self.height() - 12, f"~{km_w:,.1f} km across")
        legend = [("Moving", C["accent"]), ("Stopped", C["idle"])] + ([("Over limit", C["bad"])] if self.limit else [])
        x = self.width() - 12
        for text, col in reversed(legend):
            tw = p.fontMetrics().horizontalAdvance(text)
            x -= tw
            p.setPen(QColor(C["muted"]))
            p.drawText(x, 20, text)
            x -= 14
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(x + 5, 15), 4, 4)
            x -= 12
        if self.caption:
            p.setPen(QColor(C["text"]))
            p.drawText(12, 20, self.caption)


def simulate_track(db: Database, vid: int, n: int = 80, end: datetime | None = None) -> None:
    """Random-walk GPS history (5 min apart) for demo data; live positions come from the tracking services."""
    last = db.one("SELECT lat, lon FROM gps_points WHERE vehicle_id=? ORDER BY ts DESC LIMIT 1", (vid,))
    lat, lon = (last["lat"], last["lon"]) if last else (-17.8292, 31.0522)
    t = (end or datetime.now()) - timedelta(minutes=5 * n)
    hdg = random.uniform(0, 2 * math.pi)
    rows: list[tuple[int, str, float, float, float]] = []
    for _ in range(n):
        hdg += random.uniform(-0.4, 0.4)
        speed = random.uniform(0, 85)
        step = speed * 5 / 60
        lat += step * math.cos(hdg) / 111.0
        lon += step * math.sin(hdg) / (111.0 * math.cos(math.radians(lat)))
        t += timedelta(minutes=5)
        rows.append((vid, t.strftime("%Y-%m-%d %H:%M:%S"), lat, lon, speed))
    db.many("INSERT INTO gps_points (vehicle_id, ts, lat, lon, speed, source) VALUES (?,?,?,?,?,'Demo history')", rows)


class GpsTab(QWidget):
    def __init__(self, db: Database, an: Analytics, on_change: Callable[[], None], sync_now: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.an, self.on_change = db, an, on_change
        self.current_vid: int | None = None
        bar = FlowLayout()
        bar.addWidget(label("Latest position per vehicle from your tracking services. Select a row to plot its "
                            "last 500 points.", "muted"))
        bar.addStretch(1)
        bar.addWidget(button("Import history (CSV)", self.import_csv, "ghost",
                             "Backfill past positions. Columns: reg, ts, lat, lon, speed"))
        bar.addWidget(button("Sync now", sync_now, "primary"))
        self.table = make_table()
        self.table.itemSelectionChanged.connect(self.show_track)
        self.view = TrackView()
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.view)
        split.setSizes([620, 560])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(split)

    def refresh(self) -> None:
        _, rows = self.db.table(
            """SELECT v.id, v.reg, g.ts, g.lat, g.lon, g.speed, g.source FROM vehicles v
               LEFT JOIN gps_points g ON g.id = (SELECT id FROM gps_points WHERE vehicle_id = v.id ORDER BY ts DESC LIMIT 1)
               ORDER BY v.reg""")
        today = date.today()
        wk = (today - timedelta(days=7)).isoformat()
        data = [(r[0], r[1], r[2] or "", r[3] if r[3] is not None else "", r[4] if r[4] is not None else "",
                 r[5] if r[5] is not None else "", self.an.gps_km(r[0], wk, today.isoformat()),
                 r[6] or ("-" if r[2] is None else "Manual / import")) for r in rows]
        self.table.blockSignals(True)  # keep the current selection while the table is rebuilt
        fill_table(self.table, ["id", "Vehicle", "Last fix", "Lat", "Lon", "Speed km/h", "GPS km (7d)", "Source"], data)
        self.table.setColumnHidden(0, True)
        for r in range(self.table.rowCount()):
            if self.current_vid is not None and self.table.item(r, 0).text() == str(self.current_vid):
                self.table.selectRow(r)
        self.table.blockSignals(False)
        self.show_track()

    def _vid(self) -> int | None:
        sel = self.table.selectionModel().selectedRows()
        return int(self.table.item(sel[0].row(), 0).text()) if sel else None

    def show_track(self) -> None:
        vid = self._vid()
        self.current_vid = vid
        if vid is None:
            self.view.set_points([])
            return
        pts = self.db.q("SELECT lat, lon, speed FROM gps_points WHERE vehicle_id=? ORDER BY ts DESC LIMIT 500", (vid,))[::-1]
        v = self.db.one("SELECT reg, speed_limit_kmh FROM vehicles WHERE id=?", (vid,)) or {}
        self.view.set_points([(p["lat"], p["lon"]) for p in pts], [p["speed"] or 0.0 for p in pts],
                             v.get("speed_limit_kmh") or 0.0, v.get("reg", ""))

    def import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import GPS CSV", "", "CSV (*.csv)")
        if not path:
            return
        regs = {r["reg"]: r["id"] for r in self.db.q("SELECT id, reg FROM vehicles")}
        rows: list[tuple[int, str, float, float, float]] = []
        skipped = 0
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                try:
                    rows.append((regs[r["reg"].strip()], r["ts"].strip(), float(r["lat"]), float(r["lon"]),
                                 float(r.get("speed") or 0)))
                except (KeyError, ValueError):
                    skipped += 1
        self.db.many("INSERT INTO gps_points (vehicle_id, ts, lat, lon, speed, source) VALUES (?,?,?,?,?,'CSV import')", rows)
        QMessageBox.information(self, "GPS import", f"Imported {len(rows)} points, skipped {skipped}.")
        self.on_change()
