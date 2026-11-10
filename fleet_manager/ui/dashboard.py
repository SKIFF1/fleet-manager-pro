from datetime import date, timedelta

from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..analytics import Analytics
from ..database import Database, div, money
from .common import StatCard, fill_table, label, make_table
from .responsive import AdaptiveBox, ResponsiveGrid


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


class DashboardTab(QWidget):
    CARDS = (("Active vehicles", "blue"), ("Dispatches (30d)", "accent"), ("Tonnes (30d)", "accent"),
             ("Revenue (30d)", "ok"), ("Total cost (30d)", "warn"), ("Margin (30d)", "ok"),
             ("Reminders", "bad"), ("Compliance flags (30d)", "bad"))

    def __init__(self, db: Database, an: Analytics) -> None:
        super().__init__()
        self.db, self.an = db, an
        self.cards: dict[str, StatCard] = {}
        grid = ResponsiveGrid(min_item_width=175, max_columns=4)
        for name, tone in self.CARDS:
            self.cards[name] = StatCard(name, tone)
            grid.add(self.cards[name])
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
        root.addWidget(grid)
        root.addWidget(panels, 1)

    def refresh(self) -> None:
        today = date.today()
        k = self.an.vehicle_kpis((today - timedelta(days=30)).isoformat(), today.isoformat())
        rev, cost = sum(r["Revenue"] for r in k), sum(r["Total cost"] for r in k)
        rem = self.an.reminders()
        vehicles = self.db.q("SELECT * FROM vehicles WHERE status != 'Retired' ORDER BY reg")
        active = sum(v["status"] == "Active" for v in vehicles)
        trips = sum(r["Trips"] for r in k)
        tonnes = sum(r["Tonnes"] for r in k)
        km = sum(r["Distance km"] for r in k)
        overdue = sum(r["Level"] == "OVERDUE" for r in rem)
        c = self.cards
        c["Active vehicles"].set(str(active), f"{len(vehicles) - active} in workshop")
        c["Dispatches (30d)"].set(str(trips), f"{km:,.0f} km travelled")
        c["Tonnes (30d)"].set(f"{tonnes:,.1f}", f"{div(tonnes, trips):,.1f} t per trip")
        c["Revenue (30d)"].set(money(rev), f"{money(div(rev, km))} per km")
        c["Total cost (30d)"].set(money(cost), f"{money(div(cost, km))} per km")
        c["Margin (30d)"].set(f"{div(rev - cost, rev) * 100:.1f}%", money(rev - cost))
        c["Reminders"].set(f"{overdue} / {len(rem) - overdue}", "overdue / due soon")
        c["Compliance flags (30d)"].set(str(sum(r["Compliance flags"] for r in k)), "across all dispatches")
        fill_table(self.table, ["Level", "Subject", "Reminder", "Due"],
                   [[r[h] for h in ("Level", "Subject", "Reminder", "Due")] for r in rem])
        rows, online = [], 0
        for v in vehicles:
            t = self.an.tracking(v)
            online += t["status"] == "Online"
            rows.append([v["reg"], t["status"], f"{t['speed']:.0f} km/h" if t["last_fix"] else "-", t["age"] or "-"])
        fill_table(self.fleet, ["Vehicle", "Tracking", "Speed", "Last seen"], rows)
        self.live.hint.setText(f"{online} of {len(vehicles)} online")  # type: ignore[attr-defined]
