from datetime import date, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout,
                               QMessageBox, QScrollArea, QVBoxLayout, QWidget)

from .. import kpis
from ..analytics import Analytics
from ..database import Database
from .common import StatCard, button, fill_table, label, make_table
from .responsive import AdaptiveBox, ResponsiveGrid, fit_to_screen


def _section(title: str, hint: str, body: QWidget) -> QFrame:
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 12, 14, 14)
    head = QHBoxLayout()
    head.addWidget(label(title, "sectionTitle"))
    head.addStretch(1)
    hint_lbl = label(hint, "muted")
    head.addWidget(hint_lbl)
    lay.addLayout(head)
    lay.addWidget(body, 1)
    f.hint = hint_lbl  # type: ignore[attr-defined]
    return f


PERIODS = (("Last 7 days", 7), ("Last 30 days", 30), ("Last 90 days", 90), ("This month", 0))
TONE_COLOURS = {"ok": "#4ade80", "bad": "#f87171", "idle": "#8a9bb3"}


class KpiChooser(QDialog):
    """Tick the KPIs to show; the order of the catalogue is kept."""

    def __init__(self, chosen: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose KPIs")
        fit_to_screen(self, 720, 720)
        self.boxes: dict[str, QCheckBox] = {}
        body = QWidget()
        grid = QGridLayout(body)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(4)
        col_rows = [0, 0]
        for gi, group in enumerate(kpis.GROUPS):
            col = 0 if gi < 3 else 1  # two columns of groups: Dispatch, Loading, Fleet | Fuel, Cost, Workshop, ...
            r = col_rows[col]
            grid.addWidget(label(group, "sectionTitle"), r, col)
            r += 1
            for k in (k for k in kpis.CATALOGUE if k.group == group):
                cb = QCheckBox(k.label)
                cb.setToolTip(k.hint)
                cb.setChecked(k.key in chosen)
                self.boxes[k.key] = cb
                grid.addWidget(cb, r, col)
                r += 1
            grid.setRowMinimumHeight(r, 14)  # gap before the next group
            col_rows[col] = r + 1
        grid.setRowStretch(max(col_rows), 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        bar = QHBoxLayout()
        bar.addWidget(label("Your choice is saved for your sign-in and used by the KPI scorecard report.", "muted"), 1)
        bar.addWidget(button("Default set", self._defaults, "ghost"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label("Choose the KPIs on your dashboard", "sectionTitle"))
        lay.addWidget(scroll, 1)
        lay.addLayout(bar)
        lay.addWidget(box)

    def _defaults(self) -> None:
        for key, cb in self.boxes.items():
            cb.setChecked(key in kpis.DEFAULT)

    def chosen(self) -> list[str]:
        return [k for k, cb in self.boxes.items() if cb.isChecked()]

    def _ok(self) -> None:
        if not self.chosen():
            QMessageBox.information(self, "KPIs", "Tick at least one KPI.")
            return
        self.accept()


def period_dates(name: str) -> tuple[str, str]:
    today = date.today()
    days = dict(PERIODS).get(name, 30)
    start = today.replace(day=1) if days == 0 else today - timedelta(days=days - 1)
    return start.isoformat(), today.isoformat()


class DashboardTab(QWidget):
    def __init__(self, db: Database, an: Analytics) -> None:
        super().__init__()
        self.db, self.an = db, an
        self.cards: dict[str, StatCard] = {}
        self.period = QComboBox()
        self.period.addItems([p for p, _ in PERIODS])
        self.period.setCurrentText("Last 30 days")
        self.period.currentIndexChanged.connect(self.refresh)
        self.period_hint = label("", "muted")
        head = QHBoxLayout()
        head.addWidget(label("My KPIs", "sectionTitle"))
        head.addWidget(self.period_hint)
        head.addStretch(1)
        head.addWidget(self.period)
        head.addWidget(button("Choose KPIs...", self.choose, "ghost", "Pick the KPIs on your dashboard"))
        self.grid_host = QVBoxLayout()
        self.grid_host.setContentsMargins(0, 0, 0, 0)
        self._grid: QWidget | None = None
        self._keys: list[str] = []
        self.table = make_table()
        self.fleet = make_table()
        self.alerts = _section("Reminders & alerts", "documents, services, licences, training", self.table)
        self.live = _section("Live fleet", "", self.fleet)
        panels = AdaptiveBox(breakpoint=900)
        panels.setMinimumHeight(320)
        panels.add(self.alerts, 3)
        panels.add(self.live, 2)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)
        root.addLayout(head)
        root.addLayout(self.grid_host)
        root.addWidget(panels, 1)

    def _build_cards(self, keys: list[str]) -> None:
        if self._grid is not None:  # detach and hide now; deleteLater only runs on the next event-loop pass
            self.grid_host.removeWidget(self._grid)
            self._grid.hide()
            self._grid.setParent(None)
            self._grid.deleteLater()
        grid = ResponsiveGrid(min_item_width=175, max_columns=5)
        self.cards = {}
        for key in keys:
            k = kpis.BY_KEY[key]
            self.cards[key] = StatCard(k.label)
            self.cards[key].setToolTip(f"{k.group}: {k.hint}" if k.hint else k.group)
            self.cards[key].hint.setTextFormat(Qt.TextFormat.RichText)
            grid.add(self.cards[key])
        self.grid_host.addWidget(grid)
        self._grid, self._keys = grid, keys

    def choose(self) -> None:
        dlg = KpiChooser(kpis.selection(self.db), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            kpis.set_selection(self.db, dlg.chosen())
            self.refresh()

    def refresh(self) -> None:
        keys = kpis.selection(self.db)
        if keys != self._keys:
            self._build_cards(keys)
        start, end = period_dates(self.period.currentText())
        prev = kpis.previous_period(start, end)
        now, before = kpis.compute(self.db, self.an, start, end), kpis.compute(self.db, self.an, *prev)
        self.period_hint.setText(f"{start} to {end} · compared with {prev[0]} to {prev[1]}")
        for key, card in self.cards.items():
            k = kpis.BY_KEY[key]
            text, tone = kpis.change(k, now[key], before[key])
            hint = (f"<span style='color:{TONE_COLOURS[tone]}'>{text}</span>" if text else "as of today")
            card.set(kpis.fmt(k, now[key]), hint + (f" · {k.hint}" if k.hint and key in kpis.NOW_KPIS else ""))
        rem = self.an.reminders()
        vehicles = self.db.q("SELECT * FROM vehicles WHERE status != 'Retired' ORDER BY reg")
        fill_table(self.table, ["Level", "Subject", "Reminder", "Due"],
                   [[r[h] for h in ("Level", "Subject", "Reminder", "Due")] for r in rem])
        rows, online = [], 0
        for v in vehicles:
            t = self.an.tracking(v)
            online += t["status"] == "Online"
            rows.append([v["reg"], t["status"], f"{t['speed']:.0f} km/h" if t["last_fix"] else "-", t["age"] or "-"])
        fill_table(self.fleet, ["Vehicle", "Tracking", "Speed", "Last seen"], rows)
        self.live.hint.setText(f"{online} of {len(vehicles)} online")  # type: ignore[attr-defined]
