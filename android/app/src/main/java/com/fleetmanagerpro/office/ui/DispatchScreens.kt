package com.fleetmanagerpro.office.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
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
import com.fleetmanagerpro.office.data.Check
import com.fleetmanagerpro.office.data.DEMAND_TYPES
import com.fleetmanagerpro.office.data.Dispatch
import com.fleetmanagerpro.office.data.Line
import com.fleetmanagerpro.office.data.PRODUCTS
import com.fleetmanagerpro.office.data.UNITS
import com.fleetmanagerpro.office.data.today
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Cross-screen request, e.g. Home's "New dispatch" button. */
object DispatchNav {
    var newDispatch by mutableStateOf(false)
}

private const val NEW = -1

@Composable
fun DispatchesScreen(model: AppModel) {
    var selected by remember { mutableStateOf<Int?>(null) }
    var editing by remember { mutableStateOf<Int?>(null) }        // NEW or a dispatch id
    var checklistFor by remember { mutableStateOf<Int?>(null) }
    var releasing by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(DispatchNav.newDispatch) {
        if (DispatchNav.newDispatch) {
            editing = NEW
            DispatchNav.newDispatch = false
        }
    }
    editing?.let { id ->
        DispatchForm(model, if (id == NEW) null else id, onClose = { saved ->
            editing = null
            if (saved != null) selected = saved
        })
        return
    }
    checklistFor?.let { id ->
        ChecklistScreen(model, id) { checklistFor = null }
        return
    }
    releasing?.let { id ->
        val st = rememberLoad(model, "release-${id}") { model.repo.dispatch(id) to model.repo.lines(id) }
        val (d, lines) = st.data ?: run {
            Column(Modifier.padding(14.dp)) { ErrorText(st.error); if (st.loading) Loading() }
            return
        }
        ReleaseScreen(model, d, lines) { releasing = null }
        return
    }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val twoPane = maxWidth >= 840.dp
        if (twoPane) {
            Row(Modifier.fillMaxSize()) {
                Box(Modifier.weight(0.42f).fillMaxHeight()) {
                    DispatchList(model, selected, onOpen = { selected = it }, onNew = { editing = NEW })
                }
                Box(Modifier.width(1.dp).fillMaxHeight().background(Palette.border))
                Box(Modifier.weight(0.58f).fillMaxHeight()) {
                    val id = selected
                    if (id == null) Empty("Select a dispatch")
                    else DispatchDetail(model, id, null, { editing = id }, { checklistFor = id }, { releasing = id })
                }
            }
        } else {
            val id = selected
            if (id == null) DispatchList(model, null, onOpen = { selected = it }, onNew = { editing = NEW })
            else {
                BackHandler { selected = null }
                DispatchDetail(model, id, onBack = { selected = null }, { editing = id }, { checklistFor = id },
                    { releasing = id })
            }
        }
    }
}

@Composable
private fun DispatchList(model: AppModel, selected: Int?, onOpen: (Int) -> Unit, onNew: () -> Unit) {
    var filter by remember { mutableStateOf<String?>("Open") }
    var search by remember { mutableStateOf("") }
    val state = rememberLoad(model, "dispatches") { model.repo.dispatches() }
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            OutlinedTextField(search, { search = it }, placeholder = { Text("Search ref, requester, truck, driver, route") },
                singleLine = true, modifier = Modifier.fillMaxWidth().padding(12.dp, 8.dp, 12.dp, 0.dp))
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("Open", "Planned", "In transit", "Completed", null).forEach { f ->
                    FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(f ?: "All") })
                }
            }
            ErrorText(state.error)
            val all = state.data
            if (all == null) {
                if (state.loading) Loading()
                return@Column
            }
            val q = search.trim().lowercase()
            val rows = all.filter { d ->
                (filter == null || d.status == filter || (filter == "Open" && d.status in listOf("Planned", "In transit"))) &&
                    (q.isEmpty() || listOf(d.ref, d.reg, d.driver, d.origin, d.destination, d.product, d.customer,
                        d.requestedBy, d.orderRef)
                        .any { it.lowercase().contains(q) })
            }
            if (rows.isEmpty()) Empty("No dispatches")
            LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(12.dp, 4.dp, 12.dp, 88.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                items(rows, key = { it.id }) { d -> DispatchCard(d, d.id == selected) { onOpen(d.id) } }
            }
        }
        ExtendedFloatingActionButton(onClick = onNew, icon = { Icon(Icons.Filled.Add, null) },
            text = { Text("New dispatch") }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp))
    }
}

