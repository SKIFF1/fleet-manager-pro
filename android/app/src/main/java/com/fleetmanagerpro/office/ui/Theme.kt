package com.fleetmanagerpro.office.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Density

object Palette {
    val bg = Color(0xFF0A0F1A)
    val surface = Color(0xFF0F1724)
    val panel = Color(0xFF131D2D)
    val raised = Color(0xFF18243A)
    val border = Color(0xFF223047)
    val text = Color(0xFFE6EDF7)
    val muted = Color(0xFF8A9BB3)
    val accent = Color(0xFF3DD6C6)
    val blue = Color(0xFF5B9CFF)
    val ok = Color(0xFF4ADE80)
    val warn = Color(0xFFFBBF24)
    val bad = Color(0xFFF87171)
    val idle = Color(0xFF94A3B8)
}

fun toneFor(status: String): Color = when (status) {
    "Active", "Completed", "Pass", "Online", "Closed", "Attached" -> Palette.ok
    "In workshop", "Idle", "Due soon" -> Palette.warn
    "Planned", "In transit", "Open" -> Palette.blue
    "Fail", "Offline", "Missing", "Expired", "Overdue" -> Palette.bad
    else -> Palette.idle
}

private val scheme = darkColorScheme(
    primary = Palette.accent, onPrimary = Color(0xFF04201D), secondary = Palette.blue,
    background = Palette.bg, onBackground = Palette.text, surface = Palette.surface, onSurface = Palette.text,
    surfaceVariant = Palette.panel, onSurfaceVariant = Palette.muted, surfaceContainer = Palette.surface,
    surfaceContainerHigh = Palette.panel, surfaceContainerHighest = Palette.raised, surfaceContainerLow = Palette.surface,
    outline = Palette.border, outlineVariant = Palette.border, error = Palette.bad, onError = Color.Black,
)

/** App theme; [textScale] is the in-app text size setting, applied on top of the phone's own font size. */
@Composable
fun FleetTheme(textScale: Float, content: @Composable () -> Unit) {
    val d = LocalDensity.current
    CompositionLocalProvider(LocalDensity provides Density(d.density, d.fontScale * textScale)) {
        MaterialTheme(colorScheme = scheme, content = content)
    }
}
