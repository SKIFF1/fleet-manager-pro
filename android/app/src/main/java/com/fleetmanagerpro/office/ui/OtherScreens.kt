package com.fleetmanagerpro.office.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fleetmanagerpro.office.data.DOC_TYPES
import com.fleetmanagerpro.office.data.today
import org.json.JSONObject

object FuelNav { var newFill by mutableStateOf(false) }
object DocNav { var upload by mutableStateOf(false) }

/** Cards in as many columns as the screen width allows (1 on phones, 2-3 on tablets). */
@Composable
private fun <T> CardGrid(rows: List<T>, key: (T) -> Any, bottomPad: Boolean = true, card: @Composable (T) -> Unit) =
    LazyVerticalGrid(
        columns = GridCells.Adaptive(minSize = 320.dp), modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp, 4.dp, 12.dp, if (bottomPad) 88.dp else 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) { items(rows, key = key) { card(it) } }

@Composable
private fun Card(onClick: (() -> Unit)? = null, content: @Composable () -> Unit) = Column(
    Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(Palette.surface)
        .border(1.dp, Palette.border, RoundedCornerShape(12.dp))
        .let { if (onClick != null) it.clickable(onClick = onClick) else it }.padding(12.dp),
    verticalArrangement = Arrangement.spacedBy(4.dp),
) { content() }

@Composable
fun FleetScreen(model: AppModel) {
    var showDrivers by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<Int?>(null) }  // record id being edited, -1 = new
    val vehicles = rememberLoad(model, "fleet-vehicles") { model.repo.vehicles() }
    val drivers = rememberLoad(model, "fleet-drivers") { model.repo.drivers() }
    Box(Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.padding(12.dp, 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(!showDrivers, { showDrivers = false }, label = { Text("Vehicles") })
            FilterChip(showDrivers, { showDrivers = true }, label = { Text("Drivers") })
        }
        ErrorText(vehicles.error ?: drivers.error)
        if (!showDrivers) {
            val rows = vehicles.data ?: run { if (vehicles.loading) Loading(); return@Column }
            CardGrid(rows, { it.id }) { v ->
                Card(onClick = { editing = v.id }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(v.unit, fontWeight = FontWeight.Bold, fontSize = 17.sp, modifier = Modifier.weight(1f))
                        StatusChip(v.status)
                    }
                    Text(if (v.isHorse) "${v.model} · horse · trailer " +
                        com.fleetmanagerpro.office.data.unitLabel(v.trailerCode, v.trailerPlate).ifBlank { "none" }
                        else "${v.model} · ${v.type} · ${fmt(v.capacity)} t", color = Palette.muted, fontSize = 13.sp)
                    Text("Odometer ${fmt(v.odometer, 0)} km" + if (v.depot.isNotBlank()) " · ${v.depot}" else "")
                    Text(if (v.lastFix.isBlank()) "No GPS fix yet" else "Last fix ${v.lastFix} · ${fmt(v.lastSpeed, 0)} km/h",
                        color = Palette.muted, fontSize = 12.sp)
                    val soon = today().let { t -> listOf("Licence" to v.licenceExpiry, "Insurance" to v.insuranceExpiry,
                        "COF" to v.cofExpiry).filter { it.second.isNotBlank() && it.second <= plusDays(t, 30) } }
                    if (soon.isNotEmpty()) Text(soon.joinToString(" · ") { "${it.first} ${it.second}" },
                        color = Palette.warn, fontSize = 12.sp)
                }
            }
        } else {
            val rows = drivers.data ?: run { if (drivers.loading) Loading(); return@Column }
            CardGrid(rows, { it.id }) { d ->
                Card(onClick = { editing = d.id }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(d.name, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                        StatusChip(d.status)
                    }
                    Text("Licence ${d.licenceNo.ifBlank { "-" }} · expires ${d.licenceExpiry.ifBlank { "-" }}",
                        color = Palette.muted, fontSize = 13.sp)
                    if (d.phone.isNotBlank()) Text(d.phone)
                }
            }
        }
    }
        ExtendedFloatingActionButton(onClick = { editing = -1 }, icon = { Icon(Icons.Filled.Add, null) },
            text = { Text(if (showDrivers) "Add driver" else "Add truck") },
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp))
    }
    editing?.let { id ->
        val close = { editing = null }
        if (showDrivers) DriverDialog(model, id.takeIf { it > 0 }, close)
        else VehicleDialog(model, id.takeIf { it > 0 }, close)
    }
}

private fun plusDays(day: String, n: Int): String =
    java.time.LocalDate.parse(day).plusDays(n.toLong()).toString()