@Composable
private fun DispatchCard(d: Dispatch, selected: Boolean, onClick: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp))
            .background(if (selected) Palette.raised else Palette.surface)
            .border(1.dp, if (selected) Palette.accent else Palette.border, RoundedCornerShape(12.dp))
            .clickable(onClick = onClick).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(d.ref, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f), maxLines = 1,
                overflow = TextOverflow.Ellipsis)
            StatusChip(d.status)
        }
        Text(listOf(d.unit, d.trailer, d.driver, d.coDriver, d.date).filter { it.isNotBlank() }.joinToString(" · "), color = Palette.muted, fontSize = 13.sp, maxLines = 1,
            overflow = TextOverflow.Ellipsis)
        Text("${d.origin} → ${d.destination}", maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (d.requestedBy.isNotBlank()) Text("For ${d.requestedBy}" + if (d.orderRef.isNotBlank()) " · ${d.orderRef}" else "",
            color = Palette.muted, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text("${fmt(d.tonnage, 2)} t" + (d.loadedT?.let { " (loaded ${fmt(it, 2)} t)" } ?: "") + " · ${d.product} · ${d.lineCount} line(s) · checks ${d.checksDone}/21" +
            if (d.checkFails > 0) " · ${d.checkFails} defect(s)" else "",
            color = if (d.checkFails > 0) Palette.bad else Palette.muted, fontSize = 12.sp)
    }
}

