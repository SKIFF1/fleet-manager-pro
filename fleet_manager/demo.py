import random
from datetime import date, datetime, timedelta

from .config import PRODUCT_LINES
from .database import Database
from .documents import add_bytes
from .records import _exp
from .ui.gps import simulate_track

def seed_demo(db: Database) -> None:
    if db.one("SELECT 1 AS x FROM vehicles"):
        return
    with db.transaction():  # one commit instead of thousands: seconds instead of half a minute
        db.allow_history_load()  # demo history has trips already in transit or completed
        _seed(db)


def _seed(db: Database) -> None:
    rnd = random.Random(7)
    today = date.today()
    specs = [("ABC 1234", "Isuzu FTR 800", 8.0, 60000, 5.2), ("ADH 5678", "Hino 500", 10.0, 150000, 4.4),
             ("AEF 9012", "Scania R450", 28.0, 240000, 2.7), ("AGK 3456", "Isuzu NPR", 4.0, 40000, 7.0)]
    routes = [("Harare", "Bulawayo", 440), ("Harare", "Mutare", 265), ("Bulawayo", "Mutare", 560),
              ("Harare", "Gweru", 275), ("Harare", "Chitungwiza", 30), ("Bulawayo", "Victoria Falls", 440)]
    vids: list[int] = []
    for reg, model, cap, odo, _ in specs:
        vids.append(db.x(
            """INSERT INTO vehicles (reg, model, capacity_t, fuel_type, odometer, service_interval_km, service_interval_days,
               last_service_km, last_service_date, licence_expiry, insurance_expiry, cof_expiry, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'Active')""",
            (reg, model, cap, "Diesel", odo, 10000, 180, odo - 4000, _exp(-45), _exp(rnd.randint(-5, 200)),
             _exp(rnd.randint(10, 300)), _exp(rnd.randint(20, 300)))))
        db.x("INSERT INTO service_logs (vehicle_id, date, odometer, description, cost) VALUES (?,?,?,?,?)",
             (vids[-1], _exp(-45), odo - 4000, "Full service", 350.0))
    dids = [db.x("INSERT INTO drivers (name, licence_no, licence_class, licence_expiry, medical_expiry, phone) VALUES (?,?,?,?,?,?)",
                 (n, f"DL-{10000 + i * 111}", "Class 2", _exp(rnd.randint(-10, 400)), _exp(rnd.randint(-10, 300)), "")) 
            for i, n in enumerate(["Tendai Moyo", "Farai Ncube", "Blessing Dube", "Tatenda Sibanda"])]
    odo_now = [s[3] for s in specs]
    since_fill = [0.0] * len(specs)
    n_ref = 1
    for back in range(60, -1, -1):
        d = today - timedelta(days=back)
        for k, vid in enumerate(vids):
            if rnd.random() > 0.65:
                continue
            o, dest, one_way = rnd.choice(routes)
            cap, kmpl = specs[k][2], specs[k][4]
            dist = float(one_way * 2)
            ton = round(cap * rnd.uniform(0.35, 1.08), 1)
            status = "Completed" if back > 0 else rnd.choice(["Planned", "In transit"])
            db.x("""INSERT INTO dispatches (ref, date, vehicle_id, driver_id, origin, destination, product_line, tonnage,
                    distance_km, revenue, driver_cost, toll_cost, other_cost, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (f"DSP-{n_ref:04d}", d.isoformat(), vid, dids[k], o, dest, rnd.choice(PRODUCT_LINES), ton, dist,
                  round(dist * (0.55 + ton * 0.06), 2), round(20 + dist * 0.05, 2), round(dist * 0.03, 2),
                  rnd.choice([0, 0, 0, 10, 25, 40, 350]), status))
            n_ref += 1
            odo_now[k] += dist
            since_fill[k] += dist
            if since_fill[k] >= 700:
                litres = since_fill[k] / kmpl * rnd.uniform(0.95, 1.05)
                db.x("INSERT INTO fuel_logs (vehicle_id, date, litres, cost, odometer, station) VALUES (?,?,?,?,?,?)",
                     (vid, d.isoformat(), round(litres, 1), round(litres * rnd.uniform(1.55, 1.75), 2), odo_now[k], "Main depot"))
                since_fill[k] = 0.0
    depots = ["Harare", "Harare", "Bulawayo", "Harare"]
    for k, (vid, odo) in enumerate(zip(vids, odo_now)):
        # recent services so the fleet shows a mix of OK / due soon / overdue rather than all overdue
        svc_km = odo - (2500, 9400, 11200, 6000)[k % 4]
        svc_date = (today - timedelta(days=(30, 160, 120, 60)[k % 4])).isoformat()
        db.x("INSERT INTO service_logs (vehicle_id, date, odometer, description, cost) VALUES (?,?,?,?,?)",
             (vid, svc_date, svc_km, "Interim service - oil, filters, brake check", 220.0))
        db.x("""UPDATE vehicles SET odometer=?, last_service_km=?, last_service_date=?, tracker_id=?, home_depot=?,
                speed_limit_kmh=?, report_interval_s=?, vehicle_type=?, engine_size_l=?, payload_kg=? WHERE id=?""",
             (odo, svc_km, svc_date, f"TRK-{860000 + vid * 1379}", depots[k], 80 if specs[k][2] >= 10 else 90, 300,
              "Heavy duty" if specs[k][2] >= 8 else "Light duty", specs[k][2] * 0.6 + 2.5, specs[k][2] * 1000, vid))
        # the last vehicle stopped reporting a few hours ago so the fleet shows a mix of tracking states
        simulate_track(db, vid, n=120, end=datetime.now() - timedelta(hours=5) if k == len(vids) - 1 else None)
        reg = specs[k][0]
        for days_ago, kind, msg in ((60, "Note", f"{reg} commissioned at {depots[k]} depot"),
                                    (45, "Service", f"Full service at {specs[k][3] - 4000:,.0f} km"),
                                    (rnd.randint(3, 20), "Inspection", "Pre-trip inspection passed, no defects"),
                                    (rnd.randint(0, 2), "Tracking", "GPS tracker online and reporting every 5 min")):
            db.x("INSERT INTO vehicle_updates (vehicle_id, ts, kind, message, author) VALUES (?,?,?,?,?)",
                 (vid, (datetime.now() - timedelta(days=days_ago, hours=rnd.randint(0, 8))).strftime("%Y-%m-%d %H:%M:%S"),
                  kind, msg, "Fleet controller"))
    db.x("UPDATE vehicles SET status='In workshop' WHERE id=?", (vids[1],))
    # every dispatch gets a load line; drivers get app emails; most fuel fills get a receipt (POP)
    db.x("""INSERT INTO dispatch_lines (dispatch_id, line_no, product, description, unit, quantity, weight_t)
            SELECT id, 1, product_line, '', 't', tonnage, tonnage FROM dispatches""")
    # customers, and delivery stops for every dispatch (one in three drops at two customers)
    customers = [("Fresh Mart Wholesale", "Mutare"), ("Lowveld Traders", "Masvingo"), ("Copper Belt Stores", "Bulawayo"),
                 ("City Beverages", "Gweru"), ("Victoria Retail Group", "Victoria Falls"), ("Agri Hub Co-op", "Mutare")]
    cids = [db.x("INSERT INTO customers (name, contact, phone, address) VALUES (?,?,?,?)",
                 (n, "Receiving clerk", f"+263 77 {300 + i:03d} {1000 + i * 37:04d}", f"{n} depot, {town}"))
            for i, (n, town) in enumerate(customers)]
    stops, split = [], []
    for k, d in enumerate(db.q("SELECT id, destination, tonnage, status FROM dispatches ORDER BY id")):
        done = d["status"] == "Completed"
        c1 = k % len(cids)
        stops.append((d["id"], 1, cids[c1], customers[c1][0], d["destination"], "Delivered" if done else "Pending",
                      "Receiving clerk" if done else ""))
        if k % 3 == 0:
            c2 = (k + 2) % len(cids)
            stops.append((d["id"], 2, cids[c2], customers[c2][0], f"{d['destination']} industrial area",
                          ("Partial" if k % 9 == 0 else "Delivered") if done else "Pending", "Stores manager" if done else ""))
            split.append((d["id"], round(d["tonnage"] * 0.4, 3)))
    db.many("INSERT INTO dispatch_stops (dispatch_id, stop_no, customer_id, customer, location, status, received_by) "
            "VALUES (?,?,?,?,?,?,?)", stops)
    for did, part in split:  # the second customer takes 40% of the load as its own line
        db.x("UPDATE dispatch_lines SET quantity=quantity-?, weight_t=weight_t-? WHERE dispatch_id=? AND line_no=1",
             (part, part, did))
        db.x("""INSERT INTO dispatch_lines (dispatch_id, line_no, product, description, unit, quantity, weight_t, stop_no)
                SELECT dispatch_id, 2, product, 'Second drop', unit, ?, ?, 2 FROM dispatch_lines
                WHERE dispatch_id=? AND line_no=1""", (part, part, did))
    names: dict[int, list[str]] = {}
    for s in stops:
        names.setdefault(s[0], []).append(s[3])
    db.many("UPDATE dispatches SET customer=? WHERE id=?", [(", ".join(v), k) for k, v in names.items()])
    _trip_history(db, rnd, dids)
    _planning(db, rnd, vids, dids, customers)
    _workshop(db, vids)
    _assets(db, vids, dids)
    _vault(db, rnd)
    _releases(db, rnd)
    _trip_events(db, rnd)
    for i, n in enumerate(["tendai", "farai", "blessing", "tatenda"]):
        db.x("UPDATE drivers SET email=? WHERE id=?", (f"{n}@drivers.example.com", dids[i]))
    fills = db.q("SELECT f.id, f.date, f.litres, f.cost, f.station, v.reg FROM fuel_logs f "
                 "JOIN vehicles v ON v.id=f.vehicle_id ORDER BY f.date, f.id")
    for f in fills[:-3]:
        add_bytes(db, _receipt_pdf(f), f"receipt_{f['reg'].replace(' ', '')}_{f['date']}.pdf", "Fuel receipt (POP)",
                  "fuel", f["id"], title=f"Fuel receipt {f['reg']} {f['date']}", uploaded_by="Demo data")
    if not db.one("SELECT 1 AS x FROM tracking_providers"):
        db.x("INSERT INTO tracking_providers (name, kind, enabled, is_primary) VALUES ('Demo simulator', 'simulator', 1, 1)")
    db.log_update(vids[1], "Status", "Status changed from Active to In workshop - brake pads and clutch")


def _planning(db: Database, rnd: random.Random, vids: list[int], dids: list[int],
              customers: list[tuple[str, str]]) -> None:
    """Regular drivers, where each load's demand came from, and what was actually loaded on started trips."""
    from .planning import set_regular_driver
    start = (date.today() - timedelta(days=90)).isoformat()
    for vid, did in zip(vids, dids):
        set_regular_driver(db, vid, did, start)
    requesters = [("Customer order", name, "Receiving clerk") for name, _ in customers] + [
        ("Branch / depot transfer", "Bulawayo branch", "Branch manager 0712 445 210"),
        ("Stock replenishment", "Mutare depot", "Stores 0773 118 902"),
        ("Internal request", "Sales department", "Sales desk ext 204")]
    for d in db.q("SELECT id, date, status, customer FROM dispatches ORDER BY id"):
        kind, who, contact = rnd.choice(requesters)
        if kind == "Customer order" and d["customer"]:
            who = d["customer"].split(", ")[0]
        required = (date.fromisoformat(d["date"]) + timedelta(days=rnd.choice((0, 1, 1, 2)))).isoformat()
        db.x("""UPDATE dispatches SET demand_type=?, requested_by=?, requester_contact=?, order_ref=?, required_date=?
                WHERE id=?""", (kind, who, contact, f"PO-{40000 + d['id'] * 7}", required, d["id"]))
        if d["status"] in ("In transit", "Completed"):  # loaded at Start trip: mostly as planned, sometimes short
            for line in db.q("SELECT id, unit, quantity, weight_t FROM dispatch_lines WHERE dispatch_id=?", (d["id"],)):
                factor = 1.0 if rnd.random() < 0.7 else rnd.choice((0.95, 0.97, 0.98, 1.02))
                db.x("UPDATE dispatch_lines SET loaded_qty=?, loaded_weight_t=? WHERE id=?",
                     (round(line["quantity"] * factor, 3), round(line["weight_t"] * factor, 3), line["id"]))
            db.x("""UPDATE dispatches SET loaded_at=date || ' 07:30:00', loaded_by='Fleet controller',
                    loaded_t=(SELECT SUM(loaded_weight_t) FROM dispatch_lines WHERE dispatch_id=dispatches.id)
                    WHERE id=?""", (d["id"],))


def _workshop(db: Database, vids: list[int]) -> None:
    """A month of workshop jobs: some on time, one late, one in progress (the truck already in the workshop)."""
    from . import workshop
    now = datetime.now()

    def at(days: float) -> str:
        return (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

    def due(days: float) -> str:
        return (now - timedelta(days=days)).date().isoformat()

    history = [  # (truck, kind, job, opened days ago, due days ago, started, done, labour, parts, off road)
        (0, "Tyres", "Replace two rear tyres", 28, 26, 27, 26.5, 40, 520, True),
        (2, "Repair", "Air leak on trailer brake line", 21, 19, 20.5, 20, 60, 35, True),
        (3, "Service", "Scheduled service", 18, 15, 16, 15.5, 90, 140, True),
        (1, "Repair", "Clutch slipping under load", 12, 10, 11, 7, 180, 640, True),  # late: 4 days off the road
        (0, "Inspection", "Pre-COF inspection", 6, 2, 3, 2.8, 35, 0, False),
    ]
    for k, kind, title, opened, due_ago, started, done, labour, parts, off in history:
        wid = workshop.open_order(db, vids[k], kind, title, source="Office", priority="Normal", due_date=due(due_ago),
                                  off_road=off, workshop="Main workshop", assigned_to="T. Chikwanha", when=at(opened))
        workshop.set_status(db, wid, "In progress", when=at(started))
        workshop.complete(db, wid, "Done as requested", None, labour, parts, when=at(done))
    wid = workshop.open_order(db, vids[1], "Repair", "Brake pads and clutch", "Driver reported brake fade.",
                              priority="High", off_road=True, workshop="Main workshop", assigned_to="T. Chikwanha",
                              when=at(2))
    workshop.set_status(db, wid, "Waiting parts", when=at(1.5))
    workshop.open_order(db, vids[3], "Defect", "Defect: Wipers smear", "Found on the pre-dispatch checklist.",
                        source="Checklist", priority="Low", when=at(1))


def _assets(db: Database, vids: list[int], dids: list[int]) -> None:
    """Asset codes, the Scania as a horse with trailers (one swap in its history), co-drivers on long trips."""
    from . import assets
    now = datetime.now()
    horse = vids[2]  # Scania R450
    for vid in vids:
        ttype = "Tractor_Horse" if vid == horse else "Rigid_Truck"
        db.x("UPDATE vehicles SET truck_type=?, asset_code=?, chassis_no=? WHERE id=?",
             (ttype, assets.next_code(db, "HRS" if vid == horse else "RGD"), f"VIN{900000 + vid * 7919}", vid))
    db.x("UPDATE vehicles SET capacity_t=0 WHERE id=?", (horse,))  # a horse carries nothing itself
    tids = [db.x("""INSERT INTO trailers (asset_code, plate, trailer_type, chassis_no, capacity_t, axles, status, home_depot)
                    VALUES (?,?,?,?,?,?,'Active','Harare')""",
                 (assets.next_code(db, "TRL"), plate, kind, f"TCH{500000 + i * 311}", cap, axles))
            for i, (plate, kind, cap, axles) in enumerate((("TRL 7781", "Flatbed", 30.0, 3), ("TRL 7782", "Tipper", 32.0, 3),
                                                           ("TRL 7783", "Tanker", 28.0, 3)))]
    stamp = lambda days: (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    assets.couple(db, tids[1], horse, reason="Commissioned", when=stamp(60))
    assets.couple(db, tids[0], horse, reason="Tipper to workshop: hydraulic leak", when=stamp(20))
    db.x("UPDATE dispatches SET trailer_id=? WHERE vehicle_id=? AND date < ?", (tids[1], horse, stamp(20)[:10]))
    db.x("UPDATE dispatches SET trailer_id=? WHERE vehicle_id=? AND date >= ?", (tids[0], horse, stamp(20)[:10]))
    # long trips get a co-driver (the next driver in the list)
    for d in db.q("SELECT id, driver_id FROM dispatches WHERE distance_km >= 800"):
        db.x("UPDATE dispatches SET co_driver_id=? WHERE id=?", (dids[(dids.index(d["driver_id"]) + 1) % len(dids)], d["id"]))


def _scan_pdf(title: str, number: str) -> bytes:
    """A small one-page PDF standing in for a scanned document."""
    text = f"{title} {number}".replace("(", "").replace(")", "")
    stream = f"BT /F1 18 Tf 60 760 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _vault(db: Database, rnd: random.Random) -> None:
    """Every truck, trailer and driver gets its DRC documents: mostly valid, some expiring soon, a few expired
    (holds), and one renewal so the archive is not empty."""
    from . import vault
    today = date.today()
    special = {("trailer", "TRL-003", "TRAILER_INSURANCE"): -4,          # tanker insurance lapsed: trailer on hold
               ("vehicle", "RGD-002", "CONTROLE_TECHNIQUE"): 12,         # due soon
               ("driver", "Blessing Dube", "SIX_MONTH_REEVALUATION_CERT"): 9,
               ("driver", "Tatenda Sibanda", "MEDICAL_FITNESS_CERT"): 25}
    owners = [("vehicle", v["id"], v["asset_code"]) for v in db.q("SELECT id, asset_code FROM vehicles")] +              [("trailer", t["id"], t["asset_code"]) for t in db.q("SELECT id, asset_code FROM trailers")] +              [("driver", d["id"], d["name"]) for d in db.q("SELECT id, name FROM drivers")]
    for kind, oid, key in owners:
        for dt in vault.types_for(kind):
            if not dt.required and rnd.random() < 0.5:
                continue
            days = special.get((kind, key, dt.code), rnd.randint(45, 400))
            number = f"{dt.code[:3]}-{rnd.randint(100000, 999999)}"
            issued = (today - timedelta(days=rnd.randint(30, 300))).isoformat()
            expiry = (today + timedelta(days=days)).isoformat() if dt.expires else None
            vault.add_version(db, kind, oid, dt.code, document_number=number, expiry_date=expiry, issue_date=issued,
                              data=_scan_pdf(dt.label, number), filename=f"{dt.code.lower()}_{key}.pdf".replace(" ", "_"),
                              capture_mode=rnd.choice(("SCAN", "FILE_UPLOAD")),
                              when=f"{issued} 09:00:00")
    # one renewal: the horse's insurance was renewed, the old policy is in the archive
    horse = db.one("SELECT id FROM vehicles WHERE truck_type='Tractor_Horse' LIMIT 1")
    if horse:
        number = f"SON-{rnd.randint(100000, 999999)}"
        vault.add_version(db, "vehicle", horse["id"], "INSURANCE_SONAS", document_number=number,
                          expiry_date=(today + timedelta(days=365)).isoformat(), issue_date=today.isoformat(),
                          data=_scan_pdf("Insurance SONAS", number), filename="insurance_renewal.pdf",
                          capture_device="MOBILE", capture_mode="SCAN")
    vault.check_expiries(db)


def _releases(db: Database, rnd: random.Random) -> None:
    """Gate history for started trips: plan snapshot, gate pass, recheck runs (some failing first), a few
    substitutions with reason codes, and pouches back in the safe for completed trips."""
    from .verifier import CHECKS
    drivers = [r["id"] for r in db.q("SELECT id FROM drivers ORDER BY id")]
    trips = db.q("SELECT * FROM dispatches WHERE status IN ('In transit', 'Completed') ORDER BY date, id")
    per_day: dict[str, int] = {}
    for d in trips:
        day = d["date"]
        per_day[day] = per_day.get(day, 0) + 1
        gate = f"GP-{day[2:4]}{day[5:7]}{day[8:10]}-{per_day[day]:02d}"
        planned_driver, reason, note = d["driver_id"], "", ""
        if rnd.random() < 0.08:  # driver swapped at the gate
            planned_driver = rnd.choice([x for x in drivers if x != d["driver_id"]])
            reason, note = "DRIVER_UNAVAILABLE", "planned driver off sick"
        at = f"{day} 06:{rnd.randint(0, 59):02d}:00"
        db.x("""UPDATE dispatches SET planned_vehicle_id=vehicle_id, planned_trailer_id=trailer_id,
                planned_driver_id=?, planned_co_driver_id=co_driver_id, substitution_reason=?, substitution_note=?,
                released_at=?, released_by='Gate officer', gate_pass_no=?, route_name=origin || ' - ' || destination,
                planned_departure_at=?, planned_arrival_at=?, planned_turnaround_h=?, planned_fuel_l=ROUND(distance_km / 3.0)
                WHERE id=?""", (planned_driver, reason, note, at, gate, f"{day} 06:00:00",
                                f"{day} {min(6 + int((d['distance_km'] or 0) / 2 / 60) + 1, 23):02d}:00:00", 4.0, d["id"]))
        runs = 2 if rnd.random() < 0.12 else 1  # some trips fail a check first (wrong serial read, pouch label)
        for run in range(1, runs + 1):
            failing = 2 if run < runs else None
            db.many("""INSERT INTO dispatch_verifications (dispatch_id, run_no, stage, check_no, check_name, result,
                       detail, checked_by, checked_at) VALUES (?,?,'RELEASE',?,?,?,?,'Gate officer',?)""",
                    [(d["id"], run, n, name, "FAIL" if n == failing else "PASS",
                      "Document mismatch: serial read wrongly" if n == failing else "ok", at) for n, name in CHECKS.items()])
    for t in db.q("SELECT id FROM trailers"):
        open_trip = db.one("SELECT id FROM dispatches WHERE trailer_id=? AND status='In transit' ORDER BY date DESC LIMIT 1",
                           (t["id"],))
        if open_trip:
            db.x("UPDATE trailers SET pouch_status='ISSUED_TO_DRIVER', pouch_dispatch_id=? WHERE id=?",
                 (open_trip["id"], t["id"]))


def _trip_events(db: Database, rnd: random.Random) -> None:
    """Trip history: departures, border / checkpoint delays, breakdowns, an accident with its 24-hour report clock,
    arrivals, returns and closed post-trip sheets with the custody locks; two trips wait for their trip sheet."""
    from datetime import datetime as dt
    now = dt.now()

    def ev(did: int, kind: str, at: dt, **kw: object) -> None:
        due = (at + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S") if kind == "ACCIDENT" else None
        db.x("""INSERT INTO trip_events (dispatch_id, event_type, at, location, details, delay_mins, report_due_at,
                report_filed_at, reported_by) VALUES (?,?,?,?,?,?,?,?,'Ops desk')""",
             (did, kind, at.strftime("%Y-%m-%d %H:%M:%S"), kw.get("location", ""), kw.get("details", ""),
              kw.get("delay", 0), due, kw.get("filed")))

    borders = ["Kasumbalesa border", "Likasi weighbridge", "Kolwezi checkpoint", "Plumtree border", "Beitbridge"]
    trips = db.q("SELECT * FROM dispatches WHERE status IN ('In transit', 'Completed') ORDER BY date, id")
    completed = [d for d in trips if d["status"] == "Completed"]
    pending = {d["id"] for d in completed[-2:]}  # the two most recent wait for their trip sheet
    for i, d in enumerate(trips):
        dep = dt.fromisoformat(d["date"] + " 06:00:00") + timedelta(minutes=rnd.choice((0, 5, 10, 20, 45)))
        hours = max((d["distance_km"] or 100) / 2 / 55, 1.0)
        ev(d["id"], "DEPARTED", dep)
        delay = 0
        if rnd.random() < 0.45:
            delay = rnd.choice((30, 45, 90, 150, 240))
            ev(d["id"], "CHECKPOINT", dep + timedelta(hours=hours / 2), location=rnd.choice(borders), delay=delay)
        if rnd.random() < 0.06:
            ev(d["id"], "BREAKDOWN", dep + timedelta(hours=hours * 0.7), location="on the road", details="tyre burst",
               delay=180)
            delay += 180
        if d["status"] == "In transit":
            state = "DISPATCHED_EN_ROUTE"
            if i % 5 == 0:
                ev(d["id"], "DELAY", now - timedelta(hours=1), location=rnd.choice(borders), delay=60, details="queue")
                state = "AT_CHECKPOINT_DELAYED"
            db.x("UPDATE dispatches SET trip_state=?, trip_state_at=? WHERE id=?",
                 (state, (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"), d["id"]))
            continue
        arrive = dep + timedelta(hours=hours) + timedelta(minutes=delay)
        ev(d["id"], "ARRIVED_DESTINATION", arrive)
        back = arrive + timedelta(hours=hours + 2)
        if i in (7, 29):  # accidents: one report filed on time, one late
            acc = dep + timedelta(hours=hours * 0.4)
            filed = acc + timedelta(hours=10 if i == 7 else 30)
            ev(d["id"], "ACCIDENT", acc, location="Likasi road", details="minor collision, no injuries",
               filed=filed.strftime("%Y-%m-%d %H:%M:%S"))
            ev(d["id"], "ACCIDENT_REPORT_FILED", filed)
        ev(d["id"], "RETURNED_BASE", back)
        closed = d["id"] not in pending
        km = d["distance_km"] or 0
        if not db.one("SELECT 1 AS x FROM trip_sheets WHERE dispatch_id=?", (d["id"],)):  # completing makes one
            db.x("""INSERT INTO trip_sheets (dispatch_id, vehicle_id, driver_id, date, start_odometer, end_odometer,
                    fuel_litres, status) VALUES (?,?,?,?,?,?,?,'Closed')""",
                 (d["id"], d["vehicle_id"], d["driver_id"], d["date"], 0, km, round(km / 3.0, 1)))
        db.x("""UPDATE trip_sheets SET actual_departure_at=?, actual_arrival_destination_at=?, actual_return_to_base_at=?,
                total_checkpoint_delay_mins=?, total_loading_unloading_mins=?, actual_fuel_issued_l=fuel_litres,
                post_trip_refuel_l=0, actual_payload_t=?, waybill_number=?, delivery_note_signed=1,
                primary_driver_km=?, co_driver_km=?, primary_driver_hours=?, co_driver_hours=?, keys_returned=?,
                pouch_returned_to_safe=?, logbook_verified=?, closed_by=?, closed_at=? WHERE dispatch_id=?""",
             (dep.strftime("%Y-%m-%d %H:%M:%S"), arrive.strftime("%Y-%m-%d %H:%M:%S"), back.strftime("%Y-%m-%d %H:%M:%S"),
              delay, rnd.choice((60, 90, 120)), d["loaded_t"] if d["loaded_t"] is not None else d["tonnage"],
              f"WB-{50000 + d['id']}", km / 2 if d["co_driver_id"] else km, km / 2 if d["co_driver_id"] else 0,
              round(hours, 1), round(hours, 1) if d["co_driver_id"] else 0, int(closed), int(closed and bool(d["trailer_id"])),
              int(closed), "Ops desk" if closed else "", back.strftime("%Y-%m-%d %H:%M:%S") if closed else None, d["id"]))
        db.x("UPDATE dispatches SET trip_state=?, trip_state_at=? WHERE id=?",
             ("CLOSED_RECONCILED" if closed else "RETURNED_PENDING_TRIPSHEET", back.strftime("%Y-%m-%d %H:%M:%S"), d["id"]))
    # an accident on the road right now: the report clock is running
    on_road = [d for d in trips if d["status"] == "In transit"]
    if on_road:
        d = on_road[0]
        ev(d["id"], "ACCIDENT", now - timedelta(hours=17), location="Kolwezi road", details="side-swiped by a bus")
        db.x("UPDATE dispatches SET trip_state='ACCIDENT_ALERT', trip_state_at=? WHERE id=?",
             ((now - timedelta(hours=17)).strftime("%Y-%m-%d %H:%M:%S"), d["id"]))


def _receipt_pdf(f: dict) -> bytes:
    """Tiny one-page PDF receipt so demo fuel fills have a proof of payment to open."""
    nl = "\n"
    lines = ["FUEL RECEIPT", f"Station: {f['station']}", f"Date: {f['date']}", f"Vehicle: {f['reg']}",
             f"Litres: {f['litres']:.1f}", f"Amount: {f['cost']:.2f}"]
    text = "BT /F1 14 Tf 60 760 Td " + " 0 -22 Td ".join(f"({x}) Tj" for x in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 420 842] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>{nl}stream{nl}{text}{nl}endstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = "%PDF-1.4" + nl, []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj{nl}{o}{nl}endobj{nl}"
    xref = len(out)
    out += f"xref{nl}0 {len(objs) + 1}{nl}0000000000 65535 f {nl}" + "".join(f"{o:010d} 00000 n {nl}" for o in offsets)
    out += f"trailer{nl}<< /Size {len(objs) + 1} /Root 1 0 R >>{nl}startxref{nl}{xref}{nl}%%EOF{nl}"
    return out.encode("latin-1")


def _trip_history(db: Database, rnd: random.Random, dids: list[int]) -> None:
    """Completed demo trips get times, a released checklist, a GPS trace and (mostly) proof of delivery,
    so behaviour and analysis reports have something to show. Drivers have different habits on purpose."""
    from .ui.pre_dispatch import CHECKLISTS  # noqa: PLC0415
    items = [(cat, it) for cat, its in CHECKLISTS for it in its]
    habit = {dids[0]: 0.02, dids[1]: 0.25, dids[2]: 0.06, dids[3]: 0.12}  # share of readings above the limit
    sloppy = {dids[1]: 0.25, dids[3]: 0.1}  # share of trips released without a full checklist / countersign
    checks, hand, gps, times = [], [], [], []
    trips = db.q("""SELECT d.id, d.ref, d.date, d.vehicle_id, d.driver_id, d.distance_km, v.speed_limit_kmh, dr.name
                    FROM dispatches d JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id
                    WHERE d.status='Completed' ORDER BY d.id""")
    for d in trips:
        hours = max(d["distance_km"] / 62.0, 2.0)
        start = datetime.fromisoformat(d["date"]).replace(hour=6, minute=rnd.randint(0, 50))
        end = start + timedelta(hours=hours)
        times.append((start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"), d["id"]))
        skip = rnd.random() < sloppy.get(d["driver_id"], 0.0)
        stamp = (start - timedelta(minutes=40)).strftime("%Y-%m-%d %H:%M:%S")
        for n, (cat, it) in enumerate(items):
            if skip and n % 5 == 0:
                continue
            checks.append((d["id"], cat, it, "Pass", "Fleet controller", stamp))
        hand.append((d["id"], "Fleet controller", d["name"], "Fleet controller", 0 if skip else 1,
                     None if skip else stamp))
        limit = float(d["speed_limit_kmh"] or 80)
        lat, lon = -17.8 + rnd.uniform(-1, 1), 31.0 + rnd.uniform(-1, 1)
        for i in range(14):  # one reading every ~hours/14, a short burst over the limit now and then
            ts = start + timedelta(hours=hours * i / 13)
            fast = rnd.random() < habit.get(d["driver_id"], 0.05)
            speed = limit + rnd.uniform(8, 28) if fast else rnd.uniform(35, limit - 2)
            lat += rnd.uniform(-0.08, 0.08)
            lon += rnd.uniform(-0.08, 0.08)
            gps.append((d["vehicle_id"], ts.strftime("%Y-%m-%d %H:%M:%S"), lat, lon, round(speed, 1), "Demo history"))
    db.many("UPDATE dispatches SET started_at=?, completed_at=? WHERE id=?", times)
    db.many("INSERT INTO dispatch_checks (dispatch_id, category, item, status, checked_by, checked_at) "
            "VALUES (?,?,?,?,?,?)", checks)
    db.many("INSERT INTO dispatch_handover (dispatch_id, handed_over_by, taken_over_by, inspected_by, acknowledged, "
            "acknowledged_at) VALUES (?,?,?,?,?,?)", hand)
    db.many("INSERT INTO gps_points (vehicle_id, ts, lat, lon, speed, source) VALUES (?,?,?,?,?,?)", gps)
    for d in trips:
        if rnd.random() < 0.85:
            add_bytes(db, b"%PDF-1.4\n% demo signed delivery note\n", f"POD_{d['ref']}.pdf", "Delivery note / POD",
                      "dispatch", d["id"], title=f"Signed delivery note {d['ref']}", uploaded_by="Demo data")
