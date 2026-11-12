package com.fleetmanagerpro.office.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.fleetmanagerpro.office.data.today
import java.time.LocalDate

/** Reports the server computes (same rules as the Windows app): key, chip label, title. */
private val REPORTS = listOf(
    Triple("fleet", "Summary", "Fleet summary"),
    Triple("trucks", "Trucks", "Truck analysis"),
    Triple("months", "Months", "Monthly summary"),
    Triple("drivers", "Drivers", "Driver behaviour"),
    Triple("trips", "Trips", "Driver behaviour per trip"),
)

/** Period presets: label to (start, end). */
private fun periods(): List<Pair<String, Pair<String, String>>> {
    val t = LocalDate.parse(today())
    val month = t.withDayOfMonth(1)
    return listOf(
        "30 days" to (t.minusDays(30).toString() to t.toString()),
        "This month" to (month.toString() to t.toString()),
        "Last month" to (month.minusMonths(1).toString() to month.minusDays(1).toString()),
        "3 months" to (month.minusMonths(2).toString() to t.toString()),
        "6 months" to (month.minusMonths(5).toString() to t.toString()),
        "This year" to (t.withDayOfYear(1).toString() to t.toString()),
    )
}

private fun show(v: Any?): String = when (v) {
    null -> "-"
    is Int, is Long -> "%,d".format(v)
    is Double -> if (v == Math.floor(v) && kotlin.math.abs(v) < 1e12) "%,.0f".format(v) else "%,.2f".format(v)
    is Number -> v.toString()
    else -> v.toString()
}

private fun tone(v: Any?): Color? = when (v) {
    "Good", "Delivered" -> Palette.ok
    "Watch", "Partial" -> Palette.warn
    "Poor", "Failed" -> Palette.bad
    else -> null
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ReportsScreen(model: AppModel) {
    BackHandler { model.reportsOpen = false }
    var report by remember { mutableStateOf(REPORTS[0]) }
    val presets = remember { periods() }
    var period by remember { mutableStateOf(presets[0]) }
    val state = rememberLoad(model, "report-${report.first}-${period.first}") {
        model.repo.report(report.first, period.second.first, period.second.second)
    }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { model.reportsOpen = false }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
            Column(Modifier.weight(1f)) {
                Text(report.third, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                Text("${period.second.first} to ${period.second.second} · ${model.company}", color = Palette.muted,
                    fontSize = 13.sp)
            }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            REPORTS.forEach { r -> FilterChip(report == r, { report = r }, label = { Text(r.second) }) }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            presets.forEach { p -> FilterChip(period == p, { period = p }, label = { Text(p.first) }) }
        }
        ErrorText(state.error)
        val data = state.data ?: run { if (state.loading) Loading(); return@Column }
        if (data.rows.isEmpty()) {
            Empty("No data for this period.")
            return@Column
        }
        if (report.first == "fleet") {  // two columns of figures
            LazyVerticalGrid(GridCells.Adaptive(160.dp), Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                itemsIndexed(data.rows) { _, row ->
                    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(Palette.surface)
                        .border(1.dp, Palette.border, RoundedCornerShape(12.dp)).padding(12.dp)) {
                        Text(show(row[0]), color = Palette.muted, fontSize = 12.sp)
                        Text(show(row.getOrNull(1)), fontSize = 20.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
            return@Column
        }
        // one card per row: the first column (and the trip ref) as the title, the rest as label / value pairs
        val titleCols = if (report.first == "trips") 2 else 1
        LazyVerticalGrid(GridCells.Adaptive(320.dp), Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            itemsIndexed(data.rows) { _, row ->
                Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(Palette.surface)
                    .border(1.dp, Palette.border, RoundedCornerShape(12.dp)).padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(row.take(titleCols).joinToString(" · ") { show(it) }, fontWeight = FontWeight.Bold,
                            fontSize = 16.sp, modifier = Modifier.weight(1f))
                        val rating = data.columns.indexOf("Rating").let { if (it >= 0) row.getOrNull(it) else null }
                        if (rating != null) Text(show(rating), color = tone(rating) ?: Palette.text,
                            fontWeight = FontWeight.Bold)
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(14.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        data.columns.zip(row).drop(titleCols).forEach { (c, v) ->
                            if (c == "Rating" || c == "Details") return@forEach
                            Column(Modifier.widthIn(min = 90.dp)) {
                                Text(c, color = Palette.muted, fontSize = 11.sp)
                                Text(show(v), color = tone(v) ?: Palette.text, fontWeight = FontWeight.SemiBold)
                            }
                        }
                    }
                    val details = data.columns.indexOf("Details").let { if (it >= 0) row.getOrNull(it) else null }
                    if (details != null && show(details).isNotBlank() && details != "-")
                        Text(show(details), color = Palette.warn, fontSize = 12.sp)
                }
            }
        }
    }
}
