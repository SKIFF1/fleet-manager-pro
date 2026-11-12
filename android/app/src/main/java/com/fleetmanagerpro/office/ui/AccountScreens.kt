package com.fleetmanagerpro.office.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fleetmanagerpro.office.data.ApiException
import com.fleetmanagerpro.office.data.Pairing
import com.fleetmanagerpro.office.data.ServerInfo
import kotlinx.coroutines.launch

/** Centered column that never gets wider than a comfortable form on tablets, and scrolls on small phones. */
@Composable
private fun FormPage(content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize().safeDrawingPadding().imePadding(), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) { content() }
    }
}

@Composable
private fun Brand(sub: String) {
    Text("◆  Fleet Manager", fontSize = 24.sp, fontWeight = FontWeight.Bold)
    Text(sub, color = Palette.muted)
}

private fun host(url: String) = url.removePrefix("https://").removePrefix("http://")

/**
 * Connect the app to the company's database: scan the QR code shown by the Windows app, paste its text code,
 * or type the server details. The server is tested before switching, and switching always signs out.
 */
@Composable
fun ConnectPanel(model: AppModel, onConnected: () -> Unit) {
    var code by remember { mutableStateOf("") }
    var manual by remember { mutableStateOf(false) }
    var url by remember { mutableStateOf(model.api.url) }
    var key by remember { mutableStateOf(model.api.anonKey) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun connect(info: ServerInfo) {
        busy = true
        error = null
        scope.launch {
            try {
                val ok = model.api.test(info)
                model.api.connect(info)
                model.connected(info)
                model.message(ok)
                onConnected()
            } catch (e: ApiException) {
                error = e.message
            } finally {
                busy = false
            }
        }
    }

    val scan = rememberQrScanner { text ->
        if (text == null) error = "No QR code found in the photo. Fill the screen with the code and try again."
        else try {
            connect(Pairing.parse(text))
        } catch (e: ApiException) {
            error = e.message
        }
    }

    Panel(title = "Connect to your company") {
        Text("On the office computer open Fleet Manager > Settings > Mobile app > Connect a phone.",
            color = Palette.muted, fontSize = 13.sp)
        Button(onClick = scan, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("Scan QR code") }
        OutlinedTextField(code, { code = it; error = null }, label = { Text("Or paste the connection code") },
            placeholder = { Text("FMP1:...") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedButton(
            enabled = !busy && code.isNotBlank(), modifier = Modifier.fillMaxWidth(),
            onClick = {
                try {
                    connect(Pairing.parse(code))
                } catch (e: ApiException) {
                    error = e.message
                }
            },
        ) { Text(if (busy) "Testing the connection..." else "Connect with code") }
        TextButton(onClick = { manual = !manual }) { Text(if (manual) "Hide server details" else "Enter server details instead") }
        if (manual) {
            OutlinedTextField(url, { url = it }, label = { Text("Supabase project URL") }, singleLine = true,
                placeholder = { Text("https://xxxx.supabase.co") }, modifier = Modifier.fillMaxWidth(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
            OutlinedTextField(key, { key = it }, label = { Text("Anon (public) key") }, singleLine = true,
                modifier = Modifier.fillMaxWidth(), visualTransformation = PasswordVisualTransformation())
            OutlinedButton(enabled = !busy && url.isNotBlank() && key.isNotBlank(), modifier = Modifier.fillMaxWidth(),
                onClick = { connect(ServerInfo(url.trim(), key.trim(), "")) }) { Text("Test and connect") }
        }
        ErrorText(error)
    }
}

@Composable
private fun ServerLine(model: AppModel, onChange: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(model.api.company.ifBlank { "Server" }, fontWeight = FontWeight.SemiBold)
            Text(host(model.api.url), color = Palette.muted, fontSize = 12.sp)
        }
        TextButton(onClick = onChange) { Text("Change") }
    }
}

@Composable
fun LoginScreen(model: AppModel) {
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var creating by remember { mutableStateOf(false) }
    var changingServer by remember { mutableStateOf(!model.api.configured) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    FormPage {
        Brand("Office app")
        if (changingServer || !model.api.configured) {
            ConnectPanel(model) { changingServer = false }
            if (model.api.configured) TextButton(onClick = { changingServer = false }) { Text("Keep the current server") }
            return@FormPage
        }
        Panel { ServerLine(model) { changingServer = true } }
        Panel(title = if (creating) "Request an account" else "Sign in") {
            if (creating) OutlinedTextField(name, { name = it }, label = { Text("Full name") }, singleLine = true,
                modifier = Modifier.fillMaxWidth())
            OutlinedTextField(email, { email = it }, label = { Text("Email") }, singleLine = true,
                modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
            OutlinedTextField(password, { password = it }, label = { Text("Password") }, singleLine = true,
                modifier = Modifier.fillMaxWidth(), visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
            ErrorText(error)
            Button(
                enabled = !busy && email.isNotBlank() && password.length >= 6 && (!creating || name.isNotBlank()),
                modifier = Modifier.fillMaxWidth(),
                onClick = {
                    busy = true
                    error = null
                    scope.launch {
                        try {
                            if (creating) {
                                val s = model.api.signUp(email, password, name)
                                if (s == null) error = "Check your email to confirm the account, then sign in."
                                else model.signedIn(s)
                            } else model.signedIn(model.api.signIn(email, password))
                        } catch (e: ApiException) {
                            error = e.message
                        } finally {
                            busy = false
                        }
                    }
                },
            ) { Text(if (busy) "Please wait..." else if (creating) "Create account" else "Sign in") }
            TextButton(onClick = { creating = !creating; error = null }) {
                Text(if (creating) "I have an account" else "Request an account")
            }
        }
        Text("New accounts need office access, granted by an administrator in the Windows app.",
            color = Palette.muted, fontSize = 12.sp)
    }
}

@Composable
fun WaitingForAccess(model: AppModel) {
    val s = model.session ?: return
    FormPage {
        Brand("Signed in as ${s.email}")
        Panel(title = "Waiting for office access") {
            Text("Your account works, but it has not been given office access yet. Ask an administrator to open the " +
                "Windows app, go to Settings > Mobile app > Android accounts, select your email and press " +
                "'Grant office access'. Then tap Check again.", color = Palette.muted)
            Button(onClick = { model.run { model.api.reloadSession()?.let(model::signedIn) } },
                modifier = Modifier.fillMaxWidth()) { Text("Check again") }
            OutlinedButton(onClick = model::signOut, modifier = Modifier.fillMaxWidth()) { Text("Sign out") }
        }
    }
}

@Composable
fun SettingsScreen(model: AppModel) {
    val s = model.session
    var changingServer by remember { mutableStateOf(false) }
    FormPage {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Settings", fontSize = 22.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
            TextButton(onClick = { model.settingsOpen = false }) { Text("Done") }
        }
        Panel(title = "Account") {
            KeyValue("Signed in as", s?.name?.ifBlank { s.email } ?: "")
            KeyValue("Email", s?.email ?: "")
            KeyValue("Access", s?.role?.replaceFirstChar { it.uppercase() } ?: "")
            OutlinedButton(onClick = model::signOut, modifier = Modifier.fillMaxWidth()) { Text("Sign out") }
        }
        Panel(title = "Server") {
            ServerLine(model) { changingServer = true }
            Text("Last synced ${model.lastSync.ifBlank { "-" }} · lists refresh every minute; pull down to refresh now.",
                color = Palette.muted, fontSize = 12.sp)
        }
        if (changingServer) {
            Text("Connecting to another server signs you out.", color = Palette.warn, fontSize = 13.sp)
            ConnectPanel(model) { changingServer = false }
        }
        Panel(title = "About & updates") {
            KeyValue("Version", com.fleetmanagerpro.office.BuildConfig.VERSION_NAME)
            KeyValue("Developed by", "Regards Pvt Ltd")
            KeyValue("Developer", "Stanley Mutocho")
            Text("New versions download automatically; you only confirm the install.",
                color = Palette.muted, fontSize = 13.sp)
            if (model.updateStatus.isNotBlank()) Text(model.updateStatus, fontSize = 13.sp)
            val ctx = androidx.compose.ui.platform.LocalContext.current
            val ready = model.updateFile
            if (ready != null) {
                Button(onClick = { installUpdate(model, ctx, ready) }, modifier = Modifier.fillMaxWidth()) {
                    Text("Install version ${model.update?.version ?: ""}")
                }
            } else {
                OutlinedButton(onClick = { model.checkUpdates(manual = true) }, modifier = Modifier.fillMaxWidth()) {
                    Text("Check for updates")
                }
            }
        }
        Panel(title = "Text size") {
            Text("Applies on top of the phone's own font size.", color = Palette.muted, fontSize = 13.sp)
            Slider(value = model.textScale, onValueChange = model::updateTextScale, valueRange = 0.85f..1.4f, steps = 10)
            Text("Sample text at ${(model.textScale * 100).toInt()}%")
        }
    }
}
