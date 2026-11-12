package com.fleetmanagerpro.office.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.fleetmanagerpro.office.data.Dashboard

@Composable
fun HomeScreen(model: AppModel) {
    val state = rememberLoad(model, "home") { model.repo.dashboard() }
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ErrorText(state.error)
        val d: Dashboard = state.data ?: run { if (state.loading) Loading(); return@Column }
        AdaptiveGrid(
            listOf(
                { m -> StatCard("Planned", "${d.planned}", "${d.checksIncomplete} checklists incomplete", Palette.blue, m) },
                { m -> StatCard("In transit", "${d.inTransit}", "${fmt(d.tonnesOpen, 1)} t open", Palette.accent, m) },
                { m -> StatCard("Completed today", "${d.completedToday}", "trips closed", Palette.ok, m) },
                { m -> StatCard("Active vehicles", "${d.activeVehicles}", "${d.inWorkshop} in workshop", Palette.blue, m) },
                { m -> StatCard("Fuel without POP", "${d.fuelWithoutPop}", "receipts missing", Palette.bad, m) },
                { m -> StatCard("Documents expiring", "${d.docsExpiring}", "within 30 days", Palette.warn, m) },
            ),
        )
        Panel(title = "Quick actions") {
            Button(onClick = { model.tab = Tab.Dispatches; DispatchNav.newDispatch = true }, Modifier.padding(0.dp)) {
                Text("+  New dispatch")
            }
            OutlinedButton(onClick = { model.reportsOpen = true }) { Text("Reports") }
            OutlinedButton(onClick = { model.tab = Tab.Fuel; FuelNav.newFill = true }) { Text("Record a fuel fill") }
            OutlinedButton(onClick = { model.tab = Tab.Documents; DocNav.upload = true }) { Text("Upload a document") }
        }
    }
}
