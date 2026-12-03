package com.ravenwatcher.mobile

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import java.text.NumberFormat
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale
import kotlinx.coroutines.CancellationException

private data class ExtractionState(val loading: Boolean = true, val jobs: List<MobileExtraction> = emptyList(),
                                   val error: String = "")

/** Preserve mobile touch targets while rendering the same message metadata as desktop. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun NativeMessageMeta(message: MobileMessage, actionEnabled: Boolean, selecting: Boolean,
                               edit: () -> Unit, select: () -> Unit, extractions: () -> Unit) {
    val time = remember(message.createdAt) { nativeMessageTime(message.createdAt) }
    val user = message.role == "user"
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    var usageOpen by remember(message.id) { mutableStateOf(false) }
    val usage = message.usage
    FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp,
        if (user) Alignment.End else Alignment.Start), itemVerticalAlignment = Alignment.CenterVertically) {
        if (!user && message.extractionAvailable) MessageActionIcon("查看提取信息", RavenGlyph.Collection, true, extractions, pinStart = true)
        if (time.isNotBlank()) Text(time, Modifier.padding(vertical = 12.dp), style = MaterialTheme.typography.labelSmall, color = muted)
        if (!user && message.status !in setOf("pending", "running")) {
            val label = usage?.total?.let {
                (if (usage.partial) "本轮已统计 " else "本轮 ") + formattedCount(it) + " tokens"
            } ?: "本轮用量未知"
            if (usage?.details?.isNotEmpty() == true)
                Text(label, Modifier.heightIn(min = 44.dp).wrapContentHeight()
                    .clickable(role = androidx.compose.ui.semantics.Role.Button) { usageOpen = true },
                    style = MaterialTheme.typography.labelSmall, color = muted)
            else Text(label, Modifier.padding(vertical = 12.dp), style = MaterialTheme.typography.labelSmall, color = muted)
        }
        if (user && !selecting) MessageActionIcon("编辑消息", RavenGlyph.Edit, actionEnabled, edit)
        if (message.turnId.isNotBlank() && !selecting)
            MessageActionIcon("选择整轮删除", RavenGlyph.Delete, actionEnabled, select, pinStart = !user)
    }
    if (usageOpen && usage != null) NativeSelectionSheet("本轮 Token 用量", { usageOpen = false }) {
        usage.details.forEach { (label, count) ->
            Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 10.dp),
                horizontalArrangement = Arrangement.SpaceBetween) {
                Text(label, style = MaterialTheme.typography.bodyMedium)
                Text("${formattedCount(count)} tokens", style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

/** Draw an accessible message action even when its glyph is visually small. */
@Composable
private fun MessageActionIcon(label: String, glyph: RavenGlyph, enabled: Boolean, action: () -> Unit, pinStart: Boolean = false) {
    IconButton(action, Modifier.height(44.dp).width(if (pinStart) 27.dp else 44.dp)
        .semantics { contentDescription = label }, enabled = enabled) {
        val color = MaterialTheme.colorScheme.onSurfaceVariant
        Box(Modifier.fillMaxSize(), contentAlignment = if (pinStart) Alignment.CenterStart else Alignment.Center) {
            RavenIcon(glyph, color = if (enabled) color else color.copy(alpha = .45f))
        }
    }
}

