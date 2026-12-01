package com.fleetmanagerpro.office.data

import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

const val BUCKET = "fleet-uploads"
val UNITS = listOf("t", "kg", "L", "m³", "pallets", "cartons", "crates", "bags", "bunches", "units")
val PRODUCTS = listOf("Bananas", "Beverages", "Dry Goods", "Frozen", "Fresh Produce", "General")
val DOC_TYPES = listOf(
    "Driver licence", "ID / passport", "Medical certificate", "Training certificate", "Credentials / permit",
    "Vehicle licence", "Insurance", "Certificate of fitness", "Fuel receipt (POP)", "Delivery note / POD",
    "Waybill / invoice", "Pre-dispatch checklist", "Trip sheet", "Receipt", "Incident report", "Other",
)

fun now(): String = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date())
fun today(): String = now().take(10)

private fun JSONObject.str(k: String) = if (isNull(k)) "" else optString(k)
private fun JSONObject.num(k: String) = if (isNull(k)) 0.0 else optDouble(k, 0.0)
private fun JSONObject.int(k: String) = if (isNull(k)) 0 else optInt(k, 0)
private fun JSONObject.numOrNull(k: String): Double? = if (!has(k) || isNull(k)) null else optDouble(k)
private fun JSONObject.intOrNull(k: String): Int? = if (!has(k) || isNull(k)) null else optInt(k)
private inline fun <T> JSONArray.map(f: (JSONObject) -> T): List<T> = (0 until length()).map { f(getJSONObject(it)) }

data class Dashboard(
    val activeVehicles: Int, val inWorkshop: Int, val planned: Int, val inTransit: Int, val completedToday: Int,
    val tonnesOpen: Double, val fuelWithoutPop: Int, val docsExpiring: Int, val checksIncomplete: Int,
)

data class Dispatch(
    val id: Int, val ref: String, val date: String, val vehicleId: Int, val driverId: Int, val reg: String,
    val driver: String, val origin: String, val destination: String, val customer: String, val product: String,
    val tonnage: Double, val distanceKm: Double, val revenue: Double, val driverCost: Double, val tollCost: Double,
    val otherCost: Double, val status: String, val notes: String, val capacity: Double, val lineCount: Int,
    val docCount: Int, val checksDone: Int, val checkFails: Int, val completedBy: String, val completedAt: String,
    // demand: who asked for this load
    val demandType: String = "", val requestedBy: String = "", val requesterContact: String = "",
    val orderRef: String = "", val requiredDate: String = "",
    /** Tonnes actually loaded at Start trip; null until recorded. */
    val loadedT: Double? = null,
    // horse / trailer asset codes and the optional co-driver
    val assetCode: String = "", val trailerId: Int? = null, val trailerCode: String = "", val trailerPlate: String = "",
    val coDriverId: Int? = null, val coDriver: String = "",
    /** Live state on the road (DISPATCHED_EN_ROUTE, AT_CHECKPOINT_DELAYED, BREAKDOWN_HOLD, ACCIDENT_ALERT, ...). */
    val tripState: String = "", val gatePass: String = "",
) {
    /** "HRS-001 · ABC 1234" */
    val unit get() = unitLabel(assetCode, reg)
    val trailer get() = unitLabel(trailerCode, trailerPlate)

    companion object {
        fun from(o: JSONObject) = Dispatch(
            o.int("id"), o.str("ref"), o.str("date"), o.int("vehicle_id"), o.int("driver_id"), o.str("reg"),
            o.str("driver"), o.str("origin"), o.str("destination"), o.str("customer"), o.str("product_line"),
            o.num("tonnage"), o.num("distance_km"), o.num("revenue"), o.num("driver_cost"), o.num("toll_cost"),
            o.num("other_cost"), o.str("status"), o.str("notes"), o.num("capacity_t"), o.int("line_count"),
            o.int("doc_count"), o.int("checks_done"), o.int("check_fails"), o.str("completed_by"), o.str("completed_at"),
            o.str("demand_type"), o.str("requested_by"), o.str("requester_contact"), o.str("order_ref"),
            o.str("required_date"), if (!o.has("loaded_t") || o.isNull("loaded_t")) null else o.optDouble("loaded_t"),
            o.str("asset_code"), o.intOrNull("trailer_id"), o.str("trailer_code"), o.str("trailer_plate"),
            o.intOrNull("co_driver_id"), o.str("co_driver"), o.str("trip_state"), o.str("gate_pass_no"),
        )
    }
}