@Composable
fun FuelScreen(model: AppModel) {
    var adding by remember { mutableStateOf(false) }
    LaunchedEffect(FuelNav.newFill) { if (FuelNav.newFill) { adding = true; FuelNav.newFill = false } }
    val state = rememberLoad(model, "fuel") { model.repo.fuel() }
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            ErrorText(state.error)
            val rows = state.data ?: run { if (state.loading) Loading(); return@Column }
            val missing = rows.count { !it.hasPop }
            if (missing > 0) Text("$missing fuel fill(s) without a receipt (POP)", color = Palette.bad,
                modifier = Modifier.padding(14.dp, 8.dp))
            CardGrid(rows, { it.id }) { f ->
                Card {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("${f.reg} · ${f.date}", fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                        StatusChip(if (f.hasPop) "Attached" else "Missing")
                    }
                    Text("${fmt(f.litres, 1)} L · ${fmt(f.cost, 2)} · odometer ${fmt(f.odometer, 0)} km")
                    Text("${f.station.ifBlank { "Unknown station" }} · ${f.driver.ifBlank { "no driver" }} · ${f.source}",
                        color = Palette.muted, fontSize = 12.sp)
                }
            }
        }
        ExtendedFloatingActionButton(onClick = { adding = true }, icon = { Icon(Icons.Filled.Add, null) },
            text = { Text("Fuel fill") }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp))
    }
    if (adding) FuelDialog(model) { adding = false }
}

@Composable
private fun FuelDialog(model: AppModel, onClose: () -> Unit) {
    val refs = rememberLoad(model, "fuel-refs") { model.repo.vehicles() to model.repo.drivers() }
    var vehicle by remember { mutableStateOf<com.fleetmanagerpro.office.data.Vehicle?>(null) }
    var driver by remember { mutableStateOf<com.fleetmanagerpro.office.data.Driver?>(null) }
    var date by remember { mutableStateOf(today()) }
    var litres by remember { mutableStateOf(0.0) }
    var cost by remember { mutableStateOf(0.0) }
    var odometer by remember { mutableStateOf(0.0) }
    var station by remember { mutableStateOf("") }
    var receipt by remember { mutableStateOf<PickedFile?>(null) }
    var busy by remember { mutableStateOf(false) }
    val picker = rememberFilePicker { receipt = it }
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text("Record fuel fill") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val (vehicles, drivers) = refs.data ?: run { ErrorText(refs.error); return@Column }
                Dropdown("Vehicle *", vehicles, vehicle, { it.unit }, { vehicle = it; if (odometer == 0.0) odometer = it.odometer },
                    Modifier.fillMaxWidth())
                Dropdown("Driver *", drivers.filter { it.status == "Active" }, driver, { it.name }, { driver = it },
                    Modifier.fillMaxWidth())
                OutlinedTextField(date, { date = it }, label = { Text("Date (YYYY-MM-DD)") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth())
                NumberField("Litres *", litres, { litres = it }, Modifier.fillMaxWidth(), "L")
                NumberField("Total cost", cost, { cost = it }, Modifier.fillMaxWidth())
                NumberField("Odometer", odometer, { odometer = it }, Modifier.fillMaxWidth(), "km")
                OutlinedTextField(station, { station = it }, label = { Text("Station") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth())
                Text(receipt?.let { "Receipt: ${it.filename}" } ?: "A receipt (POP) photo is required",
                    color = if (receipt == null) Palette.bad else Palette.ok, fontWeight = FontWeight.SemiBold)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = picker.takePhoto) { Text("Photo of receipt") }
                    TextButton(onClick = picker.pickFile) { Text("File") }
                }
            }
        },
        confirmButton = {
            Button(enabled = !busy && vehicle != null && driver != null && litres > 0 && receipt != null, onClick = {
                busy = true
                val r = receipt!!
                model.run({ model.message("Fuel fill saved with receipt"); model.changed(); onClose() }) {
                    try {
                        model.repo.addFuel(JSONObject().put("vehicle_id", vehicle!!.id).put("driver_id", driver!!.id)
                            .put("date", date).put("litres", litres).put("cost", cost).put("odometer", odometer)
                            .put("station", station), r.bytes, r.filename, r.mime)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(if (busy) "Uploading..." else "Save") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}

@Composable
fun DocumentsScreen(model: AppModel) {
    var vault by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.padding(12.dp, 8.dp, 12.dp, 0.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(!vault, { vault = false }, label = { Text("Files") })
            FilterChip(vault, { vault = true }, label = { Text("Compliance vault") })
        }
        if (vault) VaultScreen(model) else FilesScreen(model)
    }
}

@Composable
private fun FilesScreen(model: AppModel) {
    var uploading by remember { mutableStateOf(false) }
    var search by remember { mutableStateOf("") }
    var type by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(DocNav.upload) { if (DocNav.upload) { uploading = true; DocNav.upload = false } }
    val state = rememberLoad(model, "documents") { model.repo.documents() }
    val context = LocalContext.current
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            OutlinedTextField(search, { search = it }, placeholder = { Text("Search title, owner, file") }, singleLine = true,
                modifier = Modifier.fillMaxWidth().padding(12.dp, 8.dp, 12.dp, 0.dp))
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                (listOf<String?>(null) + listOf("Driver licence", "Vehicle licence", "Fuel receipt (POP)",
                    "Delivery note / POD", "Waybill / invoice", "Insurance")).forEach { t ->
                    FilterChip(type == t, { type = t }, label = { Text(t ?: "All") })
                }
            }
            ErrorText(state.error)
            val all = state.data ?: run { if (state.loading) Loading(); return@Column }
            val q = search.trim().lowercase()
            val rows = all.filter { d -> (type == null || d.type == type) &&
                (q.isEmpty() || listOf(d.title, d.owner, d.filename, d.type).any { it.lowercase().contains(q) }) }
            if (rows.isEmpty()) Empty("No documents")
            CardGrid(rows, { it.id }) { d ->
                Card(onClick = { model.run { openBytes(context, model.repo.documentBytes(d), d.filename, d.mime) } }) {
                    Text(d.title, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text("${d.type} · ${d.owner}", color = Palette.muted, fontSize = 13.sp, maxLines = 1,
                        overflow = TextOverflow.Ellipsis)
                    Row {
                        Text("${d.uploadedBy} · ${d.uploadedAt.take(10)}", color = Palette.muted, fontSize = 12.sp,
                            modifier = Modifier.weight(1f))
                        if (d.expiry.isNotBlank()) Text("Expires ${d.expiry}",
                            color = if (d.expiry <= plusDays(today(), 30)) Palette.warn else Palette.muted, fontSize = 12.sp)
                    }
                }
            }
        }
        ExtendedFloatingActionButton(onClick = { uploading = true }, icon = { Icon(Icons.Filled.Add, null) },
            text = { Text("Upload") }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp))
    }
    if (uploading) UploadDialog(model) { uploading = false }
}

