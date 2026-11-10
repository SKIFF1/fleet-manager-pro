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

@Composable
fun ServerFields(model: AppModel) {
    var url by remember { mutableStateOf(model.api.url) }
    var key by remember { mutableStateOf(model.api.anonKey) }
    Panel(title = "Server") {
        Text("Supabase project URL and anon (publishable) key, as entered in the Windows app under " +
            "Settings > Mobile app.", color = Palette.muted, fontSize = 13.sp)
        OutlinedTextField(url, { url = it; model.api.url = it }, label = { Text("Project URL") }, singleLine = true,
            placeholder = { Text("https://xxxx.supabase.co") }, modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(key, { key = it; model.api.anonKey = it }, label = { Text("Anon key") }, singleLine = true,
            modifier = Modifier.fillMaxWidth(), visualTransformation = PasswordVisualTransformation())
    }
}

@Composable
fun LoginScreen(model: AppModel) {
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var creating by remember { mutableStateOf(false) }
    var showServer by remember { mutableStateOf(!model.api.configured) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    FormPage {
        Brand("Office app · sign in with your Supabase account")
        if (showServer) ServerFields(model)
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
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton(onClick = { creating = !creating; error = null }) {
                    Text(if (creating) "I have an account" else "Request an account")
                }
                TextButton(onClick = { showServer = !showServer }) { Text("Server settings") }
            }
        }
        Text("New accounts need office access granted by an administrator in the Windows app.",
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
        Panel(title = "Text size") {
            Text("Applies on top of the phone's own font size.", color = Palette.muted, fontSize = 13.sp)
            Slider(value = model.textScale, onValueChange = model::updateTextScale, valueRange = 0.85f..1.4f, steps = 10)
            Text("Sample text at ${(model.textScale * 100).toInt()}%")
        }
        ServerFields(model)
    }
}
