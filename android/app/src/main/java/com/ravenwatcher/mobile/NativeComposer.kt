package com.ravenwatcher.mobile

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException

internal enum class ChatGlyph { Menu, Refresh, Search, More, Send, Stop, Check }

/** Draw compact, theme-colored action glyphs while their buttons carry accessible names. */
@Composable
internal fun ChatGlyphIcon(glyph: ChatGlyph, color: Color, modifier: Modifier = Modifier) {
    Canvas(modifier.size(18.dp)) {
        val w = size.width
        val paint = 1.7.dp.toPx()
        fun line(x1: Float, y1: Float, x2: Float, y2: Float) =
            drawLine(color, Offset(w * x1, w * y1), Offset(w * x2, w * y2), paint, StrokeCap.Round)
        when (glyph) {
            ChatGlyph.Menu -> listOf(.25f, .5f, .75f).forEach { line(.18f, it, .82f, it) }
            ChatGlyph.Refresh -> {
                drawArc(color, startAngle = 45f, sweepAngle = 288f, useCenter = false,
                    topLeft = Offset(w * .19f, w * .19f), size = Size(w * .62f, w * .62f),
                    style = Stroke(paint, cap = StrokeCap.Round))
                line(.77f, .16f, .77f, .37f)
                line(.77f, .37f, .56f, .37f)
            }
            ChatGlyph.Search -> {
                drawCircle(color, w * .25f, Offset(w * .42f, w * .42f), style = Stroke(paint))
                line(.61f, .61f, .83f, .83f)
            }
            ChatGlyph.More -> listOf(.23f, .5f, .77f).forEach { x ->
                drawCircle(color, 1.35.dp.toPx(), Offset(w * x, w * .5f))
            }
            ChatGlyph.Send -> {
                line(.5f, .78f, .5f, .23f)
                line(.5f, .23f, .26f, .47f)
                line(.5f, .23f, .74f, .47f)
            }
            ChatGlyph.Stop -> drawRoundRect(color, Offset(w * .24f, w * .24f), Size(w * .52f, w * .52f))
            ChatGlyph.Check -> {
                line(.2f, .51f, .42f, .7f)
                line(.42f, .7f, .8f, .31f)
            }
        }
    }
}