data class Line(
    val product: String = PRODUCTS.first(), val description: String = "", val unit: String = "t",
    val quantity: Double = 0.0, val weightT: Double = 0.0, val notes: String = "",
    /** Line number on the server (0 for a new line); actual loaded quantity and tonnes, null until recorded. */
    val lineNo: Int = 0, val loadedQty: Double? = null, val loadedWeightT: Double? = null,
) {
    /** Tonnes for a loaded quantity: follows the quantity for mass units, else the given weight. */
    fun loadedWeightFor(qty: Double, weight: Double): Double = when (unit) {
        "t" -> qty
        "kg" -> qty / 1000.0
        else -> weight
    }

    /** Tonnes follow the quantity for mass units; other units carry an entered weight. */
    fun normalized(): Line = when (unit) {
        "t" -> copy(weightT = quantity)
        "kg" -> copy(weightT = quantity / 1000.0)
        else -> this
    }

    fun json(): JSONObject = JSONObject().put("product", product).put("description", description).put("unit", unit)
        .put("quantity", quantity).put("weight_t", weightT).put("notes", notes)
}

data class Vehicle(
    val id: Int, val reg: String, val model: String, val type: String, val capacity: Double, val odometer: Double,
    val status: String, val depot: String, val lastFix: String, val lastSpeed: Double,
    val licenceExpiry: String, val insuranceExpiry: String, val cofExpiry: String,
    /** The truck's regular driver (filled in on new dispatches), or null. */
    val regularDriverId: Int? = null, val regularDriver: String = "",
    /** Asset code (HRS-001 / RGD-001), Tractor_Horse or Rigid_Truck, and the trailer coupled to a horse. */
    val assetCode: String = "", val truckType: String = "Rigid_Truck", val trailerId: Int? = null,
    val trailerCode: String = "", val trailerPlate: String = "",
) {
    val isHorse get() = truckType == "Tractor_Horse"
    val unit get() = unitLabel(assetCode, reg)
}

data class Trailer(val id: Int, val assetCode: String, val plate: String, val type: String, val capacity: Double,
                   val status: String, val coupledTo: Int?) {
    val unit get() = unitLabel(assetCode, plate)
}

fun unitLabel(code: String, plate: String): String = listOf(code, plate).filter { it.isNotBlank() }.joinToString(" · ")

val TRUCK_TYPES = listOf("Tractor_Horse", "Rigid_Truck")

val DEMAND_TYPES = listOf("Customer order", "Branch / depot transfer", "Stock replenishment", "Internal request", "Other")

data class Driver(val id: Int, val name: String, val phone: String, val licenceNo: String, val licenceExpiry: String,
                  val status: String)

/** A report from the server: column names and rows of values (numbers, text or null). */
data class Report(val columns: List<String>, val rows: List<List<Any?>>)

data class Check(val item: String, val category: String, val status: String, val notes: String,
                 val checkedBy: String, val checkedAt: String)

data class FuelFill(val id: Int, val date: String, val reg: String, val driver: String, val litres: Double,
                    val cost: Double, val odometer: Double, val station: String, val source: String,
                    val hasPop: Boolean)

data class Doc(val id: Int, val title: String, val type: String, val owner: String, val filename: String,
               val mime: String, val size: Int, val expiry: String, val uploadedBy: String, val uploadedAt: String,
               val storagePath: String)

/** What actually leaves at the gate (may differ from the plan). */
data class Actual(val vehicleId: Int, val trailerId: Int?, val driverId: Int, val coDriverId: Int?) {
    fun json(): JSONObject = JSONObject().put("vehicle_id", vehicleId).put("trailer_id", trailerId ?: JSONObject.NULL)
        .put("driver_id", driverId).put("co_driver_id", coDriverId ?: JSONObject.NULL)
}