@Composable
private fun UploadDialog(model: AppModel, onClose: () -> Unit) {
    val refs = rememberLoad(model, "doc-refs") { Triple(model.repo.drivers(), model.repo.vehicles(), model.repo.dispatches()) }
    var file by remember { mutableStateOf<PickedFile?>(null) }
    var title by remember { mutableStateOf("") }
    var docType by remember { mutableStateOf("Driver licence") }
    var ownerKind by remember { mutableStateOf("Driver") }
    var ownerId by remember { mutableStateOf<Int?>(null) }
    var expiry by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val picker = rememberFilePicker { file = it; if (title.isBlank()) title = it.filename.substringBeforeLast('.') }
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text("Upload document") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(file?.filename ?: "No file chosen", color = if (file == null) Palette.muted else Palette.ok)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = picker.takePhoto) { Text("Take photo") }
                    OutlinedButton(onClick = picker.pickFile) { Text("Choose file") }
                }
                OutlinedTextField(title, { title = it }, label = { Text("Title") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Dropdown("Document type", DOC_TYPES, docType, { it }, { docType = it }, Modifier.fillMaxWidth())
                Dropdown("Belongs to", listOf("Driver", "Vehicle", "Dispatch", "Company"), ownerKind, { it },
                    { ownerKind = it; ownerId = null }, Modifier.fillMaxWidth())
                refs.data?.let { (drivers, vehicles, dispatches) ->
                    when (ownerKind) {
                        "Driver" -> Dropdown("Driver", drivers, drivers.firstOrNull { it.id == ownerId }, { it.name },
                            { ownerId = it.id }, Modifier.fillMaxWidth())
                        "Vehicle" -> Dropdown("Vehicle", vehicles, vehicles.firstOrNull { it.id == ownerId }, { it.unit },
                            { ownerId = it.id }, Modifier.fillMaxWidth())
                        "Dispatch" -> Dropdown("Dispatch", dispatches, dispatches.firstOrNull { it.id == ownerId },
                            { "${it.ref} · ${it.date}" }, { ownerId = it.id }, Modifier.fillMaxWidth())
                    }
                }
                OutlinedTextField(expiry, { expiry = it }, label = { Text("Expiry date (optional, YYYY-MM-DD)") },
                    singleLine = true, modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            Button(enabled = !busy && file != null && (ownerKind == "Company" || ownerId != null), onClick = {
                busy = true
                val f = file!!
                val entity = mapOf("Driver" to "driver", "Vehicle" to "vehicle", "Dispatch" to "dispatch")[ownerKind] ?: "general"
                model.run({ model.message("Document uploaded"); model.changed(); onClose() }) {
                    try {
                        model.repo.addDocument(JSONObject().put("title", title).put("doc_type", docType)
                            .put("entity_type", entity).put("entity_id", if (entity == "general") JSONObject.NULL else ownerId)
                            .put("expiry_date", expiry.trim()), f.bytes, f.filename, f.mime)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(if (busy) "Uploading..." else "Upload") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}
