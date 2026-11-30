from datetime import date, datetime, timedelta
from typing import Any

from .config import (DEFAULT_SPEED_LIMIT, DOC_WARN_DAYS, DRIVER_DOCS, MAX_COST_PER_KM, MIN_LOAD_FACTOR_PCT,
                     MIN_MARGIN_PCT, SERVICE_WARN_DAYS, SERVICE_WARN_KM, TRACK_IDLE_HOURS, TRACK_ONLINE_MIN,
                     TRAINING_WARN_DAYS, VEHICLE_DOCS)
from .database import Database, Row, div, haversine_km, money, parse_date
from .documents import owner_label

# ───────────────────────────── analytics ─────────────────────────────
class Analytics:
    """KPIs, costing, compliance checks and reminders.

    Tables are read once per refresh and grouped in Python rather than queried per truck: on the cloud database
    every query is a network round trip (~0.25 s), so per-truck queries made pages take a minute with a real fleet.
    """

    def __init__(self, db: Database) -> None:
        self.db = db
        self._memo: dict[tuple[str, int], Any] = {}

    def reset(self) -> None:
        self._memo.clear()

    def _cached(self, key: str, load: Any) -> Any:
        k = (key, 0)
        if k not in self._memo:
            self._memo[k] = load()
        return self._memo[k]

    def _by_id(self, table: str) -> dict[int, Row]:
        return self._cached(f"all_{table}", lambda: {r["id"]: r for r in self.db.q(f"SELECT * FROM {table}")})

    def _veh(self, vid: int) -> Row | None:
        return self._by_id("vehicles").get(vid)

    def unit_capacity(self, v: Row, trailer_id: int | None) -> float:
        """Payload of the unit on a dispatch: the trailer's for a horse with a trailer, else the truck's."""
        t = self._by_id("trailers").get(trailer_id) if trailer_id else None
        return float(t["capacity_t"] or 0) if t and t["capacity_t"] else float(v["capacity_t"] or 0)

    def _drv(self, did: int) -> Row | None:
        return self._by_id("drivers").get(did)

    def _grouped(self, key: str, sql: str, params: tuple = ()) -> dict[Any, list[Row]]:
        """Rows of one query grouped by the column named "_k"."""
        def load() -> dict[Any, list[Row]]:
            out: dict[Any, list[Row]] = {}
            for r in self.db.q(sql, params):
                out.setdefault(r["_k"], []).append(r)
            return out
        return self._cached(key, load)

    def fuel_stats(self, vid: int) -> tuple[float, float]:
        """(km per litre, price per litre) derived from the fuel log (full-tank method)."""
        k = ("fuel", vid)
        if k not in self._memo:
            rows = self._grouped("fuel_all", "SELECT vehicle_id AS _k, odometer, litres, cost FROM fuel_logs "
                                             "ORDER BY vehicle_id, odometer").get(vid, [])
            price = div(sum(r["cost"] for r in rows), sum(r["litres"] for r in rows))
            kmpl = 0.0
            if len(rows) >= 2:
                kmpl = div(rows[-1]["odometer"] - rows[0]["odometer"], sum(r["litres"] for r in rows[1:]))
            self._memo[k] = (kmpl, price)
        return self._memo[k]

    def fleet_kmpl(self) -> float:
        k = ("fleet", 0)
        if k not in self._memo:
            vals = [self.fuel_stats(i)[0] for i in self._by_id("vehicles")]
            vals = [x for x in vals if x > 0]
            self._memo[k] = sum(vals) / len(vals) if vals else 0.0
        return self._memo[k]

    def maint_per_km(self, vid: int) -> float:
        k = ("maint", vid)
        if k not in self._memo:
            cost = self._grouped("maint_cost", "SELECT vehicle_id AS _k, COALESCE(SUM(cost),0) AS c FROM service_logs "
                                               "GROUP BY vehicle_id").get(vid, [{"c": 0.0}])[0]["c"]
            km = self._grouped("disp_km", "SELECT vehicle_id AS _k, COALESCE(SUM(distance_km),0) AS k FROM dispatches "
                                          "WHERE status!='Cancelled' GROUP BY vehicle_id").get(vid, [{"k": 0.0}])[0]["k"]
            self._memo[k] = div(cost, km)
        return self._memo[k]

    def gps_km(self, vid: int, start: str, end: str) -> float:
        a, b = f"{start} 00:00:00", f"{end} 23:59:59"
        tracked = self._grouped(f"gps_has_{a}_{b}", "SELECT vehicle_id AS _k, COUNT(*) AS n FROM gps_points "
                                                    "WHERE ts BETWEEN ? AND ? GROUP BY vehicle_id", (a, b))
        if vid not in tracked:  # no points: skip the per-truck query (every truck until a tracker is connected)
            return 0.0
        pts = self.db.q("SELECT lat, lon FROM gps_points WHERE vehicle_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
                        (vid, f"{start} 00:00:00", f"{end} 23:59:59"))
        return sum(haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(pts, pts[1:]))

    def tracking(self, v: Row) -> Row:
        """Live tracking summary for one vehicle row: status, last fix and 24h telemetry."""
        last = self._grouped("last_fix", """SELECT g.vehicle_id AS _k, g.ts, g.lat, g.lon, g.speed, g.source
                                             FROM gps_points g JOIN (SELECT vehicle_id, MAX(ts) AS ts FROM gps_points
                                                                     GROUP BY vehicle_id) m
                                               ON m.vehicle_id = g.vehicle_id AND m.ts = g.ts""").get(v["id"], [None])[0]
        out: Row = {"status": "No data", "last_fix": "", "lat": None, "lon": None, "speed": 0.0, "age": "", "source": "",
                    "km_24h": 0.0, "max_24h": 0.0, "avg_24h": 0.0, "speeding_24h": 0, "points_24h": 0}
        if not v.get("tracking_enabled", 1):
            out["status"] = "Disabled"
        if not last:
            return out
        try:
            ts = datetime.fromisoformat(last["ts"])
        except ValueError:
            return out
        age = datetime.now() - ts
        mins = age.total_seconds() / 60
        if out["status"] != "Disabled":
            out["status"] = ("Online" if mins <= TRACK_ONLINE_MIN else
                             "Idle" if mins <= TRACK_IDLE_HOURS * 60 else "Offline")
        out.update(last_fix=last["ts"], lat=last["lat"], lon=last["lon"], speed=last["speed"] or 0.0,
                   source=last["source"] or "Manual / import",
                   age=("just now" if mins < 1 else f"{mins:.0f} min ago" if mins < 90 else
                        f"{mins / 60:.0f} h ago" if mins < 48 * 60 else f"{mins / 1440:.0f} days ago"))
        since = (ts - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        pts = self.db.q("SELECT lat, lon, speed FROM gps_points WHERE vehicle_id=? AND ts >= ? ORDER BY ts",
                        (v["id"], since))
        limit = v.get("speed_limit_kmh") or DEFAULT_SPEED_LIMIT
        speeds = [p["speed"] or 0.0 for p in pts]
        out.update(points_24h=len(pts), max_24h=max(speeds, default=0.0),
                   avg_24h=div(sum(s for s in speeds if s > 0), sum(1 for s in speeds if s > 0)),
                   speeding_24h=sum(s > limit for s in speeds),
                   km_24h=sum(haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(pts, pts[1:])))
        return out

    def next_service(self, v: Row) -> tuple[str, str]:
        """(human text, level) for the vehicle's next service by km or date, whichever is sooner."""
        left_km = v["last_service_km"] + v["service_interval_km"] - v["odometer"]
        last = parse_date(v["last_service_date"])
        left_days = ((last + timedelta(days=int(v["service_interval_days"]))) - date.today()).days if last else None
        if left_km <= 0 or (left_days is not None and left_days < 0):
            level = "OVERDUE"
        elif left_km <= SERVICE_WARN_KM or (left_days is not None and left_days <= SERVICE_WARN_DAYS):
            level = "DUE SOON"
        else:
            level = "OK"
        text = f"{left_km:,.0f} km" + (f" / {left_days} days" if left_days is not None else "")
        return text, level

    def costing(self, d: Row) -> dict[str, float]:
        kmpl, price = self.fuel_stats(d["vehicle_id"])
        km = float(d["distance_km"])
        fuel = div(km, kmpl) * price
        maint = self.maint_per_km(d["vehicle_id"]) * km
        total = fuel + maint + d["driver_cost"] + d["toll_cost"] + d["other_cost"]
        margin = d["revenue"] - total
        return {"fuel": fuel, "maint": maint, "total": total, "margin": margin,
                "margin_pct": div(margin, d["revenue"]) * 100,
                "cost_km": div(total, km), "cost_t": div(total, d["tonnage"])}

    def issues(self, d: Row, costing: bool = True) -> list[str]:
        """Compliance + costing checks for one dispatch."""
        out: list[str] = []
        when = parse_date(d["date"]) or date.today()
        v, dr = self._veh(d["vehicle_id"]), self._drv(d["driver_id"])
        if d["status"] == "Cancelled":
            return out
        if v is None:
            out.append("Vehicle not found")
        else:
            if v["status"] != "Active":
                out.append(f"Vehicle status is '{v['status']}'")
            for key, label in VEHICLE_DOCS:
                exp = parse_date(v[key])
                if exp and exp < when:
                    out.append(f"{label} expired {exp}")
            cap = self.unit_capacity(v, d.get("trailer_id"))
            t = self._by_id("trailers").get(d.get("trailer_id")) if d.get("trailer_id") else None
            if t and t["status"] != "Active":
                out.append(f"Trailer {t['asset_code']} status is '{t['status']}'")
            if cap > 0 and d["tonnage"] > cap:
                out.append(f"Overload: {d['tonnage']:.1f} t on {cap:.1f} t capacity")
            elif cap > 0 and d["tonnage"] / cap * 100 < MIN_LOAD_FACTOR_PCT:
                out.append(f"Low load factor {d['tonnage'] / cap * 100:.0f}%")
            if when >= date.today() and v["odometer"] >= v["last_service_km"] + v["service_interval_km"]:
                out.append("Vehicle overdue for service (km)")
        if dr is None:
            out.append("Driver not found")
        else:
            if dr["status"] != "Active":
                out.append(f"Driver status is '{dr['status']}'")
            for key, label in DRIVER_DOCS:
                exp = parse_date(dr[key])
                if exp and exp < when:
                    out.append(f"Driver {label.lower()} expired {exp}")
        if d["distance_km"] <= 0:
            out.append("No distance recorded")
        if costing and d["distance_km"] > 0:
            c = self.costing(d)
            if d["revenue"] > 0 and c["margin"] < 0:
                out.append(f"Loss-making ({money(c['margin'])})")
            elif d["revenue"] > 0 and c["margin_pct"] < MIN_MARGIN_PCT:
                out.append(f"Margin {c['margin_pct']:.1f}% below {MIN_MARGIN_PCT:.0f}% minimum")
            if c["cost_km"] > MAX_COST_PER_KM:
                out.append(f"Cost/km {money(c['cost_km'])} above {money(MAX_COST_PER_KM)} limit")
        return out

    def reminders(self) -> list[Row]:
        today, out = date.today(), []

        def add(level: str, subject: str, what: str, due: str) -> None:
            if level:
                out.append({"Level": level, "Subject": subject, "Reminder": what, "Due": due})

        def by_days(left: int, warn: int) -> str:
            return "OVERDUE" if left < 0 else "DUE SOON" if left <= warn else ""

        for v in self.db.q("SELECT * FROM vehicles WHERE status != 'Retired'"):
            for key, label in VEHICLE_DOCS:
                exp = parse_date(v[key])
                if exp:
                    add(by_days((exp - today).days, DOC_WARN_DAYS), v["reg"], f"{label} expiry", exp.isoformat())
            due_km = v["last_service_km"] + v["service_interval_km"]
            left_km = due_km - v["odometer"]
            add("OVERDUE" if left_km <= 0 else "DUE SOON" if left_km <= SERVICE_WARN_KM else "",
                v["reg"], "Service by mileage", f"{due_km:,.0f} km ({left_km:,.0f} km left)")
            last = parse_date(v["last_service_date"])
            if last:
                due = last + timedelta(days=int(v["service_interval_days"]))
                add(by_days((due - today).days, SERVICE_WARN_DAYS), v["reg"], "Service by date", due.isoformat())
        for dr in self.db.q("SELECT * FROM drivers WHERE status = 'Active'"):
            for key, label in DRIVER_DOCS:
                exp = parse_date(dr[key])
                if exp:
                    add(by_days((exp - today).days, DOC_WARN_DAYS), dr["name"], f"{label} expiry", exp.isoformat())
            for tr in self._grouped("training", "SELECT driver_id AS _k, * FROM driver_training WHERE status IS NULL "
                                                "OR status!='Expired' ORDER BY driver_id, next_due_date").get(dr["id"], []):
                due = parse_date(tr["next_due_date"]) or parse_date(tr["last_date"])
                if due:
                    add(by_days((due - today).days, TRAINING_WARN_DAYS), dr["name"], tr["title"], due.isoformat())
        horizon = (today + timedelta(days=DOC_WARN_DAYS)).isoformat()
        for d in self.db.q("SELECT doc_type, entity_type, entity_id, expiry_date FROM documents "
                           "WHERE expiry_date IS NOT NULL AND expiry_date <= ?", (horizon,)):
            exp = parse_date(d["expiry_date"])
            if exp:
                add(by_days((exp - today).days, DOC_WARN_DAYS), owner_label(self.db, d["entity_type"], d["entity_id"]),
                    f"{d['doc_type']} document expiry", exp.isoformat())
        out.sort(key=lambda r: r["Level"] != "OVERDUE")
        return out

    def dispatch_rows(self, start: str, end: str, vid: int | None = None) -> list[Row]:
        return self.db.q(
            """SELECT d.*, v.reg AS reg, v.asset_code AS horse_code, dr.name AS driver,
                      t.asset_code AS trailer_code, t.plate AS trailer_plate, co.name AS co_driver
               FROM dispatches d JOIN vehicles v ON v.id = d.vehicle_id JOIN drivers dr ON dr.id = d.driver_id
               LEFT JOIN trailers t ON t.id = d.trailer_id LEFT JOIN drivers co ON co.id = d.co_driver_id
               WHERE d.date BETWEEN ? AND ? AND (? IS NULL OR d.vehicle_id = ?) ORDER BY d.date, d.id""",
            (start, end, vid, vid))

    def vehicle_kpis(self, start: str, end: str, vid: int | None = None) -> list[Row]:
        self.reset()
        days = max((date.fromisoformat(end) - date.fromisoformat(start)).days + 1, 1)
        fleet = self.fleet_kmpl()
        out: list[Row] = []
        p = (start, end)
        disp = self._grouped(f"kpi_d_{p}", "SELECT vehicle_id AS _k, * FROM dispatches WHERE date BETWEEN ? AND ? "
                                           "AND status!='Cancelled' ORDER BY vehicle_id, date, id", p)
        fuel = self._grouped(f"kpi_f_{p}", "SELECT vehicle_id AS _k, COALESCE(SUM(litres),0) AS l, "
                                           "COALESCE(SUM(cost),0) AS c FROM fuel_logs WHERE date BETWEEN ? AND ? "
                                           "GROUP BY vehicle_id", p)
        serv = self._grouped(f"kpi_s_{p}", "SELECT vehicle_id AS _k, COALESCE(SUM(cost),0) AS c FROM service_logs "
                                           "WHERE date BETWEEN ? AND ? GROUP BY vehicle_id", p)
        for v in sorted(self._by_id("vehicles").values(), key=lambda r: r["reg"]):
            if vid is not None and v["id"] != vid:
                continue
            i = v["id"]
            ds = disp.get(i, [])
            f = fuel.get(i, [{"l": 0.0, "c": 0.0}])[0]
            maint = serv.get(i, [{"c": 0.0}])[0]["c"]
            km = sum(d["distance_km"] for d in ds)
            tonnes = sum(d["tonnage"] for d in ds)
            tkm = sum(d["tonnage"] * d["distance_km"] for d in ds)
            rev = sum(d["revenue"] for d in ds)
            drv = sum(d["driver_cost"] for d in ds)
            toll = sum(d["toll_cost"] for d in ds)
            oth = sum(d["other_cost"] for d in ds)
            total = f["c"] + maint + drv + toll + oth
            kmpl = div(km, f["l"])
            life = self.fuel_stats(i)[0]
            loads = [d["tonnage"] / c * 100 for d in ds if (c := self.unit_capacity(v, d.get("trailer_id"))) > 0]
            kg_per_km = div(tonnes * 1000.0, km)
            out.append({
                "Vehicle": v["reg"], "Trips": len(ds), "Distance km": km, "GPS km": self.gps_km(i, start, end),
                "Tonnes": tonnes, "Tonne-km": tkm, "Kg delivered / km": kg_per_km,
                "Load factor %": sum(loads) / len(loads) if loads else 0.0,
                "Utilisation %": len({d["date"] for d in ds}) / days * 100,
                "Fuel L": f["l"], "Fuel cost": f["c"], "km/L": kmpl, "L/100km": div(100, kmpl),
                "km/L vs fleet %": (life / fleet - 1) * 100 if life > 0 and fleet > 0 else 0.0,
                "Maintenance": maint, "Driver cost": drv, "Toll": toll, "Other": oth,
                "Total cost": total, "Revenue": rev, "Margin": rev - total,
                "Margin %": div(rev - total, rev) * 100,
                "Cost/km": div(total, km), "Cost/tonne": div(total, tonnes), "Cost/kg": div(total, tonnes * 1000.0),
                "Cost/tonne-km": div(total, tkm), "Revenue/km": div(rev, km),
                "Compliance flags": sum(len(self.issues(d, costing=False)) for d in ds),
            })
        return out