/** A document read at the gate; the phone never receives the vault's number for it. */
data class RecheckItem(val key: String, val ownerType: String, val ownerId: Int, val owner: String, val docCode: String,
                       val label: String, val inVault: Boolean) {
    fun json(): JSONObject = JSONObject().put("key", key).put("owner_type", ownerType).put("owner_id", ownerId)
        .put("doc_code", docCode)
}

data class GateCheck(val no: Int, val name: String, val result: String, val detail: String)

data class VaultDoc(val code: String, val label: String, val required: Boolean, val expires: Boolean,
                    val number: String, val expiry: String, val version: Int, val daysLeft: Int?)

val VAULT_TYPES = mapOf(
    "vehicle" to listOf("INSURANCE_SONAS" to "Insurance (SONAS)", "CONTROLE_TECHNIQUE" to "Contrôle technique",
        "PROVINCIAL_VIGNETTE" to "Provincial vignette", "CARTE_ROSE" to "Carte rose (registration)",
        "TRANSPORT_PERMIT" to "Transport permit", "CROSS_BORDER_PERMIT" to "Cross-border permit"),
    "trailer" to listOf("TRAILER_INSURANCE" to "Trailer insurance", "TRAILER_CONTROLE_TECHNIQUE" to "Trailer contrôle technique",
        "TRAILER_CARTE_ROSE" to "Trailer carte rose", "TRAILER_PERMIT" to "Trailer permit"),
    "driver" to listOf("NATIONAL_DRIVING_LICENSE" to "National driving licence", "GOCONGO_INTERNAL_PERMIT" to "GoCongo internal permit",
        "SIX_MONTH_REEVALUATION_CERT" to "6-month re-evaluation", "MEDICAL_FITNESS_CERT" to "Medical fitness",
        "DEFENSIVE_DRIVING_CERT" to "Defensive driving", "NATIONAL_ID_PASSPORT" to "National ID / passport"),
)
val NO_EXPIRY = setOf("CARTE_ROSE", "TRAILER_CARTE_ROSE")
val SUBSTITUTION_REASONS = listOf("BREAKDOWN", "DOCUMENT_HOLD", "DRIVER_UNAVAILABLE", "IN_WORKSHOP", "CAPACITY_CHANGE",
    "OPERATIONAL_REQUEST", "OTHER")

/** Everything the screens need, over the Supabase client. */
class Repo(val api: Supabase) {

    suspend fun dashboard(): Dashboard {
        val o = JSONObject(api.rpc("dashboard", JSONObject().put("p_today", today())).ifBlank { "{}" }.let {
            if (it == "null") "{}" else it
        })
        return Dashboard(o.int("active_vehicles"), o.int("in_workshop"), o.int("planned"), o.int("in_transit"),
            o.int("completed_today"), o.num("tonnes_open"), o.int("fuel_without_pop"), o.int("docs_expiring"),
            o.int("checks_incomplete"))
    }

    suspend fun companyName(): String = api.rpc("company_name").trim('"').let { if (it == "null") "" else it }

    suspend fun dispatches(status: String? = null): List<Dispatch> {
        val f = if (status == null) "" else "&status=eq.${Supabase.enc(status)}"
        return api.select("v_dispatches", "select=*$f&order=date.desc,id.desc&limit=300").map(Dispatch::from)
    }

    suspend fun dispatch(id: Int): Dispatch =
        Dispatch.from(api.select("v_dispatches", "select=*&id=eq.$id").getJSONObject(0))

    suspend fun lines(dispatchId: Int): List<Line> =
        api.select("dispatch_lines", "select=*&dispatch_id=eq.$dispatchId&order=line_no").map {
            Line(it.str("product"), it.str("description"), it.str("unit"), it.num("quantity"), it.num("weight_t"),
                it.str("notes"), it.int("line_no"), it.numOrNull("loaded_qty"), it.numOrNull("loaded_weight_t"))
        }

