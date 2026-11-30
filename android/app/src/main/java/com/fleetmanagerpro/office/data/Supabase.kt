package com.fleetmanagerpro.office.data

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.Base64

/** Error shown to the user as is (sign-in failed, no office access, server rule violated...). */
class ApiException(message: String, val code: Int = 0) : Exception(message)

data class Session(
    val accessToken: String,
    val refreshToken: String,
    val email: String,
    val name: String,
    val role: String,
) {
    val isOffice get() = role == "office" || role == "admin"
    val username get() = Supabase.username(email)
}

/**
 * Minimal Supabase client: Auth (password + refresh), the Data API on schema "fleet" (tables, views, RPC)
 * and Storage. Uses only HttpURLConnection and org.json, both part of Android.
 */
class Supabase(private val context: Context) {
    private val prefs = context.getSharedPreferences("fleet_manager", Context.MODE_PRIVATE)
    private val refreshLock = Mutex()

    val url: String get() = prefs.getString("url", "") ?: ""
    val anonKey: String get() = prefs.getString("anon_key", "") ?: ""
    val company: String get() = prefs.getString("company", "") ?: ""
    val configured get() = url.isNotBlank() && anonKey.isNotBlank()

    /**
     * Point the app at another server. Signing out is part of it: a session belongs to one server,
     * so keeping it would leave the app talking to the old database.
     */
    fun connect(server: ServerInfo) {
        val changed = server.url != url || server.anonKey != anonKey
        prefs.edit().putString("url", server.url.trim().trimEnd('/')).putString("anon_key", server.anonKey.trim())
            .putString("company", server.company).apply()
        if (changed) store(null)
    }

    /** Check a server before switching to it: reachable, a Supabase project, and the key accepted. */
    suspend fun test(server: ServerInfo): String = withContext(Dispatchers.IO) {
        val u = server.url.trim().trimEnd('/')
        if (!u.startsWith("https://") && !u.startsWith("http://"))
            throw ApiException("The address must start with https://")
        val conn = try {
            URL("$u/auth/v1/settings").openConnection() as HttpURLConnection
        } catch (e: Exception) {
            throw ApiException("Invalid server address.")
        }
        try {
            conn.connectTimeout = 10000
            conn.readTimeout = 15000
            conn.setRequestProperty("apikey", server.anonKey.trim())
            when (val code = conn.responseCode) {
                in 200..299 -> "Connected to ${server.company.ifBlank { u.removePrefix("https://") }}"
                401, 403 -> throw ApiException("The server rejected the key. Copy the anon key again from the Windows app.")
                404 -> throw ApiException("No Supabase project at this address. Check the project URL.")
                else -> throw ApiException("The server answered with an error (HTTP $code).")
            }
        } catch (e: IOException) {
            throw ApiException("Cannot reach $u. Check the address and the internet connection.")
        } finally {
            conn.disconnect()
        }
    }

    var session: Session? = loadSession()
        private set

    private fun loadSession(): Session? {
        val access = prefs.getString("access", null) ?: return null
        return sessionFromToken(access, prefs.getString("refresh", "") ?: "")
    }

    private fun store(s: Session?) {
        session = s
        prefs.edit().apply {
            if (s == null) remove("access").remove("refresh")
            else putString("access", s.accessToken).putString("refresh", s.refreshToken)
        }.apply()
    }

    private fun sessionFromToken(access: String, refresh: String): Session? = try {
        val part = access.split(".")[1]
        val claims = JSONObject(String(Base64.getUrlDecoder().decode(part.padEnd((part.length + 3) / 4 * 4, '='))))
        val meta = claims.optJSONObject("user_metadata") ?: JSONObject()
        val app = claims.optJSONObject("app_metadata") ?: JSONObject()
        Session(access, refresh, claims.optString("email"),
            app.optString("full_name").ifBlank { meta.optString("full_name") }, app.optString("role"))
    } catch (e: Exception) {
        null
    }

    // ── HTTP ──
    private class Reply(val code: Int, val body: String, val bytes: ByteArray)

