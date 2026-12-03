package com.ravenwatcher.mobile

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.BorderStroke
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

/** Keep the collapse action outside the bounded task log's scroll area. */
@Composable
internal fun NativeTaskProcess(message: MobileMessage, onExpansionChange: (Boolean) -> Unit) {
    val running = message.status == "running" || message.status == "pending"
    if (!running && message.reasoning.isBlank() && message.activities.isEmpty() && message.duration == null) return
    val started = remember(message.startedAt) { nativeMessageTimestamp(message.startedAt) }
    val duration by produceState(message.duration, started, running, message.duration) {
        value = message.duration
        if (running && started != null) while (true) {
            value = maxOf(message.duration ?: 0L, System.currentTimeMillis() - started)
            delay(500)
        }
    }
    var expanded by rememberSaveable { mutableStateOf(false) }
    var wasRunning by rememberSaveable { mutableStateOf(running) }
    LaunchedEffect(running) {
        if (wasRunning && !running && expanded) {
            expanded = false
            onExpansionChange(false)
        }
        wasRunning = running
    }
    val limit = (LocalConfiguration.current.screenHeightDp * .6f).dp
    Column(Modifier.fillMaxWidth().heightIn(max = if (expanded) limit else androidx.compose.ui.unit.Dp.Unspecified)) {
        TaskProcessHeader(expanded, duration) {
            expanded = !expanded
            onExpansionChange(expanded)
        }
        if (expanded) TaskProcessLog(message, running, Modifier.weight(1f, fill = false)) {
            expanded = false
            onExpansionChange(false)
        }
    }
}

/** Keep the toggle outside the scroll region and show completed duration beside it. */
@Composable
private fun TaskProcessHeader(expanded: Boolean, duration: Long?, toggle: () -> Unit) {
    val angle by animateFloatAsState(if (expanded) 90f else 0f, label = "任务过程箭头")
    Row(Modifier.fillMaxWidth()
        .semantics { stateDescription = if (expanded) "已展开" else "已折叠" }
        .clickable(role = Role.Button, onClickLabel = if (expanded) "收起任务过程" else "展开任务过程", onClick = toggle)
        .padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        RavenIcon(RavenGlyph.Chevron, Modifier.size(13.dp).rotate(angle))
        Text("任务过程", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (duration != null) Text("用时 ${nativeDuration(duration)}",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** Follow live progress only while the reader remains near the bottom of the log. */
@Composable
private fun TaskProcessLog(message: MobileMessage, running: Boolean, modifier: Modifier, collapse: () -> Unit) {
    val scroll = rememberScrollState()
    val timeline = remember(message.reasoning, message.activities) { nativeTaskTimeline(message.reasoning, message.activities) }
    val endThreshold = with(LocalDensity.current) { 24.dp.roundToPx() }
    var following by remember { mutableStateOf(running) }
    var automatic by remember { mutableStateOf(false) }
    LaunchedEffect(scroll, endThreshold) {
        snapshotFlow { scroll.isScrollInProgress }.collect { scrolling ->
            if (!scrolling && !automatic && scroll.maxValue != Int.MAX_VALUE && scroll.maxValue > 0) {
                following = scroll.maxValue - scroll.value <= endThreshold
            }
        }
    }
    LaunchedEffect(scroll.maxValue, running) {
        if (!running || !following || scroll.isScrollInProgress || scroll.maxValue == Int.MAX_VALUE) return@LaunchedEffect
        automatic = true
        try { scroll.scrollTo(scroll.maxValue) }
        finally { automatic = false }
    }
    Column(modifier.fillMaxWidth()) {
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        Box(Modifier.fillMaxWidth().weight(1f, fill = false)) {
            val overflows = scroll.maxValue in 1 until Int.MAX_VALUE
            Column(Modifier.fillMaxWidth().verticalScroll(scroll).padding(top = 8.dp, bottom = 32.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val muted = MaterialTheme.colorScheme.onSurfaceVariant
                val type = MaterialTheme.typography.bodySmall
                val numberWidth = (8 + timeline.size.toString().length * 8).dp
                timeline.forEachIndexed { index, entry ->
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("${index + 1}.", Modifier.width(numberWidth), style = type, color = muted,
                            textAlign = TextAlign.End, maxLines = 1)
                        when (entry) {
                            is NativeTaskEntry.Reasoning -> Text(entry.text, Modifier.weight(1f), style = type, color = muted)
                            is NativeTaskEntry.Tool -> Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(entry.start.text, style = type, color = if (entry.start.failed) MaterialTheme.colorScheme.error else muted)
                                if (entry.latest != entry.start) Text(entry.latest.text, style = type,
                                    color = if (entry.latest.failed) MaterialTheme.colorScheme.error else muted)
                            }
                        }
                    }
                }
            }
            if (overflows) Surface(Modifier.align(Alignment.BottomEnd).padding(bottom = 6.dp, end = 6.dp),
                shape = CircleShape, color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
                IconButton(collapse, Modifier.size(44.dp).semantics { contentDescription = "收起任务过程" }) {
                    RavenIcon(RavenGlyph.Up)
                }
            }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    }
}