    suspend fun vehicles(): List<Vehicle> = api.select("v_vehicles", "select=*&order=reg").map {
        Vehicle(it.int("id"), it.str("reg"), it.str("model"), it.str("vehicle_type"), it.num("capacity_t"),
            it.num("odometer"), it.str("status"), it.str("home_depot"), it.str("last_fix"), it.num("last_speed"),
            it.str("licence_expiry"), it.str("insurance_expiry"), it.str("cof_expiry"),
            it.intOrNull("assigned_driver_id"), it.str("regular_driver"), it.str("asset_code"),
            it.str("truck_type").ifBlank { "Rigid_Truck" }, it.intOrNull("trailer_id"), it.str("trailer_code"),
            it.str("trailer_plate"))
    }

    suspend fun trailers(): List<Trailer> = api.select("trailers", "select=*&order=asset_code").map {
        Trailer(it.int("id"), it.str("asset_code"), it.str("plate"), it.str("trailer_type"), it.num("capacity_t"),
            it.str("status"), it.intOrNull("current_vehicle_id"))
    }

    /** Requesters used before, for the "Requested by" suggestions. */
    suspend fun requesters(): List<String> =
        api.select("dispatches", "select=requested_by&requested_by=neq.&order=date.desc&limit=500")
            .map { it.str("requested_by") }.filter { it.isNotBlank() }.distinct()

    /** Actual loaded per line [(line no, qty, tonnes)]; returns the loaded tonnes. */
    suspend fun recordLoaded(dispatchId: Int, loaded: List<Triple<Int, Double, Double>>) {
        val lines = JSONArray(loaded.map { (no, qty, t) ->
            JSONObject().put("line_no", no).put("loaded_qty", qty).put("loaded_weight_t", t)
        })
        api.rpc("record_loaded", JSONObject().put("p_id", dispatchId).put("p_lines", lines).put("p_at", now()))
    }

    /** Checkpoint, delay, breakdown, accident (starts the 24-hour report clock), arrival, return... */
    suspend fun logTripEvent(dispatchId: Int, type: String, location: String, details: String, delayMins: Double) {
        api.rpc("log_trip_event", JSONObject().put("p_id", dispatchId).put("p_type", type).put("p_at", now())
            .put("p_location", location).put("p_details", details).put("p_delay_mins", delayMins))
    }

    // ── gate recheck and release (the server runs the 6 checks) ──
    suspend fun recheckItems(a: Actual): List<RecheckItem> {
        val arr = JSONArray(api.rpc("recheck_items", JSONObject().put("p_vehicle", a.vehicleId)
            .put("p_trailer", a.trailerId ?: JSONObject.NULL).put("p_driver", a.driverId)
            .put("p_co_driver", a.coDriverId ?: JSONObject.NULL)).ifBlank { "[]" })
        return arr.map { RecheckItem(it.str("key"), it.str("owner_type"), it.int("owner_id"), it.str("owner"),
            it.str("doc_code"), it.str("label"), it.optBoolean("in_vault")) }
    }

    /** Which of these documents' numbers appear in the scanned text: {key: number}. */
    suspend fun matchScan(items: List<RecheckItem>, text: String): Map<String, String> {
        val o = JSONObject(api.rpc("match_scan", JSONObject().put("p_items", JSONArray(items.map { it.json() }))
            .put("p_text", text)).ifBlank { "{}" })
        return o.keys().asSequence().associateWith { o.getString(it) }
    }

    suspend fun runGateChecks(dispatchId: Int, a: Actual, entered: Map<String, String>, trailerPlate: String,
                              pouchCode: String, pouchPlate: String): List<GateCheck> {
        val arr = JSONArray(api.rpc("run_gate_checks", JSONObject().put("p_id", dispatchId).put("p_actual", a.json())
            .put("p_entered", JSONObject(entered)).put("p_trailer_plate", trailerPlate).put("p_pouch_code", pouchCode)
            .put("p_pouch_plate", pouchPlate).put("p_at", now())))
        return arr.map { GateCheck(it.int("check_no"), it.str("check_name"), it.str("result"), it.str("detail")) }
    }

    /** Release after a passing recheck: returns the gate pass number. */
    suspend fun releaseDispatch(dispatchId: Int, a: Actual, reason: String, note: String): String =
        api.rpc("release_dispatch", JSONObject().put("p_id", dispatchId).put("p_actual", a.json())
            .put("p_reason", reason).put("p_note", note).put("p_at", now())).trim().trim('"')

