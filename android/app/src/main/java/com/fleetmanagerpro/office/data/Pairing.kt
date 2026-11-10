package com.fleetmanagerpro.office.data

import org.json.JSONObject
import java.util.Base64

/** Server details carried by the Windows app's "Connect a phone" QR / text code. */
data class ServerInfo(val url: String, val anonKey: String, val company: String)

object Pairing {
    private const val PREFIX = "FMP1:"

    /** Parse "FMP1:<base64url JSON>" (same format as fleet_manager/pairing.py). */
    fun parse(code: String): ServerInfo {
        val c = code.trim()
        if (!c.startsWith(PREFIX)) throw ApiException("This is not a Fleet Manager connection code.")
        return try {
            val body = c.removePrefix(PREFIX)
            val json = JSONObject(String(Base64.getUrlDecoder().decode(body.padEnd((body.length + 3) / 4 * 4, '='))))
            ServerInfo(json.getString("u").trimEnd('/'), json.getString("k"), json.optString("n"))
        } catch (e: Exception) {
            throw ApiException("The connection code is damaged. Copy or scan it again.")
        }
    }
}