    private suspend fun http(
        method: String, path: String, body: ByteArray? = null, contentType: String = "application/json",
        headers: Map<String, String> = emptyMap(), auth: Boolean = true,
    ): Reply = withContext(Dispatchers.IO) {
        if (!configured) throw ApiException("Enter the server address and key in Server settings.")
        val conn = try {
            URL(url + path).openConnection() as HttpURLConnection
        } catch (e: Exception) {
            throw ApiException("Invalid server address: $url")
        }
        try {
            conn.requestMethod = method  // GET / POST only: every write goes through a server function
            conn.connectTimeout = 15000
            conn.readTimeout = 30000
            conn.setRequestProperty("apikey", anonKey)
            conn.setRequestProperty("Accept", "application/json")
            val token = session?.accessToken
            if (auth && token != null) conn.setRequestProperty("Authorization", "Bearer $token")
            headers.forEach { (k, v) -> conn.setRequestProperty(k, v) }
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", contentType)
                conn.outputStream.use { it.write(body) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val bytes = stream?.use { it.readBytes() } ?: ByteArray(0)
            Reply(code, String(bytes), bytes)
        } catch (e: IOException) {
            throw ApiException("Cannot reach the server. Check the internet connection. (${e.message})")
        } finally {
            conn.disconnect()
        }
    }

    private fun errorText(r: Reply): String = try {
        val o = JSONObject(r.body)
        o.optString("message").ifBlank { o.optString("msg") }.ifBlank { o.optString("error_description") }
            .ifBlank { o.optString("error") }.ifBlank { "HTTP ${r.code}" }
    } catch (e: Exception) {
        r.body.take(200).ifBlank { "HTTP ${r.code}" }
    }

    /** Data API / Storage call with one automatic token refresh when the JWT has expired. */
    private suspend fun authed(
        method: String, path: String, body: ByteArray? = null, contentType: String = "application/json",
        headers: Map<String, String> = emptyMap(),
    ): Reply {
        var r = http(method, path, body, contentType, headers)
        if (r.code == 401 || (r.code == 400 && r.body.contains("exp", true) && r.body.contains("jwt", true))) {
            refresh()
            r = http(method, path, body, contentType, headers)
        }
        if (r.code == 401) {
            store(null)
            throw ApiException("Your session has ended. Please sign in again.", 401)
        }
        if (r.code !in 200..299) throw ApiException(errorText(r), r.code)
        return r
    }

    // ── Auth ──
    /** Username + password. Accounts are created by an administrator in the Windows app; phones never sign up. */
    suspend fun signIn(username: String, password: String): Session {
        val r = http("POST", "/auth/v1/token?grant_type=password",
            JSONObject().put("email", loginEmail(username)).put("password", password).toString().toByteArray(),
            auth = false)
        if (r.code !in 200..299) throw ApiException(
            if (r.code == 400) "Incorrect username or password." else errorText(r), r.code)
        return saveTokens(JSONObject(r.body))
    }

    private suspend fun refresh() = refreshLock.withLock {
        val rt = session?.refreshToken ?: throw ApiException("Please sign in again.", 401)
        val r = http("POST", "/auth/v1/token?grant_type=refresh_token",
            JSONObject().put("refresh_token", rt).toString().toByteArray(), auth = false)
        if (r.code !in 200..299) {
            store(null)
            throw ApiException("Your session has ended. Please sign in again.", 401)
        }
        saveTokens(JSONObject(r.body))
    }

    private fun saveTokens(o: JSONObject): Session {
        val s = sessionFromToken(o.getString("access_token"), o.optString("refresh_token"))
            ?: throw ApiException("The server returned an invalid session.")
        store(s)
        return s
    }

    /** Re-read the account (e.g. after an administrator granted office access). */
    suspend fun reloadSession(): Session? {
        if (session == null) return null
        refresh()
        return session
    }

    fun signOut() = store(null)

    // ── Data API (schema "fleet") ──
    private val profile = mapOf("Accept-Profile" to "fleet", "Content-Profile" to "fleet")

    suspend fun select(table: String, query: String = "select=*"): JSONArray =
        JSONArray(authed("GET", "/rest/v1/$table?$query", headers = profile).body.ifBlank { "[]" })

    suspend fun rpc(fn: String, args: JSONObject = JSONObject()): String =
        authed("POST", "/rest/v1/rpc/$fn", args.toString().toByteArray(), headers = profile).body

    // ── Storage ──
    suspend fun upload(bucket: String, path: String, bytes: ByteArray, mime: String) {
        authed("POST", "/storage/v1/object/$bucket/${path.split('/').joinToString("/") { enc(it) }}", bytes, mime,
            mapOf("x-upsert" to "false"))
    }

    suspend fun download(bucket: String, path: String): ByteArray =
        authed("GET", "/storage/v1/object/$bucket/${path.split('/').joinToString("/") { enc(it) }}").bytes

    companion object {
        /**
         * Supabase Auth needs an email address, so each username maps to one on a reserved domain that can never
         * receive mail. Must match USERNAME_DOMAIN in fleet_manager/android_access.py.
         */
        const val USERNAME_DOMAIN = "users.fleet.invalid"

        /** "tendai" -> "tendai@users.fleet.invalid"; a full email address (older accounts) is used as it is. */
        fun loginEmail(login: String): String = login.trim().lowercase().let { if ('@' in it) it else "$it@$USERNAME_DOMAIN" }

        fun username(email: String): String = email.removeSuffix("@$USERNAME_DOMAIN")

        fun enc(s: String): String = URLEncoder.encode(s, "UTF-8").replace("+", "%20")
    }
}