/** Keep a single compact composer with visible next-turn controls. */
@Composable
internal fun NativeComposer(state: NativeChatState, model: NativeChatModel, actionsLocked: Boolean = false,
                            openFile: (MobileFile) -> Unit) {
    if (state.currentArchived) {
        Text("对话已归档，取消归档后可继续聊天", Modifier.padding(16.dp), style = MaterialTheme.typography.bodySmall)
        return
    }
    val allowed = !state.loading && !state.submitting && !state.selectionSaving && !state.uncertain && !actionsLocked
    val pendingSend = state.optimistic != null
    val displayDraft = if (pendingSend) "" else state.draft
    val focus = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    var addOpen by remember(state.currentId) { mutableStateOf(false) }
    var catalog by remember(state.currentId) { mutableStateOf<String?>(null) }
    var fileConversation by rememberSaveable { mutableStateOf("") }
    var fileOwner by rememberSaveable { mutableStateOf("") }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (state.account?.id == fileOwner) model.addDraftFiles(fileConversation, uris)
    }
    if (addOpen) NativeSelectionSheet("添加到消息", { addOpen = false }, glass = true) {
        NativeOptionRow(NativeOption("file", "添加文件", "图片和文档"), false) {
            fileConversation = state.currentId
            fileOwner = state.account?.id.orEmpty()
            addOpen = false
            picker.launch(arrayOf("*/*"))
        }
        NativeOptionRow(NativeOption("skill", "选择技能"), false) { addOpen = false; catalog = "skill" }
        NativeOptionRow(NativeOption("tool", "选择工具"), false) { addOpen = false; catalog = "tool" }
    }
    catalog?.let { kind ->
        NativeComposerCapabilities(kind, state.draftExtras.capabilities, model) { catalog = null }
    }
    Surface(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 7.dp),
        color = if (actionsLocked) MaterialTheme.colorScheme.surfaceContainerLow else MaterialTheme.colorScheme.surface,
        shape = MaterialTheme.shapes.large,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        shadowElevation = 1.dp,
    ) {
        Column(Modifier.padding(start = 10.dp, end = 8.dp, top = 9.dp, bottom = 4.dp)) {
            if (!pendingSend) {
                NativeAttachmentCards(state.draftExtras.files, model.accountGateway(), openFile,
                    remove = (model::removeDraftFile).takeIf { allowed }, retry = (model::retryDraftFile).takeIf { allowed })
                state.draftExtras.files.firstOrNull { it.error.isNotBlank() }?.let { item ->
                    Text(item.error, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
                }
                NativeCapabilityTags(state.draftExtras.capabilities, (model::toggleDraftCapability).takeIf { allowed })
            }
            BasicTextField(displayDraft, model::updateDraft, enabled = !pendingSend,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 4.dp).semantics { contentDescription = "输入消息" },
                minLines = 1, maxLines = 6,
                textStyle = MaterialTheme.typography.bodyMedium.copy(color = MaterialTheme.colorScheme.onSurface),
                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                decorationBox = { field ->
                    Box {
                        if (displayDraft.isEmpty()) Text("输入消息…", style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                        field()
                    }
                })
            val stopping = state.activeRun != null
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically) {
                IconButton({ addOpen = true }, enabled = allowed, modifier = Modifier.size(48.dp)
                    .semantics { contentDescription = "添加文件、技能或工具" }) { RavenIcon(RavenGlyph.Plus) }
                FilledIconButton(onClick = {
                    if (stopping) model.stop()
                    else {
                        focus.clearFocus()
                        keyboard?.hide()
                        model.send()
                    }
                },
                    enabled = stopping || (allowed && state.draftExtras.files.all { it.file != null } &&
                        (state.draft.isNotBlank() || state.draftExtras.files.isNotEmpty())),
                    modifier = Modifier.minimumInteractiveComponentSize().size(36.dp)
                        .semantics { contentDescription = if (stopping) "停止任务" else "发送消息" },
                    shape = CircleShape) {
                    if (state.submitting) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                    else ChatGlyphIcon(if (stopping) ChatGlyph.Stop else ChatGlyph.Send, LocalContentColor.current, Modifier.size(14.dp))
                }
            }
        }
    }
}

private data class ComposerCatalog(val items: List<MobileCapability> = emptyList(), val loading: Boolean = true, val error: String = "")

/** List available host capabilities and keep the sheet open for multiple selections. */
@Composable
private fun NativeComposerCapabilities(kind: String, selected: List<MobileCapability>, model: NativeChatModel, close: () -> Unit) {
    var attempt by remember(kind) { mutableIntStateOf(0) }
    val catalog by produceState(ComposerCatalog(), kind, attempt) {
        value = ComposerCatalog()
        value = try { ComposerCatalog(items = model.draftCapabilities(kind), loading = false) }
        catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            ComposerCatalog(loading = false, error = failure.message ?: "读取失败")
        }
    }
    NativeSelectionSheet(if (kind == "skill") "选择技能" else "选择工具", close) {
        when {
            catalog.loading -> LinearProgressIndicator(Modifier.fillMaxWidth())
            catalog.error.isNotBlank() -> {
                Text(catalog.error, color = MaterialTheme.colorScheme.error)
                TextButton({ attempt++ }) { Text("重试") }
            }
            catalog.items.isEmpty() -> Text("暂无可选项", Modifier.padding(vertical = 12.dp))
            else -> LazyColumn(Modifier.fillMaxWidth().heightIn(max = 330.dp)) {
                items(catalog.items, key = MobileCapability::id) { item ->
                    val checked = selected.any { it.id == item.id && it.kind == kind }
                    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
                        .toggleable(checked, role = Role.Checkbox, onValueChange = { model.toggleDraftCapability(item) })
                        .padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).padding(vertical = 6.dp)) {
                            Text(item.name, style = MaterialTheme.typography.bodyMedium)
                            if (item.description.isNotBlank()) Text(item.description, maxLines = 2,
                                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        Checkbox(checked, onCheckedChange = null)
                    }
                }
            }
        }
        TextButton(close, Modifier.align(Alignment.End)) { Text("完成") }
    }
}