    // ── compliance vault ──
    suspend fun vaultList(ownerType: String, ownerId: Int): List<VaultDoc> =
        JSONArray(api.rpc("vault_list", JSONObject().put("p_type", ownerType).put("p_id", ownerId)).ifBlank { "[]" }).map {
            VaultDoc(it.str("doc_code"), it.str("label"), it.optBoolean("required"), it.optBoolean("expires"),
                it.str("document_number"), it.str("expiry_date").take(10), it.int("version"), it.intOrNull("days_left"))
        }

    /** Upload the scan, then add it as the document's new ACTIVE version (the old one is archived). */
    suspend fun addVaultVersion(ownerType: String, ownerId: Int, code: String, number: String, issue: String,
                                expiry: String, bytes: ByteArray, filename: String, scanned: Boolean): Int {
        val path = store(bytes, filename, "image/jpeg")
        val p = JSONObject().put("owner_type", ownerType).put("owner_id", ownerId).put("doc_code", code)
            .put("document_number", number).put("issue_date", issue).put("expiry_date", expiry).put("storage_path", path)
            .put("filename", filename).put("mime", "image/jpeg").put("size_bytes", bytes.size)
            .put("sha256", com.fleetmanagerpro.office.ui.sha256(bytes)).put("capture_mode", if (scanned) "SCAN" else "FILE_UPLOAD")
            .put("at", now())
        return api.rpc("add_vault_version", JSONObject().put("p", p)).trim().toInt()
    }

    suspend fun setRegularDriver(vehicleId: Int, driverId: Int?) {
        api.rpc("set_regular_driver", JSONObject().put("p_vehicle", vehicleId)
            .put("p_driver", driverId ?: JSONObject.NULL))
    }

    suspend fun drivers(): List<Driver> = api.select("drivers", "select=*&order=name").map {
        Driver(it.int("id"), it.str("name"), it.str("phone"), it.str("licence_no"), it.str("licence_expiry"),
            it.str("status"))
    }

    // ── management: reports and the truck / driver records (every write goes through a server function) ──
    suspend fun report(name: String, start: String, end: String): Report {
        val o = JSONObject(api.rpc("report", JSONObject().put("p_name", name).put("p_start", start).put("p_end", end)))
        val cols = o.getJSONArray("columns").let { a -> (0 until a.length()).map { a.getString(it) } }
        val rows = o.optJSONArray("rows") ?: JSONArray()
        return Report(cols, (0 until rows.length()).map { i ->
            val r = rows.getJSONArray(i)
            (0 until r.length()).map { j -> if (r.isNull(j)) null else r.get(j) }
        })
    }

    /** The full row of one vehicle or driver, for the edit forms. */
    suspend fun record(table: String, id: Int): JSONObject =
        api.select(table, "select=*&id=eq.$id").let { if (it.length() > 0) it.getJSONObject(0) else JSONObject() }

    suspend fun saveVehicle(v: JSONObject): Int = api.rpc("save_vehicle", JSONObject().put("p", v)).trim().toInt()

    suspend fun saveDriver(d: JSONObject): Int = api.rpc("save_driver", JSONObject().put("p", d)).trim().toInt()

    suspend fun saveDispatch(id: Int?, header: JSONObject, lines: List<Line>): Int {
        val p = JSONObject(header.toString()).put("lines", JSONArray(lines.map { it.normalized().json() }))
        if (id != null) p.put("id", id)
        return api.rpc("save_dispatch", JSONObject().put("p", p)).trim().toInt()
    }

    suspend fun startTrip(id: Int) {
        api.rpc("start_trip", JSONObject().put("p_id", id).put("p_at", now()))
    }

    suspend fun completeTrip(id: Int, start: Double, end: Double, fuelL: Double, fuelCost: Double,
                             delivered: Boolean, notes: String) {
        api.rpc("complete_trip", JSONObject().put("p_id", id).put("p_at", now()).put("p_start", start)
            .put("p_end", end).put("p_fuel_l", fuelL).put("p_fuel_cost", fuelCost).put("p_delivered", delivered)
            .put("p_notes", notes))
    }

