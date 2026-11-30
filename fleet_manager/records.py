from datetime import date, datetime, timedelta

from .config import CURRENCY, PRODUCT_LINES, TRAILER_STATUSES, TRAILER_TYPES, TRUCK_TYPES, VEHICLE_STATUSES, VEHICLE_TYPES
from .ui.common import Fld

def _exp(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _in_a_year() -> str:
    return _exp(365)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dispatch_ref() -> str:
    return f"DSP-{datetime.now():%y%m%d-%H%M}"


VEHICLE_FIELDS = [
    Fld("asset_code", "Asset code", required=True), Fld("reg", "Plate number", required=True),
    Fld("truck_type", "Truck type", "choice", TRUCK_TYPES, default="Tractor_Horse"),
    Fld("chassis_no", "Chassis / VIN"), Fld("model", "Make / model"),
    Fld("capacity_t", "Capacity (t)", "float", default=10),
    Fld("vehicle_type", "Vehicle type", "choice", VEHICLE_TYPES, default="Heavy duty"),
    Fld("engine_size_l", "Engine size (L)", "float", default=5.0),
    Fld("payload_kg", "Payload (kg)", "float", default=0),
    Fld("fuel_type", "Fuel", "choice", ("Diesel", "Petrol", "LPG", "Electric")),
    Fld("odometer", "Odometer (km)", "float"), Fld("service_interval_km", "Service every (km)", "float", default=10000),
    Fld("service_interval_days", "Service every (days)", "int", default=180),
    Fld("last_service_km", "Last service at (km)", "float"), Fld("last_service_date", "Last service date", "date"),
    Fld("licence_expiry", "Vehicle licence expiry", "date", default=_in_a_year),
    Fld("insurance_expiry", "Insurance expiry", "date", default=_in_a_year),
    Fld("cof_expiry", "Certificate of fitness expiry", "date", default=_in_a_year),
    Fld("home_depot", "Home depot"), Fld("tracker_id", "GPS tracker / device ID"),
    Fld("status", "Status", "choice", VEHICLE_STATUSES),
    Fld("assigned_driver_id", "Regular driver", "fk", blank="No regular driver",
        fk="SELECT id, name || CASE WHEN status <> 'Active' THEN ' (' || status || ')' ELSE '' END AS label "
           "FROM drivers ORDER BY name"),
]
DRIVER_FIELDS = [
    Fld("name", "Full name", required=True), Fld("licence_no", "Licence no."),
    Fld("licence_class", "Licence class", "choice", ("Class 1", "Class 2", "Class 3", "Class 4"), editable=True),
    Fld("licence_expiry", "Licence expiry", "date", default=_in_a_year),
    Fld("medical_expiry", "Medical / defensive driving expiry", "date", default=_in_a_year),
    Fld("phone", "Phone"), Fld("email", "Email (driver app sign-in)"),
    Fld("status", "Status", "choice", ("Active", "Suspended", "Left")),
]
CUSTOMER_FIELDS = [
    Fld("name", "Customer name", required=True), Fld("contact", "Contact person"), Fld("phone", "Phone"),
    Fld("email", "Email"), Fld("address", "Delivery address / location"), Fld("notes", "Notes"),
    Fld("status", "Status", "choice", ("Active", "Inactive")),
]
VEH_FK = ("SELECT id, CASE WHEN COALESCE(asset_code, '') = '' THEN reg ELSE asset_code || ' · ' || reg END AS label "
          "FROM vehicles ORDER BY asset_code, reg")
DRV_FK = "SELECT id, name AS label FROM drivers ORDER BY name"
FUEL_FIELDS = [Fld("vehicle_id", "Vehicle", "fk", fk=VEH_FK), Fld("driver_id", "Driver", "fk", fk=DRV_FK),
               Fld("date", "Date", "date"),
               Fld("litres", "Litres", "float"), Fld("cost", f"Total cost ({CURRENCY})", "float"),
               Fld("odometer", "Odometer (km)", "float"), Fld("station", "Station")]
SERVICE_FIELDS = [Fld("vehicle_id", "Vehicle", "fk", fk=VEH_FK), Fld("date", "Date", "date"),
                  Fld("odometer", "Odometer (km)", "float"), Fld("description", "Work done", required=True),
                  Fld("cost", f"Cost ({CURRENCY})", "float")]
DISPATCH_FIELDS = [
    Fld("ref", "Dispatch ref", required=True, default=_dispatch_ref), Fld("date", "Date", "date"),
    Fld("vehicle_id", "Vehicle", "fk", fk=VEH_FK), Fld("driver_id", "Driver", "fk", fk=DRV_FK),
    Fld("origin", "Origin"), Fld("destination", "Destination"),
    Fld("product_line", "Product line", "choice", PRODUCT_LINES, editable=True),
    Fld("tonnage", "Tonnage (t)", "float"), Fld("distance_km", "Distance (km)", "float"),
    Fld("revenue", f"Revenue ({CURRENCY})", "float"), Fld("driver_cost", "Driver cost / allowance", "float"),
    Fld("toll_cost", "Tolls & border fees", "float"), Fld("other_cost", "Other costs", "float"),
    Fld("status", "Status", "choice", ("Planned", "In transit", "Completed", "Cancelled")),
]
TRIP_SHEET_FIELDS = [
    Fld("dispatch_id", "Dispatch ref", "fk", fk="SELECT id, ref AS label FROM dispatches ORDER BY date DESC, id DESC"),
    Fld("vehicle_id", "Vehicle", "fk", fk=VEH_FK), Fld("driver_id", "Driver", "fk", fk=DRV_FK),
    Fld("date", "Date", "date"), Fld("start_odometer", "Start odometer (km)", "float"),
    Fld("end_odometer", "End odometer (km)", "float"), Fld("fuel_litres", "Fuel used (L)", "float"),
    Fld("fuel_cost", f"Fuel cost ({CURRENCY})", "float"), Fld("stop_count", "Stops", "int", default=0),
    Fld("notes", "Trip notes"), Fld("status", "Status", "choice", ("Open", "Closed", "Verified"), default="Open"),
]
TRIP_ACTIVITY_FIELDS = [
    Fld("trip_sheet_id", "Trip sheet", "fk", fk="SELECT id, date || ' / ' || id AS label FROM trip_sheets ORDER BY date DESC, id DESC"),
    Fld("ts", "Timestamp", default=_now),
    Fld("kind", "Type", "choice", ("Fuel", "Stop", "Delivery", "Inspection", "Other"), default="Stop"),
    Fld("odometer", "Odometer (km)", "float"), Fld("location", "Location"),
    Fld("notes", "Notes"), Fld("fuel_litres", "Fuel (L)", "float"), Fld("fuel_cost", f"Fuel cost ({CURRENCY})", "float"),
]
TRAINING_FIELDS = [
    Fld("driver_id", "Driver", "fk", fk=DRV_FK), Fld("title", "Training / assessment", required=True),
    Fld("interval_days", "Interval (days)", "int", default=180), Fld("last_date", "Last training date", "date"),
    Fld("next_due_date", "Next due date", "date"), Fld("trained_by", "Trainer / provider"),
    Fld("status", "Status", "choice", ("Current", "Due soon", "Expired"), default="Current"),
    Fld("notes", "Notes"),
]



TRAILER_FIELDS = [
    Fld("asset_code", "Asset code", required=True), Fld("plate", "Plate number", required=True),
    Fld("trailer_type", "Trailer type", "choice", TRAILER_TYPES), Fld("chassis_no", "Chassis / VIN"),
    Fld("capacity_t", "Payload capacity (t)", "float", default=30), Fld("axles", "Axles", "int", default=3),
    Fld("home_depot", "Home depot"), Fld("status", "Status", "choice", TRAILER_STATUSES), Fld("notes", "Notes"),
]
