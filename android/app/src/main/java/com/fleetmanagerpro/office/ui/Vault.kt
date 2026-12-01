package com.fleetmanagerpro.office.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fleetmanagerpro.office.data.NO_EXPIRY
import com.fleetmanagerpro.office.data.VAULT_TYPES
import com.fleetmanagerpro.office.data.VaultDoc

private data class Owner(val type: String, val id: Int, val name: String)

/** Compliance vault on the phone: each truck's, trailer's or driver's documents, renewed by scanning. */
@Composable
fun VaultScreen(model: AppModel) {
    val owners = rememberLoad(model, "vault-owners") {
        model.repo.vehicles().filter { it.status != "Retired" }.map { Owner("vehicle", it.id, it.unit) } +
            model.repo.trailers().filter { it.status != "Retired" }.map { Owner("trailer", it.id, it.unit) } +
            model.repo.drivers().filter { it.status == "Active" }.map { Owner("driver", it.id, it.name) }
    }
    var kind by remember { mutableStateOf("vehicle") }
    var owner by remember { mutableStateOf<Owner?>(null) }
    var adding by remember { mutableStateOf<VaultDoc?>(null) }
    var refresh by remember { mutableStateOf(0) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("vehicle" to "Trucks", "trailer" to "Trailers", "driver" to "Drivers").forEach { (k, t) ->
                FilterChip(kind == k, { kind = k; owner = null }, label = { Text(t) })
            }
        }
        ErrorText(owners.error)
        val list = owners.data.orEmpty().filter { it.type == kind }
        Dropdown("Owner", list, owner, { it.name }, { owner = it }, Modifier.fillMaxWidth())
        val o = owner ?: run { Text("Choose who the documents belong to.", color = Palette.muted); return@Column }
        val docs = rememberLoad(model, "vault-${o.type}-${o.id}-$refresh") { model.repo.vaultList(o.type, o.id) }
        ErrorText(docs.error)
        docs.data.orEmpty().forEach { doc ->
            Panel {
                Row {
                    Column(Modifier.weight(1f)) {
                        Text(doc.label + if (!doc.required) " (if needed)" else "", fontWeight = FontWeight.SemiBold)
                        Text(if (doc.number.isBlank()) "Not in the vault" else
                            "${doc.number} · v${doc.version}" + if (doc.expiry.isNotBlank()) " · expires ${doc.expiry}" else "",
                            color = Palette.muted, fontSize = 13.sp)
                    }
                    val left = doc.daysLeft
                    Text(when {
                        doc.number.isBlank() -> if (doc.required) "MISSING" else ""
                        left == null -> "VALID"
                        left < 0 -> "EXPIRED"
                        left <= 30 -> "$left d"
                        else -> "VALID"
                    }, color = when {
                        doc.number.isBlank() && doc.required -> Palette.bad
                        left != null && left < 0 -> Palette.bad
                        left != null && left <= 30 -> Palette.warn
                        else -> Palette.ok
                    }, fontWeight = FontWeight.Bold)
                }
                OutlinedButton(onClick = { adding = doc }, modifier = Modifier.fillMaxWidth()) {
                    Text(if (doc.number.isBlank()) "Scan and add" else "Scan renewal")
                }
            }
        }
        adding?.let { doc -> VaultScanDialog(model, o.type, o.id, doc) { saved -> adding = null; if (saved) refresh++ } }
    }
}

@Composable
private fun VaultScanDialog(model: AppModel, ownerType: String, ownerId: Int, doc: VaultDoc, onClose: (Boolean) -> Unit) {
    var file by remember { mutableStateOf<PickedFile?>(null) }
    var number by remember { mutableStateOf("") }
    var issue by remember { mutableStateOf("") }
    var expiry by remember { mutableStateOf("") }
    var hint by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val expires = doc.code !in NO_EXPIRY
    val scan = rememberDocScanner { r ->
        if (r != null) {
            file = r.file
            val s = suggest(r.text)
            if (number.isBlank()) s.numbers.firstOrNull()?.let { number = it }
            if (expires && expiry.isBlank()) s.expiry?.let { expiry = it }
            if (issue.isBlank()) s.issue?.let { issue = it }
            hint = if (s.numbers.isEmpty() && s.expiry == null) "No number or date recognised: type them in."
                   else "Filled in from the scan: check them against the document."
        }
    }
    val date = Regex("""\d{4}-\d{2}-\d{2}""")
    AlertDialog(
        onDismissRequest = { if (!busy) onClose(false) }, containerColor = Palette.panel,
        title = { Text(VAULT_TYPES[ownerType]?.firstOrNull { it.first == doc.code }?.second ?: doc.label) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = scan, modifier = Modifier.fillMaxWidth()) { Text(if (file == null) "Scan the document" else "Scan again") }
                if (file != null) Text("Scan ready (${file!!.bytes.size / 1024} KB)", color = Palette.ok, fontSize = 13.sp)
                if (hint.isNotBlank()) Text(hint, color = Palette.warn, fontSize = 13.sp)
                OutlinedTextField(number, { number = it.uppercase() }, label = { Text("Number on the document *") },
                    singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(issue, { issue = it }, label = { Text("Issue date (YYYY-MM-DD)") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth(), isError = issue.isNotBlank() && !date.matches(issue))
                if (expires) OutlinedTextField(expiry, { expiry = it }, label = { Text("Expiry date (YYYY-MM-DD) *") },
                    singleLine = true, modifier = Modifier.fillMaxWidth(), isError = expiry.isNotBlank() && !date.matches(expiry))
                if (doc.number.isNotBlank()) Text("Saving archives version ${doc.version} (${doc.number}).",
                    color = Palette.muted, fontSize = 12.sp)
                ErrorText(error)
            }
        },
        confirmButton = {
            Button(enabled = !busy && file != null && number.isNotBlank() && (!expires || date.matches(expiry)) &&
                (issue.isBlank() || date.matches(issue)), onClick = {
                val f = file ?: return@Button
                busy = true
                model.run({ busy = false }) {
                    try {
                        model.repo.addVaultVersion(ownerType, ownerId, doc.code, number.trim(), issue.trim(),
                            if (expires) expiry.trim() else "", f.bytes, f.filename, true)
                        model.message("${doc.label} saved")
                        onClose(true)
                    } catch (e: com.fleetmanagerpro.office.data.ApiException) {
                        error = e.message
                    }
                }
            }) { Text(if (busy) "Saving..." else "Save") }
        },
        dismissButton = { TextButton(onClick = { onClose(false) }, enabled = !busy) { Text("Cancel") } },
    )
}
