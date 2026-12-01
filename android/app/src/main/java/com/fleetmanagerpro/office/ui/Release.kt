package com.fleetmanagerpro.office.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fleetmanagerpro.office.data.Actual
import com.fleetmanagerpro.office.data.Dispatch
import com.fleetmanagerpro.office.data.Driver
import com.fleetmanagerpro.office.data.GateCheck
import com.fleetmanagerpro.office.data.Line
import com.fleetmanagerpro.office.data.RecheckItem
import com.fleetmanagerpro.office.data.SUBSTITUTION_REASONS
import com.fleetmanagerpro.office.data.Trailer

/**
 * Release at the gate from the phone, as on Windows: 1 what actually leaves (reason code when it differs from the
 * plan), 2 the documents read at the gate (typed or scanned; the server compares them with the vault) and the trailer
 * pouch, 3 the 6 checks run by the server, 4 actual loaded, then release: gate pass, pouch issued, in transit.
 * The checklist and the driver's countersign must be done first (Checklist screen); the server enforces it too.
 */
@Composable
fun ReleaseScreen(model: AppModel, d: Dispatch, lines: List<Line>, onClose: (released: Boolean) -> Unit) {
    BackHandler { onClose(false) }
    val refs = rememberLoad(model, "release-refs-${d.id}") {
        Triple(model.repo.vehicles(), model.repo.drivers(), model.repo.trailers())
    }
    val data = refs.data
    if (data == null) {
        Column(Modifier.padding(14.dp)) { ErrorText(refs.error); if (refs.loading) Loading() }
        return
    }
    val (vehicles, drivers, trailers) = data
    var vehicle by remember { mutableStateOf(vehicles.firstOrNull { it.id == d.vehicleId }) }
    var trailer by remember { mutableStateOf(trailers.firstOrNull { it.id == d.trailerId }) }
    var driver by remember { mutableStateOf(drivers.firstOrNull { it.id == d.driverId }) }
    var coDriver by remember { mutableStateOf(drivers.firstOrNull { it.id == d.coDriverId }) }
    var reason by remember { mutableStateOf("") }
    var note by remember { mutableStateOf("") }
    val items = remember { mutableStateListOf<RecheckItem>() }
    val entered = remember { mutableStateMapOf<String, String>() }
    var trailerPlate by remember { mutableStateOf("") }
    var pouchCode by remember { mutableStateOf("") }
    var pouchPlate by remember { mutableStateOf("") }
    var results by remember { mutableStateOf<List<GateCheck>>(emptyList()) }
    var checkedFor by remember { mutableStateOf<Actual?>(null) }
    val qty = remember { mutableStateListOf<Double>().apply { addAll(lines.map { it.loadedQty ?: it.quantity }) } }
    val weight = remember { mutableStateListOf<Double>().apply { addAll(lines.map { it.loadedWeightT ?: it.weightT }) } }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    val actual = vehicle?.let { v -> driver?.let { dr -> Actual(v.id, if (v.isHorse) trailer?.id else null, dr.id, coDriver?.id) } }
    val substituted = actual != null && (actual.vehicleId != d.vehicleId || actual.trailerId != d.trailerId ||
        actual.driverId != d.driverId || actual.coDriverId != d.coDriverId)
    val passed = results.isNotEmpty() && results.all { it.result == "PASS" } && checkedFor == actual

    LaunchedEffect(actual) {  // the documents to read follow the actual resources
        val a = actual ?: return@LaunchedEffect
        results = emptyList()
        model.run { items.clear(); items.addAll(model.repo.recheckItems(a)) }
    }
    val scanner = rememberDocScanner { scan ->
        if (scan == null) return@rememberDocScanner
        model.run({}) {
            val hits = model.repo.matchScan(items, scan.text)
            hits.forEach { (key, number) -> if (entered[key].isNullOrBlank()) entered[key] = number }
            model.message(if (hits.isEmpty()) "No vault document number found in this scan" else "${hits.size} number(s) found")
        }
    }

    Column(Modifier.fillMaxSize().imePadding()) {
        Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { onClose(false) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Column(Modifier.weight(1f)) {
                Text("Release ${d.ref}", fontSize = 20.sp, fontWeight = FontWeight.Bold)
                Text("${d.origin} → ${d.destination} · checklist ${d.checksDone}/21", color = Palette.muted, fontSize = 13.sp)
            }
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            ErrorText(error)
            Panel(title = "1 · What actually leaves") {
                Dropdown("Truck / horse", vehicles.filter { it.status != "Retired" }, vehicle, { it.unit }, { vehicle = it },
                    Modifier.fillMaxWidth())
                Dropdown("Trailer", listOf<Trailer?>(null) + trailers.filter { it.status == "Active" }, trailer,
                    { it?.unit ?: "No trailer" }, { trailer = it }, Modifier.fillMaxWidth(), enabled = vehicle?.isHorse == true)
                Dropdown("Driver", drivers.filter { it.status == "Active" }, driver, { it.name }, { driver = it },
                    Modifier.fillMaxWidth())
                Dropdown("Co-driver", listOf<Driver?>(null) + drivers.filter { it.status == "Active" }, coDriver,
                    { it?.name ?: "No co-driver" }, { coDriver = it }, Modifier.fillMaxWidth())
                if (substituted) {
                    Text("Substitution: different from the plan. A reason code is required.", color = Palette.warn,
                        fontSize = 13.sp)
                    Dropdown("Reason code", SUBSTITUTION_REASONS, reason.ifBlank { null }, { it }, { reason = it },
                        Modifier.fillMaxWidth())
                    OutlinedTextField(note, { note = it }, label = { Text("What happened") }, singleLine = true,
                        modifier = Modifier.fillMaxWidth())
                }
            }
            Panel(title = "2 · Documents read at the gate") {
                Text("Type the number printed on each document, or scan documents: numbers found are filled in.",
                    color = Palette.muted, fontSize = 13.sp)
                OutlinedButton(onClick = scanner, modifier = Modifier.fillMaxWidth()) { Text("Scan a document") }
                items.forEach { it ->
                    OutlinedTextField(entered[it.key] ?: "", { v -> entered[it.key] = v; results = emptyList() },
                        label = { Text("${it.owner} · ${it.label}") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                        placeholder = { Text(if (it.inVault) "number on the document" else "not in the vault") })
                }
                if (actual?.trailerId != null) {
                    OutlinedTextField(trailerPlate, { trailerPlate = it; results = emptyList() },
                        label = { Text("Plate on the trailer") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(pouchCode, { pouchCode = it; results = emptyList() },
                        label = { Text("Pouch label: asset code") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(pouchPlate, { pouchPlate = it; results = emptyList() },
                        label = { Text("Pouch label: plate") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                }
            }
            Panel(title = "3 · The 6 checks") {
                Button(enabled = !busy && actual != null, modifier = Modifier.fillMaxWidth(), onClick = {
                    val a = actual ?: return@Button
                    busy = true
                    error = null
                    model.run({ busy = false }) {
                        try {
                            results = model.repo.runGateChecks(d.id, a, entered.toMap(), trailerPlate, pouchCode, pouchPlate)
                            checkedFor = a
                        } catch (e: com.fleetmanagerpro.office.data.ApiException) {
                            error = e.message
                        }
                    }
                }) { Text(if (busy) "Checking..." else "Run the 6 checks") }
                results.forEach { r ->
                    Row {
                        Text("${r.no}. ${r.name}", modifier = Modifier.weight(1f), fontSize = 14.sp)
                        Text(r.result, color = if (r.result == "PASS") Palette.ok else Palette.bad, fontWeight = FontWeight.Bold)
                    }
                    if (r.result == "FAIL") Text(r.detail, color = Palette.bad, fontSize = 12.sp)
                }
            }
            Panel(title = "4 · Actual loaded") {
                lines.forEachIndexed { i, l ->
                    Text("${i + 1}. ${l.product} · planned ${fmt(l.quantity)} ${l.unit}", fontWeight = FontWeight.SemiBold)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        NumberField("Loaded", qty[i], { v -> qty[i] = v; weight[i] = l.loadedWeightFor(v, weight[i]) },
                            Modifier.weight(1f), l.unit)
                        if (l.unit != "t" && l.unit != "kg")
                            NumberField("Weight", weight[i], { weight[i] = it }, Modifier.weight(1f), "t")
                    }
                }
            }
            Button(enabled = !busy && passed && (!substituted || reason.isNotBlank()), modifier = Modifier.fillMaxWidth(),
                onClick = {
                    val a = actual ?: return@Button
                    busy = true
                    error = null
                    model.run({ busy = false }) {
                        try {
                            if (lines.isNotEmpty()) model.repo.recordLoaded(d.id, lines.mapIndexed { i, l ->
                                Triple(if (l.lineNo > 0) l.lineNo else i + 1, qty[i], weight[i])
                            })
                            val gate = model.repo.releaseDispatch(d.id, a, reason, note.trim())
                            model.message("${d.ref} released · gate pass $gate")
                            model.changed()
                            onClose(true)
                        } catch (e: com.fleetmanagerpro.office.data.ApiException) {
                            error = e.message
                        }
                    }
                }) { Text(if (passed) "Release · issue gate pass" else "Release (after all 6 checks pass)") }
            Spacer(Modifier.height(24.dp))
        }
    }
}
