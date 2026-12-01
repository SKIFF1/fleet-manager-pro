package com.fleetmanagerpro.office.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.documentscanner.GmsDocumentScannerOptions
import com.google.mlkit.vision.documentscanner.GmsDocumentScanning
import com.google.mlkit.vision.documentscanner.GmsDocumentScanningResult
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.security.MessageDigest
import java.time.LocalDate
import kotlin.coroutines.resume

/** A scanned page (straightened and cleaned by Google's scanner) and the text read from it on the phone. */
class ScanResult(val file: PickedFile, val text: String)

/** Suggestions from the text: the user confirms them before saving (same rules as scanner.suggest on Windows). */
class Suggestions(val numbers: List<String>, val expiry: String?, val issue: String?)

private fun Context.activity(): Activity? {
    var c: Context = this
    while (c is ContextWrapper) {
        if (c is Activity) return c
        c = c.baseContext
    }
    return null
}

private suspend fun recognize(context: Context, uri: Uri): String = suspendCancellableCoroutine { cont ->
    val recognizer = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
    recognizer.process(InputImage.fromFilePath(context, uri))
        .addOnSuccessListener { cont.resume(it.text) }
        .addOnFailureListener { cont.resume("") }
}

/** Opens Google's document scanner (one page, gallery import allowed); returns the cleaned JPEG and its text. */
@Composable
fun rememberDocScanner(onResult: (ScanResult?) -> Unit): () -> Unit {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { res ->
        val uri = if (res.resultCode == Activity.RESULT_OK)
            GmsDocumentScanningResult.fromActivityResultIntent(res.data)?.pages?.firstOrNull()?.imageUri else null
        if (uri == null) {
            onResult(null)
            return@rememberLauncherForActivityResult
        }
        scope.launch {
            val bytes = withContext(Dispatchers.IO) { context.contentResolver.openInputStream(uri)?.use { it.readBytes() } }
            val text = try { recognize(context, uri) } catch (e: Exception) { "" }
            onResult(bytes?.let { ScanResult(PickedFile(it, "scan_${System.currentTimeMillis()}.jpg", "image/jpeg"), text) })
        }
    }
    return {
        val activity = context.activity()
        if (activity == null) onResult(null)
        else {
            val options = GmsDocumentScannerOptions.Builder()
                .setGalleryImportAllowed(true).setPageLimit(1)
                .setResultFormats(GmsDocumentScannerOptions.RESULT_FORMAT_JPEG)
                .setScannerMode(GmsDocumentScannerOptions.SCANNER_MODE_FULL).build()
            GmsDocumentScanning.getClient(options).getStartScanIntent(activity)
                .addOnSuccessListener { sender -> launcher.launch(IntentSenderRequest.Builder(sender).build()) }
                .addOnFailureListener {
                    Toast.makeText(context, "The document scanner needs Google Play services: ${it.message}",
                        Toast.LENGTH_LONG).show()
                    onResult(null)
                }
        }
    }
}

fun sha256(bytes: ByteArray): String =
    MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

private val MONTHS: Map<String, Int> = listOf(
    listOf("jan", "january", "janv", "janvier"), listOf("feb", "february", "fev", "fév", "fevrier", "février"),
    listOf("mar", "march", "mars"), listOf("apr", "april", "avr", "avril"), listOf("may", "mai"),
    listOf("jun", "june", "juin"), listOf("jul", "july", "juil", "juillet"), listOf("aug", "august", "aou", "aout", "août"),
    listOf("sep", "sept", "september", "septembre"), listOf("oct", "october", "octobre"),
    listOf("nov", "november", "novembre"), listOf("dec", "december", "déc", "decembre", "décembre"),
).flatMapIndexed { i, names -> names.map { it to i + 1 } }.toMap()
private val NUM_DATE = Regex("""\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b|\b(\d{4})[./-](\d{1,2})[./-](\d{1,2})\b""")
private val WORD_DATE = Regex("""\b(\d{1,2})(?:er)?\s+([A-Za-zéûÉÛ]{3,10})\.?\s+(\d{4})\b""")
private val NUMBER = Regex("""\b(?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{4,24}\b""")
private val EXPIRY_WORDS = listOf("expir", "valid", "valable", "until", "jusqu", "échéance", "echeance")
private val ISSUE_WORDS = listOf("issued", "délivr", "deliv", "émis", "emis", "date of issue")

private fun iso(y: Int, m: Int, d: Int): String? = try { LocalDate.of(y, m, d).toString() } catch (e: Exception) { null }

fun suggest(text: String): Suggestions {
    val found = mutableListOf<Pair<String, String>>()
    text.lines().forEach { line ->
        NUM_DATE.findAll(line).forEach { m ->
            val g = m.groupValues
            (if (g[1].isNotEmpty()) iso(g[3].toInt(), g[2].toInt(), g[1].toInt())
             else iso(g[4].toInt(), g[5].toInt(), g[6].toInt()))?.let { found += it to line }
        }
        WORD_DATE.findAll(line).forEach { m ->
            MONTHS[m.groupValues[2].lowercase().trimEnd('.')]?.let { month ->
                iso(m.groupValues[3].toInt(), month, m.groupValues[1].toInt())?.let { found += it to line }
            }
        }
    }
    val numbers = NUMBER.findAll(text.uppercase()).map { it.value.trim('-', '/') }
        .filter { tok -> tok.count { it.isDigit() } >= 3 && !NUM_DATE.matches(tok) }.distinct().take(8).toList()
    val dates = found.map { it.first }.distinct().sorted()
    val expiry = found.firstOrNull { (_, l) -> EXPIRY_WORDS.any { l.lowercase().contains(it) } }?.first ?: dates.lastOrNull()
    val issue = found.firstOrNull { (_, l) -> ISSUE_WORDS.any { l.lowercase().contains(it) } }?.first
        ?: if (dates.size > 1) dates.first() else null
    return Suggestions(numbers, expiry, issue.takeIf { it != expiry })
}
