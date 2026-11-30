package com.fleetmanagerpro.office.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.json.JSONObject

private val VEHICLE_TYPES = listOf("Heavy duty", "Light duty", "Trailer", "Tanker", "Pickup / LDV", "Other")
private val VEHICLE_STATUSES = listOf("Active", "In workshop", "Retired")
private val DRIVER_STATUSES = listOf("Active", "Suspended", "Left")
private val LICENCE_CLASSES = listOf("Class 1", "Class 2", "Class 3", "Class 4", "C", "CE", "D")
private val DATE = Regex("""^\d{4}-\d{2}-\d{2}$""")

private fun JSONObject.text(k: String) = if (isNull(k)) "" else optString(k)
private fun JSONObject.number(k: String) = if (isNull(k)) 0.0 else optDouble(k, 0.0)

@Composable
private fun TextInput(label: String, value: String, onChange: (String) -> Unit, hint: String = "") =
    OutlinedTextField(value, onChange, label = { Text(label) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
        placeholder = if (hint.isNotEmpty()) ({ Text(hint) }) else null,
        isError = hint == "YYYY-MM-DD" && value.isNotBlank() && !DATE.matches(value))

/** Add a truck on the spot, or edit one (id != null). Saves through the server's save_vehicle function. */
@Composable
fun VehicleDialog(model: AppModel, id: Int?, onClose: () -> Unit) {
    var reg by remember { mutableStateOf("") }
    var assetCode by remember { mutableStateOf("") }
    var truckType by remember { mutableStateOf("Tractor_Horse") }
    var vModel by remember { mutableStateOf("") }
    var type by remember { mutableStateOf(VEHICLE_TYPES[0]) }
    var capacity by remember { mutableStateOf(0.0) }
    var odometer by remember { mutableStateOf(0.0) }
    var depot by remember { mutableStateOf("") }
    var tracker by remember { mutableStateOf("") }
    var limit by remember { mutableStateOf(80.0) }
    var licence by remember { mutableStateOf("") }
    var insurance by remember { mutableStateOf("") }
    var cof by remember { mutableStateOf("") }
    var status by remember { mutableStateOf(VEHICLE_STATUSES[0]) }
    var drivers by remember { mutableStateOf<List<com.fleetmanagerpro.office.data.Driver>>(emptyList()) }
    var regularId by remember { mutableStateOf<Int?>(null) }
    var savedRegularId by remember { mutableStateOf<Int?>(null) }
    var loaded by remember { mutableStateOf(id == null) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { model.run { drivers = model.repo.drivers().filter { it.status == "Active" } } }
    LaunchedEffect(id) {
        if (id != null) model.run({ loaded = true }) {
            val v = model.repo.record("vehicles", id)
            regularId = if (v.isNull("assigned_driver_id")) null else v.optInt("assigned_driver_id")
            savedRegularId = regularId
            reg = v.text("reg"); assetCode = v.text("asset_code")
            truckType = v.text("truck_type").ifBlank { "Rigid_Truck" }; vModel = v.text("model"); type = v.text("vehicle_type").ifBlank { type }
            capacity = v.number("capacity_t"); odometer = v.number("odometer"); depot = v.text("home_depot")
            tracker = v.text("tracker_id"); limit = v.number("speed_limit_kmh").takeIf { it > 0 } ?: 80.0
            licence = v.text("licence_expiry"); insurance = v.text("insurance_expiry"); cof = v.text("cof_expiry")
            status = v.text("status").ifBlank { status }
        }
    }
    val datesOk = listOf(licence, insurance, cof).all { it.isBlank() || DATE.matches(it) }
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text(if (id == null) "Add a truck" else "Edit $reg") },
        text = {
            if (!loaded) { Loading(); return@AlertDialog }
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                TextInput("Plate number *", reg, { reg = it.uppercase() })
                TextInput("Asset code", assetCode, { assetCode = it.uppercase() },
                    if (id == null) "Empty: next free code (HRS-... / RGD-...)" else "")
                Dropdown("Truck type", com.fleetmanagerpro.office.data.TRUCK_TYPES, truckType,
                    { if (it == "Tractor_Horse") "Horse (tractor unit)" else "Rigid truck" }, { truckType = it },
                    Modifier.fillMaxWidth())
                TextInput("Make / model", vModel, { vModel = it })
                Dropdown("Type", VEHICLE_TYPES, type, { it }, { type = it }, Modifier.fillMaxWidth())
                NumberField("Capacity", capacity, { capacity = it }, Modifier.fillMaxWidth(), "t")
                NumberField("Odometer", odometer, { odometer = it }, Modifier.fillMaxWidth(), "km")
                TextInput("Home depot", depot, { depot = it })
                TextInput("GPS tracker / device ID", tracker, { tracker = it })
                NumberField("Speed limit", limit, { limit = it }, Modifier.fillMaxWidth(), "km/h")
                TextInput("Vehicle licence expiry", licence, { licence = it }, "YYYY-MM-DD")
                TextInput("Insurance expiry", insurance, { insurance = it }, "YYYY-MM-DD")
                TextInput("Certificate of fitness expiry", cof, { cof = it }, "YYYY-MM-DD")
                Dropdown("Status", VEHICLE_STATUSES, status, { it }, { status = it }, Modifier.fillMaxWidth())
                // null entry = no regular driver
                Dropdown("Regular driver", listOf<com.fleetmanagerpro.office.data.Driver?>(null) + drivers,
                    drivers.firstOrNull { it.id == regularId }, { it?.name ?: "No regular driver" },
                    { regularId = it?.id }, Modifier.fillMaxWidth())
                if (id != null) Text("The odometer can only go up.", color = Palette.muted)
            }
        },
        confirmButton = {
            Button(enabled = loaded && !busy && reg.isNotBlank() && datesOk, onClick = {
                busy = true
                val p = JSONObject().put("reg", reg.trim()).put("asset_code", assetCode.trim()).put("truck_type", truckType).put("model", vModel.trim()).put("vehicle_type", type)
                    .put("capacity_t", capacity).put("odometer", odometer).put("home_depot", depot.trim())
                    .put("tracker_id", tracker.trim()).put("speed_limit_kmh", limit).put("licence_expiry", licence)
                    .put("insurance_expiry", insurance).put("cof_expiry", cof).put("status", status)
                if (id != null) p.put("id", id)
                model.run({ model.message(if (id == null) "Truck ${reg.trim()} added" else "Truck saved"); model.changed(); onClose() }) {
                    try {
                        val vid = model.repo.saveVehicle(p)
                        if (regularId != savedRegularId) model.repo.setRegularDriver(vid, regularId)
                    } finally { busy = false }
                }
            }) { Text(if (busy) "Saving..." else "Save") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}

/** Add a driver on the spot, or edit one (id != null). Saves through the server's save_driver function. */
@Composable
fun DriverDialog(model: AppModel, id: Int?, onClose: () -> Unit) {
    var name by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var licenceNo by remember { mutableStateOf("") }
    var licenceClass by remember { mutableStateOf(LICENCE_CLASSES[1]) }
    var licenceExpiry by remember { mutableStateOf("") }
    var medical by remember { mutableStateOf("") }
    var status by remember { mutableStateOf(DRIVER_STATUSES[0]) }
    var loaded by remember { mutableStateOf(id == null) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(id) {
        if (id != null) model.run({ loaded = true }) {
            val d = model.repo.record("drivers", id)
            name = d.text("name"); phone = d.text("phone"); email = d.text("email"); licenceNo = d.text("licence_no")
            licenceClass = d.text("licence_class").ifBlank { licenceClass }; licenceExpiry = d.text("licence_expiry")
            medical = d.text("medical_expiry"); status = d.text("status").ifBlank { status }
        }
    }
    val datesOk = listOf(licenceExpiry, medical).all { it.isBlank() || DATE.matches(it) }
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text(if (id == null) "Add a driver" else "Edit $name") },
        text = {
            if (!loaded) { Loading(); return@AlertDialog }
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                TextInput("Full name *", name, { name = it })
                TextInput("Phone", phone, { phone = it })
                TextInput("Email (driver app sign-in)", email, { email = it })
                TextInput("Licence number", licenceNo, { licenceNo = it })
                Dropdown("Licence class", LICENCE_CLASSES, licenceClass, { it }, { licenceClass = it }, Modifier.fillMaxWidth())
                TextInput("Licence expiry", licenceExpiry, { licenceExpiry = it }, "YYYY-MM-DD")
                TextInput("Medical / defensive driving expiry", medical, { medical = it }, "YYYY-MM-DD")
                Dropdown("Status", DRIVER_STATUSES, status, { it }, { status = it }, Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            Button(enabled = loaded && !busy && name.isNotBlank() && datesOk, onClick = {
                busy = true
                val p = JSONObject().put("name", name.trim()).put("phone", phone.trim()).put("email", email.trim())
                    .put("licence_no", licenceNo.trim()).put("licence_class", licenceClass)
                    .put("licence_expiry", licenceExpiry).put("medical_expiry", medical).put("status", status)
                if (id != null) p.put("id", id)
                model.run({ model.message(if (id == null) "Driver ${name.trim()} added" else "Driver saved"); model.changed(); onClose() }) {
                    try { model.repo.saveDriver(p) } finally { busy = false }
                }
            }) { Text(if (busy) "Saving..." else "Save") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}