/** Fetch extraction details on demand outside the response stream. */
@Composable
internal fun NativeExtractionSheet(message: MobileMessage, model: NativeChatModel, close: () -> Unit) {
    var state by remember(message.id) { mutableStateOf(ExtractionState()) }
    var request by remember(message.id) { mutableIntStateOf(0) }
    LaunchedEffect(message.id, request) {
        state = state.copy(loading = true, error = "")
        try {
            val api = model.accountGateway() ?: error("请重新登录后查看")
            state = ExtractionState(loading = false, jobs = api.extractions(message.id))
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            state = state.copy(loading = false, error = failure.message ?: "无法读取提取结果")
        }
    }
    NativeSelectionSheet("本轮提取结果", close) {
        if (state.loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 10.dp))
        if (state.error.isNotBlank()) {
            Text(state.error, color = MaterialTheme.colorScheme.error)
            TextButton({ request++ }) { Text("重试") }
        } else if (state.loading) Unit
        else if (state.jobs.isEmpty()) Text("本轮没有提取任务", Modifier.padding(vertical = 12.dp))
        else {
            if (state.jobs.any { it.status == "running" || it.status == "pending" })
                TextButton({ request++ }, Modifier.align(Alignment.End)) { Text("刷新状态") }
            LazyColumn(Modifier.fillMaxWidth().heightIn(max = 420.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                state.jobs.forEach { job ->
                    item(key = "job-${job.mode}") {
                        HorizontalDivider()
                        Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(if (job.mode == "memory") "长期记忆" else "知识图谱", style = MaterialTheme.typography.titleSmall)
                            Text(extractionStatus(job.status), style = MaterialTheme.typography.labelMedium)
                        }
                        if (job.error.isNotBlank()) Text(job.error, color = MaterialTheme.colorScheme.error)
                        if (job.status == "completed") {
                            val summary = if (job.automatic) "新增 ${job.added} · 更新 ${job.updated} · 复用 ${job.reused}"
                                else "候选 ${job.count} 条"
                            Text(summary, Modifier.padding(top = 6.dp), style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (job.results.isEmpty()) Text(if (job.count > 0) "此历史任务未保存结果快照" else "未提取到候选内容",
                                style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    items(job.results) { item ->
                        SelectionContainer {
                            Text(listOf(item.action.extractionAction(), item.text, item.reason).filter(String::isNotBlank).joinToString(" · "),
                                style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
    }
}

/** Localize persisted extraction states without inventing a state for old records. */
private fun extractionStatus(status: String): String = when (status) {
    "pending" -> "等待提取"
    "running" -> "提取中"
    "completed" -> "已完成"
    "failed" -> "提取失败"
    "cancelled" -> "已停止"
    "interrupted" -> "提取中断"
    else -> ""
}

/** Translate the stored result action. */
private fun String.extractionAction(): String = when (this) {
    "added" -> "新增"; "updated" -> "更新"; "reused" -> "复用"
    "protected" -> "保留人工记录"; "blocked" -> "已拦截"; "skipped" -> "已跳过"
    else -> ""
}

/** Show local time and progressively add the date and year for older messages. */
internal fun nativeMessageTime(stamp: String): String {
    val timestamp = nativeMessageTimestamp(stamp) ?: return ""
    val then = Calendar.getInstance().apply { timeInMillis = timestamp }
    val now = Calendar.getInstance()
    val sameYear = then.get(Calendar.YEAR) == now.get(Calendar.YEAR)
    val format = when {
        sameYear && then.get(Calendar.DAY_OF_YEAR) == now.get(Calendar.DAY_OF_YEAR) -> "HH:mm"
        sameYear -> "MM-dd HH:mm"
        else -> "yyyy-MM-dd HH:mm"
    }
    return SimpleDateFormat(format, Locale.getDefault()).format(then.time)
}

/** Read host timestamps using the same UTC fallback as displayed message times. */
internal fun nativeMessageTimestamp(stamp: String): Long? {
    if (stamp.isBlank()) return null
    val clock = stamp.trim().replace(' ', 'T').replace(Regex("\\.[0-9]+"), "")
    val zone = if (Regex("(Z|[+-]\\d{2}:\\d{2})$").containsMatchIn(clock)) clock else clock + "Z"
    return runCatching {
        SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssXXX", Locale.US).apply { isLenient = false }.parse(zone)?.time
    }.getOrNull()
}

/** Use whole-second elapsed time in the collapsed task line. */
internal fun nativeDuration(milliseconds: Long): String {
    val seconds = milliseconds.coerceAtLeast(0) / 1000
    return when {
        seconds < 60 -> "${seconds}秒"
        seconds < 3600 -> "${seconds / 60}分${seconds % 60}秒"
        else -> "${seconds / 3600}小时${seconds % 3600 / 60}分${seconds % 60}秒"
    }
}

/** Format provider counts in the app's current locale. */
private fun formattedCount(value: Long): String = NumberFormat.getIntegerInstance().format(value)

