package com.ravenwatcher.mobile

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException

private enum class ConfigSection { Main, Persona, Connection, Model }

private data class ModelCatalog(
    val loading: Boolean = false,
    val groups: List<MobileModelGroup> = emptyList(),
    val error: String = "",
)

/** Present the title above a compact summary that opens conversation settings. */
@Composable
internal fun NativeConversationHeader(state: NativeChatState, model: NativeChatModel) {
    val settings = state.pickerSettings
    val choice = state.selection
    val persona = settings?.personas?.firstOrNull { it.id == choice.personaId.ifBlank { settings.defaultPersona } }
        ?: settings?.personas?.firstOrNull { it.id == settings.defaultPersona }
    val profile = settings?.profiles?.firstOrNull { it.id == choice.connectionId.ifBlank { settings.activeConnection } }
    val configuredModel = choice.model.ifBlank { profile?.model.orEmpty() }
    val effectiveModel = if (persona?.connectionId.isNullOrBlank()) configuredModel else persona?.model.orEmpty().ifBlank {
        settings?.profiles?.firstOrNull { it.id == persona?.connectionId }?.model.orEmpty()
    }
    val title = state.conversations.firstOrNull { it.id == state.currentId }?.title
        ?: state.archivedTitle ?: if (state.currentId.isBlank()) "新对话" else "会话"
    val workspace = choice.workspacePath.isNotBlank()
    val summary = listOfNotNull((persona?.name ?: settings?.assistantName)?.takeIf(String::isNotBlank),
        "记忆".takeIf { choice.memory }, "工作区".takeIf { workspace && !choice.workspacePaused },
        effectiveModel.substringAfterLast('/').ifBlank { effectiveModel }.takeIf(String::isNotBlank))
        .joinToString(" · ").ifBlank { "会话设置" }
    val focus = LocalFocusManager.current
    val allow = !state.currentArchived && !state.loading && !state.submitting && !state.uncertain
    var open by remember(state.currentId) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.Start, verticalArrangement = Arrangement.spacedBy(1.dp)) {
        Text(title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Box(Modifier.fillMaxWidth().heightIn(min = 18.dp)
            .clickable(enabled = allow, role = Role.Button, onClickLabel = "配置当前会话") {
                focus.clearFocus()
                if (settings == null) model.refreshPickerSettings()
                open = true
            }, contentAlignment = Alignment.CenterStart) {
            Text(summary, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
    if (open) key(state.currentId) {
        NativeConversationConfiguration(state, model, persona, profile, configuredModel) { open = false }
    }
}

/** Keep scheme and model as a draft until the selected model is explicitly confirmed. */
@Composable
private fun NativeConversationConfiguration(state: NativeChatState, model: NativeChatModel, persona: MobilePersona?,
                                            current: MobileProfile?, currentModel: String, close: () -> Unit) {
    val settings = state.pickerSettings
    var section by remember { mutableStateOf(ConfigSection.Main) }
    var confirmMemory by remember { mutableStateOf(false) }
    var draftProfile by remember { mutableStateOf<String?>(null) }
    var draftModel by remember { mutableStateOf<String?>(null) }
    var retry by remember { mutableIntStateOf(0) }
    val profile = if (draftProfile == null) current else settings?.profiles?.firstOrNull { it.id == draftProfile }
    val selected = draftModel ?: currentModel
    val changed = draftProfile != null && (profile?.id != current?.id || selected != currentModel)
    val back = { section = ConfigSection.Main }
    val enabled = !state.selectionSaving && !state.submitting && !state.uncertain
    var catalog by remember(profile?.id) { mutableStateOf(ModelCatalog(loading = profile != null)) }
    LaunchedEffect(profile, retry) {
        val target = profile ?: return@LaunchedEffect
        catalog = ModelCatalog(loading = true)
        try {
            val groups = model.discoverModels(target)
            catalog = ModelCatalog(groups = groups)
            if (draftProfile != null && selected.isBlank() && groups.any { target.model in it.models })
                draftModel = target.model
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            catalog = ModelCatalog(error = failure.message ?: "模型列表读取失败")
        }
    }
    when (section) {
        ConfigSection.Main -> NativeSelectionSheet("会话配置", close, glass = true) {
            val maxHeight = (LocalConfiguration.current.screenHeightDp * .66f).dp
            Column(Modifier.heightIn(max = maxHeight).verticalScroll(rememberScrollState()).padding(horizontal = 4.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)) {
                ConfigurationRow("记忆") {
                    NativeCompactSwitch("记忆", state.selection.memory, enabled) { confirmMemory = true }
                }
                ConfigurationChoice("人格", persona?.name.orEmpty(), enabled && settings?.personas?.isNotEmpty() == true) {
                    section = ConfigSection.Persona
                }
                ConfigurationChoice("连接方案", profile?.name.orEmpty(), enabled && settings?.profiles?.isNotEmpty() == true) {
                    section = ConfigSection.Connection
                }
                if (state.account?.admin == true) {
                    val workspace = state.selection.workspacePath
                    val name = workspace.trimEnd('/', '\\').substringAfterLast('/').substringAfterLast('\\')
                    ConfigurationRow("工作区") {
                        if (name.isBlank()) Text("请在主机端选择", style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                        else Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Column(Modifier.weight(1f, fill = false), horizontalAlignment = Alignment.End) {
                                Text(name, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                                Text(if (state.selection.workspacePaused) "不在工作区中进行" else "在工作区中进行",
                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            NativeCompactSwitch("在工作区中进行", !state.selection.workspacePaused, enabled && !state.selectionSaving) {
                                model.chooseWorkspaceActive(it)
                            }
                        }
                    }
                }
                val modelValue = selected.ifBlank { if (catalog.loading) "正在获取…" else "选择模型" }
                ConfigurationChoice("当前模型", modelValue, enabled && profile != null) { section = ConfigSection.Model }
                if (!persona?.connectionId.isNullOrBlank()) {
                    Text("当前人格使用专属模型 ${persona?.model.orEmpty()}，会话模型在跟随会话配置的人格下生效。",
                        Modifier.padding(horizontal = 8.dp, vertical = 6.dp), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (settings == null) {
                    if (state.pickerLoading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 8.dp))
                    else if (state.pickerError.isNotBlank()) {
                        Text(state.pickerError, color = MaterialTheme.colorScheme.error)
                        TextButton(model::refreshPickerSettings) { Text("重试") }
                    }
                }
                if (changed) Button({
                    val identity = profile?.id ?: return@Button
                    model.chooseModel(identity, selected)
                    draftProfile = null
                    draftModel = null
                    close()
                }, enabled = enabled && catalog.groups.any { selected in it.models },
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp)) { Text("保存模型配置") }
            }
        }
        ConfigSection.Persona -> NativeSelectionSheet("选择人格", back, back) {
            NativeOptionList(settings?.personas.orEmpty().map {
                NativeOption(it.id, it.name, if (it.id == settings?.defaultPersona) "默认" else "")
            }, persona?.id.orEmpty()) { identity -> model.choosePersona(identity); back() }
        }
        ConfigSection.Connection -> NativeSelectionSheet("选择连接方案", back, back) {
            NativeOptionList(settings?.profiles.orEmpty().map { NativeOption(it.id, it.name) }, profile?.id.orEmpty()) { identity ->
                if (identity != profile?.id) {
                    draftProfile = identity
                    draftModel = if (identity == current?.id) currentModel else ""
                }
                back()
            }
        }
        ConfigSection.Model -> NativeModelCatalog(catalog, selected, back, { retry++ }) { identity ->
            draftProfile = profile?.id
            draftModel = identity
            back()
        }
    }
    if (confirmMemory && section == ConfigSection.Main) ConfirmSetting(
        if (state.selection.memory) "关闭跨会话记忆？" else "启用跨会话记忆？",
        if (state.selection.memory) "本对话后续将停止检索或提取跨会话记忆，已保存的记忆会保留。"
        else "本对话后续可查询和提取当前账号的跨会话记忆。",
        { confirmMemory = false }
    ) {
        confirmMemory = false
        model.chooseMemory(!state.selection.memory)
    }
}

/** Reserve a trailing column so all controls share the same right edge. */
@Composable
private fun ConfigurationRow(label: String, modifier: Modifier = Modifier, control: @Composable () -> Unit) {
    Row(modifier.fillMaxWidth().heightIn(min = 58.dp).padding(horizontal = 10.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Box(Modifier.weight(1.7f), contentAlignment = Alignment.CenterEnd) { control() }
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = .65f))
}

/** Open a bottom selector from a full-width form row. */
@Composable
private fun ConfigurationChoice(label: String, value: String, enabled: Boolean, open: () -> Unit) {
    ConfigurationRow(label, Modifier.clickable(enabled = enabled, role = Role.Button, onClick = open)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(value.ifBlank { "请选择" }, Modifier.weight(1f, fill = false), maxLines = 2, overflow = TextOverflow.Ellipsis,
                textAlign = TextAlign.End, style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text("›", color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** Search a read-only, grouped model catalog while keeping the search field above the scroll. */
@Composable
private fun NativeModelCatalog(catalog: ModelCatalog, selected: String, back: () -> Unit, retry: () -> Unit, choose: (String) -> Unit) {
    val focus = LocalFocusManager.current
    var search by remember { mutableStateOf("") }
    val list = rememberLazyListState()
    val groups = remember(catalog.groups, search) {
        val query = search.trim()
        catalog.groups.map { group ->
            group.copy(models = if (group.label.contains(query, ignoreCase = true)) group.models.distinct()
                else group.models.distinct().filter { it.contains(query, ignoreCase = true) })
        }.filter { it.models.isNotEmpty() }
    }
    LaunchedEffect(search) { list.scrollToItem(0) }
    NativeSelectionSheet("选择模型", back, back) {
        NativeSearchField(search, { search = it }, Modifier.fillMaxWidth().padding(horizontal = 8.dp), "搜索模型名称或 ID",
            submit = { focus.clearFocus() }, clear = { search = "" }, compact = true)
        when {
            catalog.loading -> LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 16.dp))
            catalog.error.isNotBlank() -> {
                Text(catalog.error, Modifier.padding(top = 14.dp), color = MaterialTheme.colorScheme.error)
                TextButton(retry) { Text("重新获取") }
            }
            groups.isEmpty() -> Text(if (search.isBlank()) "此方案暂无可选模型" else "没有匹配的模型",
                Modifier.padding(vertical = 20.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
            else -> LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false).heightIn(max = 420.dp)
                .selectableGroup(), state = list, contentPadding = PaddingValues(top = 6.dp)) {
                groups.forEach { group ->
                    item {
                        Text(group.label, Modifier.padding(start = 8.dp, top = 10.dp, bottom = 4.dp),
                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    items(group.models) { identity ->
                        NativeOptionRow(NativeOption(identity, identity), identity == selected) {
                            focus.clearFocus()
                            choose(identity)
                        }
                    }
                }
            }
        }
    }
}

