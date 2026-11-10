package com.fleetmanagerpro.office.ui

import android.app.Application
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.AccountBox
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.ShoppingCart
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.fleetmanagerpro.office.data.ApiException
import com.fleetmanagerpro.office.data.Repo
import com.fleetmanagerpro.office.data.Session
import com.fleetmanagerpro.office.data.Supabase
import kotlinx.coroutines.launch
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.delay

enum class Tab(val label: String, val icon: ImageVector) {
    Home("Home", Icons.Filled.Home),
    Dispatches("Dispatch", Icons.AutoMirrored.Filled.List),
    Fleet("Fleet", Icons.Filled.LocationOn),
    Fuel("Fuel", Icons.Filled.ShoppingCart),
    Documents("Docs", Icons.Filled.AccountBox),
}

/** App-wide state: connection, signed-in account, text size, current tab, messages. */
class AppModel(app: Application) : AndroidViewModel(app) {
    val api = Supabase(app)
    val repo = Repo(api)
    private val prefs = app.getSharedPreferences("fleet_manager", 0)

    var session by mutableStateOf(api.session)
    var tab by mutableStateOf(Tab.Home)
    var settingsOpen by mutableStateOf(false)
    var company by mutableStateOf("")
    var textScale by mutableFloatStateOf(prefs.getFloat("text_scale", 1f))
        private set
    val snackbar = SnackbarHostState()
    var version by mutableStateOf(0)  // bump to make screens reload after a change
        private set

    var lastSync by mutableStateOf("")

    fun changed() { version++ }

    /** Called by screens after a successful load from the server. */
    fun synced() {
        lastSync = java.text.SimpleDateFormat("HH:mm", java.util.Locale.US).format(java.util.Date())
    }

    /** Switched to another server: its sessions and data are separate, so start from the sign-in screen. */
    fun connected(info: com.fleetmanagerpro.office.data.ServerInfo) {
        session = null
        company = info.company
        settingsOpen = false
        lastSync = ""
        tab = Tab.Home
        changed()
    }

    fun updateTextScale(v: Float) {
        textScale = v
        prefs.edit().putFloat("text_scale", v).apply()
    }

    fun message(text: String) = viewModelScope.launch { snackbar.showSnackbar(text) }

    /** Run [block]; show any server error as a message; sign out when the session has ended. */
    fun run(onDone: () -> Unit = {}, block: suspend () -> Unit) = viewModelScope.launch {
        try {
            block()
            onDone()
        } catch (e: ApiException) {
            if (e.code == 401) session = null
            snackbar.showSnackbar(e.message ?: "Something went wrong")
        }
    }

    fun signedIn(s: Session) {
        session = s
        if (s.isOffice) run { company = repo.companyName() }
    }

    fun signOut() {
        api.signOut()
        session = null
        settingsOpen = false
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FleetApp(model: AppModel) {
    FleetTheme(model.textScale) {
        Surface(Modifier.fillMaxSize(), color = Palette.bg) {
            val s = model.session
            when {
                s == null || !model.api.configured -> LoginScreen(model)
                !s.isOffice -> WaitingForAccess(model)
                model.settingsOpen -> SettingsScreen(model)
                else -> MainShell(model)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun MainShell(model: AppModel) {
    LaunchedEffect(model.session) { if (model.company.isBlank()) model.run { model.company = model.repo.companyName() } }
    var refreshing by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) {  // keep pulling new transactions while the app is open
        while (true) {
            delay(60_000)
            model.changed()
        }
    }
    BackHandler(enabled = model.tab != Tab.Home) { model.tab = Tab.Home }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= 600.dp   // tablets / landscape: side rail instead of a bottom bar
        Scaffold(
            containerColor = Palette.bg,
            snackbarHost = { SnackbarHost(model.snackbar) },
            topBar = {
                TopAppBar(
                    title = {
                        Column {
                            Text(model.tab.label.let { if (it == "Docs") "Documents" else if (it == "Dispatch") "Dispatches" else it },
                                fontWeight = FontWeight.Bold)
                            Text(listOf(model.company, if (model.lastSync.isNotBlank()) "synced ${model.lastSync}" else "")
                                .filter { it.isNotBlank() }.joinToString(" · "), fontSize = 12.sp, color = Palette.muted)
                        }
                    },
                    actions = {
                        IconButton(onClick = { model.settingsOpen = true }) { Icon(Icons.Filled.Settings, "Settings") }
                    },
                    colors = TopAppBarDefaults.topAppBarColors(containerColor = Palette.bg),
                )
            },
            bottomBar = {
                if (!wide) NavigationBar(containerColor = Palette.surface) {
                    Tab.entries.forEach { t ->
                        NavigationBarItem(selected = model.tab == t, onClick = { model.tab = t },
                            icon = { Icon(t.icon, t.label) }, label = { Text(t.label, maxLines = 1) })
                    }
                }
            },
        ) { pad ->
            Row(Modifier.padding(pad).fillMaxSize()) {
                if (wide) NavigationRail(containerColor = Palette.surface) {
                    Tab.entries.forEach { t ->
                        NavigationRailItem(selected = model.tab == t, onClick = { model.tab = t },
                            icon = { Icon(t.icon, t.label) }, label = { Text(t.label) })
                    }
                }
                // pull down on any list to fetch the latest transactions from the shared database
                PullToRefreshBox(
                    isRefreshing = refreshing,
                    onRefresh = {
                        scope.launch {
                            refreshing = true
                            model.changed()
                            delay(900)
                            refreshing = false
                        }
                    },
                    modifier = Modifier.weight(1f).fillMaxSize(),
                ) {
                    when (model.tab) {
                        Tab.Home -> HomeScreen(model)
                        Tab.Dispatches -> DispatchesScreen(model)
                        Tab.Fleet -> FleetScreen(model)
                        Tab.Fuel -> FuelScreen(model)
                        Tab.Documents -> DocumentsScreen(model)
                    }
                }
            }
        }
    }
}

/** Generic "load this list" helper for screens: reloads when [key] or the app version changes. */
@Composable
fun <T> rememberLoad(model: AppModel, key: Any?, load: suspend () -> T): LoadState<T> {
    val state = remember(key) { LoadState<T>() }
    LaunchedEffect(key, model.version) {
        state.loading = true
        try {
            state.data = load()
            state.error = null
            model.synced()
        } catch (e: ApiException) {
            state.error = e.message
            if (e.code == 401) model.session = null
        } finally {
            state.loading = false
        }
    }
    return state
}

class LoadState<T> {
    var data by mutableStateOf<T?>(null)
    var error by mutableStateOf<String?>(null)
    var loading by mutableStateOf(true)
}
