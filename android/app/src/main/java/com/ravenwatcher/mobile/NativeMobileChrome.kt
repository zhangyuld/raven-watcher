package com.ravenwatcher.mobile

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp

/** Give mobile chrome a translucent material and a fine highlight along its leading edge. */
@Composable
internal fun Modifier.nativeGlass(): Modifier {
    val colors = MaterialTheme.colorScheme
    val dark = colors.surface.luminance() < .45f
    return background(Brush.verticalGradient(listOf(
        colors.surfaceBright.copy(alpha = if (dark) .94f else .97f),
        colors.surface.copy(alpha = if (dark) .94f else .91f),
    ))).drawWithContent {
        drawContent()
        drawLine(colors.outline.copy(alpha = if (dark) .35f else .22f), Offset(0f, .5.dp.toPx()),
            Offset(size.width, .5.dp.toPx()), strokeWidth = 1.dp.toPx())
    }
}

/** Show the brand while the app restores its saved session. */
@Composable
internal fun NativeStartupLoading() {
    val colors = MaterialTheme.colorScheme
    Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(colors.surface, colors.background)))
        .safeDrawingPadding(), contentAlignment = Alignment.Center) {
        Column(Modifier.padding(horizontal = 24.dp).semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Polite },
            horizontalAlignment = Alignment.CenterHorizontally) {
            NativeRavenLogo(Modifier.size(124.dp))
            Spacer(Modifier.height(26.dp))
            NativeAnimatedDots(dotSize = 6.dp)
            Spacer(Modifier.height(10.dp))
            Text("正在恢复会话", color = colors.onSurfaceVariant, style = MaterialTheme.typography.labelMedium)
            Spacer(Modifier.height(22.dp))
            Text("巡阅万千世界，维系诸界秩序", textAlign = TextAlign.Center, color = colors.onSurface,
                style = MaterialTheme.typography.bodyMedium)
        }
    }
}