@Composable
private fun DispatchDetail(model: AppModel, id: Int, onBack: (() -> Unit)?, onEdit: () -> Unit, onChecklist: () -> Unit,
                           onRelease: () -> Unit) {
    val state = rememberLoad(model, "dispatch-$id") { model.repo.dispatch(id) to model.repo.lines(id) }
    val docs = rememberLoad(model, "dispatch-docs-$id") { model.repo.documents("dispatch", id) }
    var completing by remember { mutableStateOf(false) }
    var confirmStart by remember { mutableStateOf(false) }
    var logging by remember { mutableStateOf(false) }
    val context = LocalContext.current
    val picker = rememberFilePicker { f ->
        model.run({ model.message("Document attached"); model.changed() }) {
            model.repo.addDocument(JSONObject().put("doc_type", "Waybill / invoice").put("entity_type", "dispatch")
                .put("entity_id", id).put("title", f.filename), f.bytes, f.filename, f.mime)
        }
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        ErrorText(state.error)
        val (d, lines) = state.data ?: run { if (state.loading) Loading(); return@Column }
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (onBack != null) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Column(Modifier.weight(1f)) {
                Text(d.ref, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                Text("${d.origin} → ${d.destination}", color = Palette.muted)
            }
            StatusChip(d.status)
        }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (d.status == "Planned") OutlinedButton(onClick = onRelease) { Text("▶ Release (gate)") }
            if (d.status == "In transit") Button(onClick = { completing = true }) { Text("✓ Complete trip") }
            if (d.status == "In transit") OutlinedButton(onClick = { logging = true }) { Text("Log event") }
            OutlinedButton(onClick = onChecklist) { Text("Checklist ${d.checksDone}/21") }
            if (d.status != "Completed") OutlinedButton(onClick = onEdit) { Text("Edit") }
        }
        Panel(title = "Trip") {
            AdaptiveGrid(listOf(
                { m -> KeyValue("Date", d.date, m) }, { m -> KeyValue("Truck / horse", d.unit, m) },
                { m -> KeyValue("Trailer", d.trailer, m) }, { m -> KeyValue("Driver", d.driver, m) },
                { m -> KeyValue("Co-driver", d.coDriver, m) }, { m -> KeyValue("Customer", d.customer, m) },
                { m -> KeyValue("Load", "${fmt(d.tonnage, 3)} t of ${fmt(d.capacity)} t", m) },
                { m -> KeyValue("Distance", "${fmt(d.distanceKm)} km", m) },
            ), minItemWidth = 140.dp)
            if (d.tripState.isNotBlank()) Text("Live: " + d.tripState.replace('_', ' ').lowercase()
                .replaceFirstChar { it.uppercase() } + if (d.gatePass.isNotBlank()) " · gate pass ${d.gatePass}" else "",
                color = if (d.tripState in listOf("BREAKDOWN_HOLD", "ACCIDENT_ALERT")) Palette.bad else Palette.accent,
                fontWeight = FontWeight.SemiBold)
            if (d.completedBy.isNotBlank()) Text("Completed by ${d.completedBy} at ${d.completedAt}", color = Palette.ok)
            if (d.notes.isNotBlank()) Text(d.notes, color = Palette.muted)
        }
        if (d.requestedBy.isNotBlank() || d.orderRef.isNotBlank()) Panel(title = "Demand") {
            AdaptiveGrid(listOf(
                { m -> KeyValue("Requested by", d.requestedBy, m) }, { m -> KeyValue("Type", d.demandType, m) },
                { m -> KeyValue("Contact", d.requesterContact, m) }, { m -> KeyValue("Order / PO", d.orderRef, m) },
                { m -> KeyValue("Required by", d.requiredDate, m) },
            ), minItemWidth = 140.dp)
        }
        Panel(title = "Load lines (${lines.size})" + (d.loadedT?.let { " · loaded ${fmt(it, 3)} of ${fmt(d.tonnage, 3)} t" } ?: "")) {
            lines.forEachIndexed { i, l ->
                Row {
                    Text("${i + 1}. ${l.product}", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                    Text("${fmt(l.quantity)} ${l.unit} · ${fmt(l.weightT, 3)} t")
                }
                l.loadedQty?.let { q ->
                    val diff = q - l.quantity
                    Text("Loaded ${fmt(q)} ${l.unit}" + if (diff != 0.0) " (${if (diff > 0) "+" else ""}${fmt(diff)})" else " (as planned)",
                        color = if (diff < 0) Palette.warn else Palette.muted, fontSize = 13.sp)
                }
                if (l.description.isNotBlank()) Text(l.description, color = Palette.muted, fontSize = 13.sp)
            }
        }
        Panel(title = "Documents") {
            val list = docs.data.orEmpty()
            if (list.isEmpty()) Text("No documents yet", color = Palette.muted)
            list.forEach { doc ->
                Row(Modifier.fillMaxWidth().clickable {
                    model.run { openBytes(context, model.repo.documentBytes(doc), doc.filename, doc.mime) }
                }.padding(vertical = 6.dp)) {
                    Text(doc.type, color = Palette.muted, fontSize = 13.sp, modifier = Modifier.width(130.dp))
                    Text(doc.title, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = picker.takePhoto) { Text("Photo") }
                OutlinedButton(onClick = picker.pickFile) { Text("Attach file") }
            }
        }
    }
    if (confirmStart) state.data?.let { (d, lines) ->
        LoadedDialog(model, d, lines) { confirmStart = false }
    }
    if (completing) state.data?.first?.let { d -> CompleteTripDialog(model, d) { completing = false } }
    if (logging) state.data?.first?.let { d -> TripEventDialog(model, d) { logging = false } }
}

@Composable
private fun CompleteTripDialog(model: AppModel, d: Dispatch, onClose: () -> Unit) {
    val vehicles = rememberLoad(model, "vehicles-for-complete") { model.repo.vehicles() }
    val odo = vehicles.data?.firstOrNull { it.id == d.vehicleId }?.odometer ?: 0.0
    var start by remember(odo) { mutableStateOf(odo) }
    var end by remember(odo) { mutableStateOf(odo + d.distanceKm) }
    var fuelL by remember { mutableStateOf(0.0) }
    var fuelCost by remember { mutableStateOf(0.0) }
    var delivered by remember { mutableStateOf(true) }
    var notes by remember { mutableStateOf("") }
    var pod by remember { mutableStateOf<PickedFile?>(null) }
    var busy by remember { mutableStateOf(false) }
    val picker = rememberFilePicker { pod = it }
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text("Complete trip ${d.ref}") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                NumberField("Start odometer", start, { start = it }, Modifier.fillMaxWidth(), "km")
                NumberField("End odometer", end, { end = it }, Modifier.fillMaxWidth(), "km")
                Text(if (end >= start) "Trip distance ${fmt(end - start, 0)} km (planned ${fmt(d.distanceKm, 0)} km)"
                     else "End odometer is lower than start", color = if (end >= start) Palette.muted else Palette.bad,
                    fontSize = 13.sp)
                NumberField("Fuel used", fuelL, { fuelL = it }, Modifier.fillMaxWidth(), "L")
                NumberField("Fuel cost", fuelCost, { fuelCost = it }, Modifier.fillMaxWidth())
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(delivered, { delivered = it })
                    Text("Delivered in full and in good condition")
                }
                OutlinedTextField(notes, { notes = it }, label = { Text("Delivery notes") }, modifier = Modifier.fillMaxWidth())
                Text(pod?.let { "Proof of delivery: ${it.filename}" } ?: "No proof of delivery attached yet",
                    color = if (pod == null) Palette.warn else Palette.ok, fontSize = 13.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = picker.takePhoto) { Text("Photo of POD") }
                    TextButton(onClick = picker.pickFile) { Text("File") }
                }
            }
        },
        confirmButton = {
            Button(enabled = !busy && end >= start, onClick = {
                busy = true
                model.run({ model.message("Trip ${d.ref} completed"); model.changed(); onClose() }) {
                    try {
                        pod?.let { f ->
                            model.repo.addDocument(JSONObject().put("doc_type", "Delivery note / POD")
                                .put("entity_type", "dispatch").put("entity_id", d.id).put("title", "POD ${d.ref}"),
                                f.bytes, f.filename, f.mime)
                        }
                        model.repo.completeTrip(d.id, start, end, fuelL, fuelCost, delivered, notes)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(if (busy) "Saving..." else "Complete trip") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}

private val TRIP_EVENTS = listOf(
    "CHECKPOINT" to "Checkpoint / border", "DELAY" to "Delay on the road", "RESUMED" to "Moving again",
    "BREAKDOWN" to "Breakdown", "BREAKDOWN_CLEARED" to "Breakdown fixed", "ACCIDENT" to "Accident (24 h report clock)",
    "ARRIVED_DESTINATION" to "Arrived at destination", "RETURNED_BASE" to "Back at base", "NOTE" to "Note",
)

/** Log a live trip event from the phone: same states and accident clock as the Windows Live trips board. */
@Composable
private fun TripEventDialog(model: AppModel, d: Dispatch, onClose: () -> Unit) {
    var type by remember { mutableStateOf(TRIP_EVENTS.first()) }
    var location by remember { mutableStateOf("") }
    var details by remember { mutableStateOf("") }
    var delay by remember { mutableStateOf(0.0) }
    var busy by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text("Trip event · ${d.ref}") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Dropdown("Event", TRIP_EVENTS, type, { it.second }, { type = it }, Modifier.fillMaxWidth())
                OutlinedTextField(location, { location = it }, label = { Text("Where") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth())
                if (type.first in listOf("CHECKPOINT", "DELAY", "BREAKDOWN"))
                    NumberField("Delay", delay, { delay = it }, Modifier.fillMaxWidth(), "min")
                OutlinedTextField(details, { details = it }, label = { Text(if (type.first == "ACCIDENT")
                    "What happened (required)" else "Details") }, modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            Button(enabled = !busy && (type.first != "ACCIDENT" || details.isNotBlank()), onClick = {
                busy = true
                model.run({ model.message("${type.second} logged"); model.changed(); onClose() }) {
                    try { model.repo.logTripEvent(d.id, type.first, location.trim(), details.trim(), delay) }
                    finally { busy = false }
                }
            }) { Text(if (busy) "Saving..." else "Save") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}

/**
 * Start trip: what really went on the truck, per load line, against the plan. Saved first, then the trip starts
 * (the server refuses the start while the checklist or the driver's countersign is missing).
 */
@Composable
private fun LoadedDialog(model: AppModel, d: Dispatch, lines: List<Line>, onClose: () -> Unit) {
    val qty = remember { mutableStateListOf<Double>().apply { addAll(lines.map { it.loadedQty ?: it.quantity }) } }
    val weight = remember { mutableStateListOf<Double>().apply { addAll(lines.map { it.loadedWeightT ?: it.weightT }) } }
    var busy by remember { mutableStateOf(false) }
    val planned = lines.sumOf { it.weightT }
    val loaded = weight.sum()
    val over = d.capacity > 0 && loaded > d.capacity
    AlertDialog(
        onDismissRequest = { if (!busy) onClose() }, containerColor = Palette.panel,
        title = { Text("Start trip ${d.ref}") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("No load goes out before the checklist: every item OK, no open defect and the driver's " +
                    "countersign. Enter what really went on the truck.", color = Palette.muted, fontSize = 13.sp)
                lines.forEachIndexed { i, l ->
                    Text("${i + 1}. ${l.product} · planned ${fmt(l.quantity)} ${l.unit}", fontWeight = FontWeight.SemiBold)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        NumberField("Loaded", qty[i], { v ->
                            qty[i] = v
                            weight[i] = l.loadedWeightFor(v, weight[i])
                        }, Modifier.weight(1f), l.unit)
                        if (l.unit != "t" && l.unit != "kg")
                            NumberField("Weight", weight[i], { weight[i] = it }, Modifier.weight(1f), "t")
                    }
                    val diff = qty[i] - l.quantity
                    if (diff != 0.0) Text("${if (diff > 0) "Over" else "Short"} by ${fmt(kotlin.math.abs(diff))} ${l.unit}",
                        color = Palette.warn, fontSize = 12.sp)
                }
                TextButton(onClick = {
                    lines.forEachIndexed { i, l -> qty[i] = l.quantity; weight[i] = l.weightT }
                }) { Text("Same as plan") }
                Text("Planned ${fmt(planned, 3)} t · loaded ${fmt(loaded, 3)} t" +
                    if (over) " · over the ${fmt(d.capacity)} t capacity" else "",
                    color = if (over || loaded < planned) Palette.warn else Palette.ok, fontWeight = FontWeight.SemiBold)
            }
        },
        confirmButton = {
            Button(enabled = !busy, onClick = {
                busy = true
                model.run({ model.message("Trip ${d.ref} started"); model.changed(); onClose() }) {
                    try {
                        if (lines.isNotEmpty()) model.repo.recordLoaded(d.id, lines.mapIndexed { i, l ->
                            Triple(if (l.lineNo > 0) l.lineNo else i + 1, qty[i], weight[i])
                        })
                        model.repo.startTrip(d.id)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(if (busy) "Starting..." else "Save and start trip") }
        },
        dismissButton = { TextButton(onClick = onClose, enabled = !busy) { Text("Cancel") } },
    )
}

@Composable
private fun DispatchForm(model: AppModel, id: Int?, onClose: (Int?) -> Unit) {
    val refs = rememberLoad(model, "form-refs") { Triple(model.repo.vehicles(), model.repo.drivers(), model.repo.trailers()) }
    val requesters = rememberLoad(model, "form-requesters") { model.repo.requesters() }
    val existing = rememberLoad(model, "form-$id") { id?.let { model.repo.dispatch(it) to model.repo.lines(it) } }
    BackHandler { onClose(null) }
    val data = refs.data
    if (data == null || (id != null && existing.data == null)) {
        Column(Modifier.padding(14.dp)) { ErrorText(refs.error ?: existing.error); if (refs.loading || existing.loading) Loading() }
        return
    }
    val (vehicles, drivers, trailers) = data
    val d = existing.data?.first
    var ref by remember { mutableStateOf(d?.ref ?: "DSP-" + SimpleDateFormat("yyMMdd-HHmm", Locale.US).format(Date())) }
    var date by remember { mutableStateOf(d?.date ?: today()) }
    var vehicle by remember { mutableStateOf(vehicles.firstOrNull { it.id == d?.vehicleId }) }
    var driver by remember { mutableStateOf(drivers.firstOrNull { it.id == d?.driverId }) }
    var origin by remember { mutableStateOf(d?.origin ?: "") }
    var dest by remember { mutableStateOf(d?.destination ?: "") }
    var customer by remember { mutableStateOf(d?.customer ?: "") }
    var distance by remember { mutableStateOf(d?.distanceKm ?: 0.0) }
    var revenue by remember { mutableStateOf(d?.revenue ?: 0.0) }
    var driverCost by remember { mutableStateOf(d?.driverCost ?: 0.0) }
    var tolls by remember { mutableStateOf(d?.tollCost ?: 0.0) }
    var other by remember { mutableStateOf(d?.otherCost ?: 0.0) }
    var notes by remember { mutableStateOf(d?.notes ?: "") }
    var demandType by remember { mutableStateOf(d?.demandType ?: "") }
    var requestedBy by remember { mutableStateOf(d?.requestedBy ?: "") }
    var requesterContact by remember { mutableStateOf(d?.requesterContact ?: "") }
    var orderRef by remember { mutableStateOf(d?.orderRef ?: "") }
    var requiredDate by remember { mutableStateOf(d?.requiredDate ?: "") }
    // a new dispatch follows the truck's regular driver until a driver is picked by hand
    var driverByHand by remember { mutableStateOf(d != null) }
    var trailer by remember { mutableStateOf(trailers.firstOrNull { it.id == d?.trailerId }) }
    var coDriver by remember { mutableStateOf(drivers.firstOrNull { it.id == d?.coDriverId }) }
    // a new dispatch takes the trailer coupled to the horse until a trailer is picked by hand
    var trailerByHand by remember { mutableStateOf(d != null) }
    val lines = remember { mutableStateListOf<Line>().apply { addAll(existing.data?.second?.ifEmpty { null } ?: listOf(Line())) } }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    val tonnes = lines.sumOf { it.normalized().weightT }
    val cap = (if (vehicle?.isHorse == true) trailer?.capacity else null) ?: vehicle?.capacity ?: 0.0
    Column(Modifier.fillMaxSize().imePadding()) {
        Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { onClose(null) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Text(if (id == null) "New dispatch" else "Edit ${d?.ref}", fontSize = 20.sp, fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f))
            Button(enabled = !busy, onClick = {
                error = when {
                    ref.isBlank() || vehicle == null || driver == null -> "Dispatch ref, truck and driver are required."
                    lines.any { it.product.isBlank() } -> "Every load line needs a product."
                    coDriver != null && coDriver?.id == driver?.id -> "The co-driver must be a different person from the driver."
                    requiredDate.isNotBlank() && !Regex("""\d{4}-\d{2}-\d{2}""").matches(requiredDate) ->
                        "Required by: use YYYY-MM-DD, or leave it empty."
                    else -> null
                }
                if (error != null) return@Button
                busy = true
                val header = JSONObject().put("ref", ref.trim()).put("date", date).put("vehicle_id", vehicle!!.id)
                    .put("driver_id", driver!!.id)
                    .put("trailer_id", if (vehicle!!.isHorse) trailer?.id ?: JSONObject.NULL else JSONObject.NULL)
                    .put("co_driver_id", coDriver?.id ?: JSONObject.NULL).put("origin", origin).put("destination", dest).put("customer", customer)
                    .put("distance_km", distance).put("revenue", revenue).put("driver_cost", driverCost)
                    .put("toll_cost", tolls).put("other_cost", other).put("notes", notes)
                    .put("demand_type", demandType).put("requested_by", requestedBy.trim())
                    .put("requester_contact", requesterContact.trim()).put("order_ref", orderRef.trim())
                    .put("required_date", requiredDate.trim())
                model.run {
                    try {
                        val saved = model.repo.saveDispatch(id, header, lines.toList())
                        model.message("Dispatch ${ref.trim()} saved")
                        model.changed()
                        onClose(saved)
                    } catch (e: com.fleetmanagerpro.office.data.ApiException) {
                        error = e.message
                    } finally {
                        busy = false
                    }
                }
            }) { Text(if (busy) "Saving..." else "Save") }
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            ErrorText(error)
            Panel(title = "Trip") {
                AdaptiveGrid(listOf(
                    { m -> OutlinedTextField(ref, { ref = it }, label = { Text("Dispatch ref *") }, singleLine = true, modifier = m) },
                    { m -> OutlinedTextField(date, { date = it }, label = { Text("Date (YYYY-MM-DD)") }, singleLine = true, modifier = m) },
                    { m -> Dropdown("Truck *", vehicles.filter { it.status != "Retired" }, vehicle,
                        { "${it.unit} · ${it.model}" + (if (it.isHorse) " · horse" else " · ${fmt(it.capacity)} t") +
                            if (it.status != "Active") " (${it.status})" else "" },
                        { v ->
                            vehicle = v
                            if (!trailerByHand) trailer = trailers.firstOrNull { it.id == v.trailerId }
                            if (!driverByHand) drivers.firstOrNull { it.id == v.regularDriverId && it.status == "Active" }
                                ?.let { driver = it }
                        }, m) },
                    { m -> Dropdown("Driver *", drivers.filter { it.status == "Active" }, driver, { it.name },
                        { driver = it; driverByHand = true }, m) },
                    { m -> Dropdown("Trailer", listOf<com.fleetmanagerpro.office.data.Trailer?>(null) +
                        trailers.filter { it.status == "Active" }, trailer,
                        { it?.let { t -> "${t.unit} · ${t.type} · ${fmt(t.capacity)} t" } ?: "No trailer" },
                        { trailer = it; trailerByHand = true }, m, enabled = vehicle?.isHorse == true) },
                    { m -> Dropdown("Co-driver", listOf<com.fleetmanagerpro.office.data.Driver?>(null) +
                        drivers.filter { it.status == "Active" }, coDriver, { it?.name ?: "No co-driver" },
                        { coDriver = it }, m) },
                    { m -> OutlinedTextField(origin, { origin = it }, label = { Text("Origin") }, singleLine = true, modifier = m) },
                    { m -> OutlinedTextField(dest, { dest = it }, label = { Text("Destination") }, singleLine = true, modifier = m) },
                    { m -> OutlinedTextField(customer, { customer = it }, label = { Text("Customer") }, singleLine = true, modifier = m) },
                ), minItemWidth = 260.dp)
                vehicle?.let { v ->
                    Text(if (v.regularDriver.isNotBlank()) "Regular driver of this truck: ${v.regularDriver}"
                         else "This truck has no regular driver", color = Palette.muted, fontSize = 12.sp)
                }
            }
            Panel(title = "Demand (who asked for this load)") {
                val known = requesters.data.orEmpty()
                AdaptiveGrid(listOf(
                    { m -> Dropdown("Demand type", DEMAND_TYPES, demandType.ifBlank { null }, { it }, { demandType = it }, m) },
                    { m -> OutlinedTextField(requestedBy, { requestedBy = it }, label = { Text("Requested by") },
                        placeholder = { Text("Customer, branch or department") }, singleLine = true, modifier = m) },
                    { m -> OutlinedTextField(requesterContact, { requesterContact = it }, label = { Text("Contact") },
                        placeholder = { Text("Name and phone") }, singleLine = true, modifier = m) },
                    { m -> OutlinedTextField(orderRef, { orderRef = it }, label = { Text("Order / PO ref") },
                        singleLine = true, modifier = m) },
                    { m -> OutlinedTextField(requiredDate, { requiredDate = it }, label = { Text("Required by (YYYY-MM-DD)") },
                        singleLine = true, modifier = m) },
                ), minItemWidth = 220.dp)
                val q = requestedBy.trim().lowercase()
                val hints = if (q.isEmpty()) emptyList() else known.filter { it.lowercase().contains(q) && it != requestedBy }.take(4)
                if (hints.isNotEmpty()) Row(Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    hints.forEach { h -> FilterChip(selected = false, onClick = { requestedBy = h }, label = { Text(h) }) }
                }
            }
            Panel(title = "Load lines") {
                lines.forEachIndexed { i, l ->
                    LineEditor(i, l, onChange = { lines[i] = it }, onRemove = { if (lines.size > 1) lines.removeAt(i) })
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    val over = cap > 0 && tonnes > cap
                    Text("${lines.size} line(s) · ${fmt(tonnes, 3)} t" + if (cap > 0) " of ${fmt(cap)} t (${(tonnes / cap * 100).toInt()}%)" else "",
                        color = if (over) Palette.bad else Palette.ok, fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.weight(1f))
                    OutlinedButton(onClick = { lines.add(Line(product = lines.last().product)) }) { Text("+ Add line") }
                }
            }
            Panel(title = "Costing & notes") {
                AdaptiveGrid(listOf(
                    { m -> NumberField("Distance", distance, { distance = it }, m, "km") },
                    { m -> NumberField("Revenue", revenue, { revenue = it }, m) },
                    { m -> NumberField("Driver cost", driverCost, { driverCost = it }, m) },
                    { m -> NumberField("Tolls & border", tolls, { tolls = it }, m) },
                    { m -> NumberField("Other costs", other, { other = it }, m) },
                ), minItemWidth = 150.dp)
                OutlinedTextField(notes, { notes = it }, label = { Text("Notes") }, modifier = Modifier.fillMaxWidth())
            }
            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun LineEditor(index: Int, line: Line, onChange: (Line) -> Unit, onRemove: () -> Unit) {
    val n = line.normalized()
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(Palette.panel).padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Line ${index + 1}", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
            IconButton(onClick = onRemove) { Icon(Icons.Filled.Delete, "Remove line", tint = Palette.bad) }
        }
        AdaptiveGrid(listOf(
            { m -> Dropdown("Product", PRODUCTS, line.product, { it }, { onChange(line.copy(product = it)) }, m) },
            { m -> OutlinedTextField(line.description, { onChange(line.copy(description = it)) }, label = { Text("Details") },
                singleLine = true, modifier = m) },
            { m -> Dropdown("Unit", UNITS, line.unit, { it }, { onChange(line.copy(unit = it)) }, m) },
            { m -> NumberField("Quantity", line.quantity, { onChange(line.copy(quantity = it)) }, m) },
            { m ->
                if (line.unit == "t" || line.unit == "kg") KeyValue("Weight", "${fmt(n.weightT, 3)} t", m.padding(top = 8.dp))
                else NumberField("Weight", line.weightT, { onChange(line.copy(weightT = it)) }, m, "t")
            },
        ), minItemWidth = 150.dp, spacing = 8.dp)
    }
}

@Composable
private fun ChecklistScreen(model: AppModel, dispatchId: Int, onClose: () -> Unit) {
    BackHandler(onBack = onClose)
    val state = rememberLoad(model, "checks-$dispatchId") { model.repo.checks(dispatchId) }
    val head = rememberLoad(model, "checks-head-$dispatchId") { model.repo.dispatch(dispatchId) }
    val signed = rememberLoad(model, "sign-$dispatchId") { model.repo.countersigned(dispatchId) }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Column(Modifier.weight(1f)) {
                Text("Pre-dispatch checklist", fontSize = 20.sp, fontWeight = FontWeight.Bold)
                head.data?.let { Text("${it.ref} · ${it.unit} · ${it.driver}", color = Palette.muted, fontSize = 13.sp) }
            }
        }
        ErrorText(state.error)
        val checks = state.data ?: run { if (state.loading) Loading(); return@Column }
        val done = checks.count { it.status != "Not checked" }
        val fails = checks.count { it.status == "Fail" }
        Text("$done/${checks.size} checked · $fails defect(s) · ticks save immediately in your name",
            color = if (fails > 0) Palette.bad else if (done == checks.size) Palette.ok else Palette.warn,
            modifier = Modifier.padding(horizontal = 16.dp))
        Row(Modifier.padding(horizontal = 16.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Driver countersign: ${head.data?.driver ?: "the driver"} inspected the vehicle and load and " +
                "accepts them as recorded", fontSize = 13.sp, modifier = Modifier.weight(1f))
            androidx.compose.material3.Switch(checked = signed.data == true, onCheckedChange = { on ->
                model.run({ model.changed() }) { model.repo.countersign(dispatchId, on) }
            })
        }
        BoxWithConstraints(Modifier.fillMaxSize()) {
            val cols = if (maxWidth >= 900.dp) 2 else 1  // tablets: both lists side by side
            val groups = checks.groupBy { it.category }.toList()
            Row(Modifier.fillMaxSize()) {
                groups.chunked((groups.size + cols - 1) / cols).forEach { chunk ->
                    Column(Modifier.weight(1f).fillMaxHeight().verticalScroll(rememberScrollState()).padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        chunk.forEach { (category, items) ->
                            Panel {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text("$category (${items.size})", fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                                    TextButton(onClick = {
                                        model.run({ model.changed() }) { model.repo.tickAll(dispatchId, category) }
                                    }) { Text("Tick all OK") }
                                }
                                items.forEach { c -> CheckRow(model, dispatchId, c) }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CheckRow(model: AppModel, dispatchId: Int, c: Check) {
    var note by remember(c.notes) { mutableStateOf(c.notes) }
    var defect by remember(c.status) { mutableStateOf(c.status == "Fail") }
    val initials = c.checkedBy.replace("(mobile)", "").split(" ").filter { it.isNotBlank() }.take(3)
        .joinToString("") { it.first().uppercase() }
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = c.status == "Pass", onCheckedChange = { on ->
                model.run({ model.changed() }) {
                    model.repo.setCheck(dispatchId, c.item, if (on) "Pass" else "Not checked", "")
                }
            })
            Text(c.item, modifier = Modifier.weight(1f), fontSize = 14.sp)
            if (c.checkedBy.isNotBlank()) Text("$initials ${c.checkedAt.drop(11).take(5)}", color = Palette.muted, fontSize = 11.sp)
            Checkbox(checked = defect, onCheckedChange = { on ->
                defect = on
                if (!on) model.run({ model.changed() }) { model.repo.setCheck(dispatchId, c.item, "Not checked", "") }
            }, colors = CheckboxDefaults.colors(checkedColor = Palette.bad, uncheckedColor = Palette.bad.copy(alpha = 0.6f)))
            Text("Defect", color = Palette.bad, fontSize = 12.sp)
        }
        if (defect) Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(note, { note = it }, placeholder = { Text("Describe the defect") }, singleLine = true,
                modifier = Modifier.weight(1f))
            TextButton(enabled = note.isNotBlank(), onClick = {
                model.run({ model.changed() }) { model.repo.setCheck(dispatchId, c.item, "Fail", note) }
            }) { Text("Save") }
        }
    }
}
