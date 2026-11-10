package com.fleetmanagerpro.office.data

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import com.fleetmanagerpro.office.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

data class AppUpdate(val version: String, val versionCode: Int, val url: String, val sha256: String, val notes: String)

/**
 * Updates from the public releases repo (same `latest.json` the Windows app reads). The APK is downloaded in
 * the background and checked; Android then asks the user to confirm the install (it never installs silently
 * for apps outside the Play Store).
 */
class Updater(private val context: Context) {
    private val dir = File(context.cacheDir, "updates")

    suspend fun check(): AppUpdate? = withContext(Dispatchers.IO) {
        val json = JSONObject(String(get(MANIFEST_URL), Charsets.UTF_8))
        val a = json.optJSONObject("android") ?: return@withContext null
        val code = a.optInt("versionCode", 0)
        if (code <= BuildConfig.VERSION_CODE || a.optString("url").isBlank()) return@withContext null
        AppUpdate(json.optString("version"), code, a.getString("url"), a.optString("sha256").lowercase(),
            json.optString("notes"))
    }

    /** Download the APK (or reuse an earlier download) and verify its SHA-256. */
    suspend fun download(u: AppUpdate): File = withContext(Dispatchers.IO) {
        dir.mkdirs()
        val target = File(dir, "FleetManagerOffice-${u.version}.apk")
        if (target.exists() && (u.sha256.isBlank() || sha256(target) == u.sha256)) return@withContext target
        dir.listFiles()?.forEach { it.delete() }
        val part = File(dir, target.name + ".part")
        part.outputStream().use { out -> open(u.url).inputStream.use { it.copyTo(out) } }
        if (u.sha256.isNotBlank() && sha256(part) != u.sha256) {
            part.delete()
            throw ApiException("The downloaded update is damaged. Try again.")
        }
        part.renameTo(target)
        target
    }

    /** Android 8+: the user must allow this app to install apps once. */
    fun canInstall(): Boolean = context.packageManager.canRequestPackageInstalls()

    fun permissionIntent(): Intent =
        Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))

    fun installIntent(apk: File): Intent {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", apk)
        return Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    /** Remove downloads once they are installed. */
    fun cleanup() {
        dir.listFiles()?.forEach { f ->
            val v = f.name.removePrefix("FleetManagerOffice-").removeSuffix(".apk")
            if (f.name.endsWith(".part") || code(v) <= BuildConfig.VERSION_CODE) f.delete()
        }
    }

    private fun open(url: String): HttpURLConnection {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 20_000
        c.readTimeout = 60_000
        c.instanceFollowRedirects = true
        c.setRequestProperty("User-Agent", "FleetManagerOffice/${BuildConfig.VERSION_NAME}")
        c.setRequestProperty("Cache-Control", "no-cache")
        if (c.responseCode !in 200..299) throw ApiException("Update server answered ${c.responseCode}")
        return c
    }

    private fun get(url: String): ByteArray = open(url).inputStream.use { it.readBytes() }

    private fun sha256(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { input ->
            val buf = ByteArray(1 shl 16)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    companion object {
        const val MANIFEST_URL =
            "https://github.com/SKIFF1/fleet-manager-pro-releases/releases/latest/download/latest.json"

        fun code(version: String): Int = version.split(".").mapNotNull { it.toIntOrNull() }.let { p ->
            p.getOrElse(0) { 0 } * 10000 + p.getOrElse(1) { 0 } * 100 + p.getOrElse(2) { 0 }
        }
    }
}
