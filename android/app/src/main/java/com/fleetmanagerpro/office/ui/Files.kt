package com.fleetmanagerpro.office.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.FileProvider
import java.io.ByteArrayOutputStream
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** A picked or photographed file ready for upload. */
class PickedFile(val bytes: ByteArray, val filename: String, val mime: String)

class FilePicker(val takePhoto: () -> Unit, val pickFile: () -> Unit)

/** Camera (full-resolution photo, downscaled to ~1600 px JPEG) or any file from the phone. */
@Composable
fun rememberFilePicker(onPicked: (PickedFile) -> Unit): FilePicker {
    val context = LocalContext.current
    var pending by remember { mutableStateOf<Uri?>(null) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val uri = pending
        if (ok && uri != null) readPhoto(context, uri)?.let(onPicked)
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) readFile(context, uri)?.let(onPicked)
    }
    return remember {
        FilePicker(
            takePhoto = {
                val dir = File(context.cacheDir, "captures").apply { mkdirs() }
                val file = File(dir, "photo_${System.currentTimeMillis()}.jpg")
                val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
                pending = uri
                try {
                    camera.launch(uri)
                } catch (e: ActivityNotFoundException) {
                    Toast.makeText(context, "No camera app found", Toast.LENGTH_LONG).show()
                }
            },
            pickFile = { picker.launch("*/*") },
        )
    }
}

private fun readPhoto(context: Context, uri: Uri): PickedFile? {
    val raw = context.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return null
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(raw, 0, raw.size, bounds)
    var sample = 1
    while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= 1600) sample *= 2
    val bmp = BitmapFactory.decodeByteArray(raw, 0, raw.size, BitmapFactory.Options().apply { inSampleSize = sample })
        ?: return PickedFile(raw, "photo.jpg", "image/jpeg")
    val out = ByteArrayOutputStream()
    bmp.compress(Bitmap.CompressFormat.JPEG, 85, out)
    val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
    return PickedFile(out.toByteArray(), "photo_$stamp.jpg", "image/jpeg")
}

private fun readFile(context: Context, uri: Uri): PickedFile? {
    val cr = context.contentResolver
    var name = "file"
    cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
        if (c.moveToFirst()) name = c.getString(0) ?: name
    }
    val bytes = cr.openInputStream(uri)?.use { it.readBytes() } ?: return null
    if (bytes.size > 15 * 1024 * 1024) {
        Toast.makeText(context, "Files must be under 15 MB", Toast.LENGTH_LONG).show()
        return null
    }
    return PickedFile(bytes, name, cr.getType(uri) ?: "application/octet-stream")
}

/** Photograph a QR code and decode it (no live camera preview or Play Services needed). */
@Composable
fun rememberQrScanner(onText: (String?) -> Unit): () -> Unit {
    val context = LocalContext.current
    var pending by remember { mutableStateOf<Uri?>(null) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val uri = pending
        if (ok && uri != null) onText(decodeQr(context, uri))
    }
    return remember {
        {
            val dir = File(context.cacheDir, "captures").apply { mkdirs() }
            val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", File(dir, "qr.jpg"))
            pending = uri
            try {
                camera.launch(uri)
            } catch (e: ActivityNotFoundException) {
                Toast.makeText(context, "No camera app found. Paste the code instead.", Toast.LENGTH_LONG).show()
            }
        }
    }
}

private fun decodeQr(context: Context, uri: Uri): String? {
    val raw = context.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return null
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(raw, 0, raw.size, bounds)
    var sample = 1
    while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= 1400) sample *= 2
    val bmp = BitmapFactory.decodeByteArray(raw, 0, raw.size, BitmapFactory.Options().apply { inSampleSize = sample })
        ?: return null
    val px = IntArray(bmp.width * bmp.height)
    bmp.getPixels(px, 0, bmp.width, 0, 0, bmp.width, bmp.height)
    val source = com.google.zxing.RGBLuminanceSource(bmp.width, bmp.height, px)
    val hints = mapOf(
        com.google.zxing.DecodeHintType.TRY_HARDER to true,
        com.google.zxing.DecodeHintType.POSSIBLE_FORMATS to listOf(com.google.zxing.BarcodeFormat.QR_CODE),
    )
    for (binarizer in listOf(com.google.zxing.common.HybridBinarizer(source),
                             com.google.zxing.common.GlobalHistogramBinarizer(source))) {
        try {
            return com.google.zxing.qrcode.QRCodeReader().decode(com.google.zxing.BinaryBitmap(binarizer), hints).text
        } catch (e: Exception) {
            // try the next binarizer
        }
    }
    return null
}

/** Open a downloaded document with the phone's viewer (PDF, photos, Office...). */
fun openBytes(context: Context, bytes: ByteArray, filename: String, mime: String) {
    val dir = File(context.cacheDir, "opened").apply { mkdirs() }
    val file = File(dir, filename.replace(Regex("[^A-Za-z0-9._-]"), "_").ifBlank { "document" })
    file.writeBytes(bytes)
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
    val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime.ifBlank { "*/*" })
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    try {
        context.startActivity(Intent.createChooser(intent, filename))
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(context, "No app can open this file type", Toast.LENGTH_LONG).show()
    }
}