    suspend fun checks(dispatchId: Int): List<Check> {
        api.rpc("ensure_checks", JSONObject().put("p_dispatch", dispatchId))
        return api.select("dispatch_checks", "select=*&dispatch_id=eq.$dispatchId&order=id").map {
            Check(it.str("item"), it.str("category"), it.str("status"), it.str("notes"), it.str("checked_by"),
                it.str("checked_at"))
        }.sortedBy { if (it.category == "Vehicle inspection") 0 else 1 }
    }

    suspend fun setCheck(dispatchId: Int, item: String, status: String, note: String) {
        api.rpc("set_check", JSONObject().put("p_dispatch", dispatchId).put("p_item", item).put("p_status", status)
            .put("p_note", note).put("p_at", now()))
    }

    suspend fun tickAll(dispatchId: Int, category: String) {
        api.rpc("tick_all", JSONObject().put("p_dispatch", dispatchId).put("p_category", category).put("p_at", now()))
    }

    /** Driver's countersign: needed (with every check OK and no open defect) before the trip can start. */
    suspend fun countersigned(dispatchId: Int): Boolean =
        api.select("dispatch_handover", "select=acknowledged&dispatch_id=eq.$dispatchId")
            .map { it.optInt("acknowledged", 0) }.firstOrNull() == 1

    suspend fun countersign(dispatchId: Int, on: Boolean) {
        api.rpc("countersign", JSONObject().put("p_dispatch", dispatchId).put("p_on", on).put("p_at", now()))
    }

    suspend fun fuel(): List<FuelFill> = api.select("v_fuel", "select=*&order=date.desc,id.desc&limit=300").map {
        FuelFill(it.int("id"), it.str("date"), it.str("reg"), it.str("driver"), it.num("litres"), it.num("cost"),
            it.num("odometer"), it.str("station"), it.str("source"), it.optBoolean("has_pop"))
    }

    /** Upload a file to Storage under the user's folder; returns its storage path. */
    private suspend fun store(bytes: ByteArray, filename: String, mime: String): String {
        val path = "office/${today()}/${UUID.randomUUID()}-${filename.replace(Regex("[^A-Za-z0-9._-]"), "_")}"
        api.upload(BUCKET, path, bytes, mime)
        return path
    }

    suspend fun addFuel(fill: JSONObject, receipt: ByteArray, filename: String, mime: String): Int {
        val path = store(receipt, filename, mime)
        val p = JSONObject(fill.toString()).put("storage_path", path).put("filename", filename).put("mime", mime)
            .put("size_bytes", receipt.size).put("uploaded_at", now())
        return api.rpc("add_fuel", JSONObject().put("p", p)).trim().toInt()
    }

    suspend fun addDocument(meta: JSONObject, bytes: ByteArray, filename: String, mime: String): Int {
        val path = store(bytes, filename, mime)
        val p = JSONObject(meta.toString()).put("storage_path", path).put("filename", filename).put("mime", mime)
            .put("size_bytes", bytes.size).put("uploaded_at", now())
        return api.rpc("add_document", JSONObject().put("p", p)).trim().toInt()
    }

    suspend fun documents(entity: String? = null, entityId: Int? = null): List<Doc> {
        val f = if (entity != null && entityId != null) "&entity_type=eq.$entity&entity_id=eq.$entityId" else ""
        return api.select("v_documents", "select=*$f&order=uploaded_at.desc,id.desc&limit=300").map {
            Doc(it.int("id"), it.str("title"), it.str("doc_type"), it.str("owner"), it.str("filename"),
                it.str("mime"), it.int("size_bytes"), it.str("expiry_date"), it.str("uploaded_by"),
                it.str("uploaded_at"), it.str("storage_path"))
        }
    }

    /** File bytes: from Storage (Android uploads) or from the database (Windows uploads). */
    suspend fun documentBytes(doc: Doc): ByteArray {
        if (doc.storagePath.isNotBlank()) return api.download(BUCKET, doc.storagePath)
        val o = JSONObject(api.rpc("document_content", JSONObject().put("p_id", doc.id)))
        return java.util.Base64.getMimeDecoder().decode(o.getString("base64"))
    }
}
