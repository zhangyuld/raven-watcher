package com.ravenwatcher.mobile

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

private enum class SettingsPage(val title: String, val glyph: RavenGlyph) {
    General("通用", RavenGlyph.Settings), Account("账号", RavenGlyph.Account), Personae("人格", RavenGlyph.Persona),
    Model("模型", RavenGlyph.Model), Web("联网", RavenGlyph.Web), Archive("归档聊天", RavenGlyph.Archive),
}

private data class SettingsStatus(val loading: Boolean = false, val busy: Boolean = false,
                                  val error: String = "", val note: String = "", val conflict: Boolean = false)

private data class GeneralDraft(val theme: String, val normalize: Boolean, val tools: Boolean, val crossSessionMemory: Boolean,
                                val welcome: String, val prompt: String)

private data class PersonaDraft(val id: String, val name: String, val assistant: String, val user: String,
                                val role: String, val instructions: String, val connection: String = "", val model: String = "")

private data class ConnectionDraft(val id: String, val name: String = "", val baseUrl: String = "https://api.openai.com/v1",
                                    val model: String = "", val timeout: String = "120")

private data class WebDraft(val enabled: Boolean, val engine: String, val fallback: Boolean, val backend: String,
                            val region: String, val timeout: String, val results: String)

/** Use the mobile settings index and native subpages without removing the chat underneath. */
@Composable
internal fun NativeSettings(model: NativeChatModel, chat: NativeChatState, close: () -> Unit) {
    var page by remember { mutableStateOf<SettingsPage?>(null) }
    NativeSubpage(page?.title ?: "设置", { if (page == null) close() else page = null }, glassHeader = true) {
        val api = model.accountGateway()
        AnimatedContent(page, Modifier.fillMaxSize(), transitionSpec = {
            val direction = if (targetState == null) -1 else 1
            (fadeIn(tween(180)) + slideInHorizontally(tween(180)) { direction * it / 18 }) togetherWith
                (fadeOut(tween(130)) + slideOutHorizontally(tween(130)) { -direction * it / 18 })
        }, label = "设置页面") { selected ->
            Column(Modifier.fillMaxSize()) {
                if (selected == null) {
                    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp)) {
                        SettingHeading("基础配置")
                        SettingsPage.entries.filter { it != SettingsPage.Archive }.forEach { item ->
                            SettingsIndexRow(item) { page = item }
                        }
                        Spacer(Modifier.height(12.dp))
                        SettingHeading("知识与记忆")
                        SettingsIndexRow(SettingsPage.Archive) { page = SettingsPage.Archive }
                    }
                } else if (api == null) {
                    Text("请重新登录", Modifier.padding(16.dp))
                } else {
                    when (selected) {
                        SettingsPage.Account -> chat.account?.let { NativeAccountSettings(api, it, model) }
                        SettingsPage.Archive -> NativeArchives(api, model) { close() }
                        else -> NativePreferenceEditor(selected, api, model)
                    }
                }
            }
        }
    }
}

/** Draw one compact index link with the same navigation pattern as the mobile website. */
@Composable
private fun SettingsIndexRow(item: SettingsPage, open: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(onClick = open).padding(vertical = 12.dp, horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        RavenIcon(item.glyph)
        Spacer(Modifier.width(14.dp))
        Text(item.title, Modifier.weight(1f))
        Text("›", color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    HorizontalDivider()
}

/** Keep the domain revision from the initial read and retain edits after failed saves. */
@Composable
private fun NativePreferenceEditor(page: SettingsPage, api: NativeGateway, model: NativeChatModel) {
    var source by remember { mutableStateOf<MobileSettings?>(null) }
    var status by remember { mutableStateOf(SettingsStatus(loading = true)) }
    var version by remember { mutableIntStateOf(0) }
    var confirmReload by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(version) {
        status = SettingsStatus(loading = true)
        try {
            source = api.settings()
            status = SettingsStatus()
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            status = SettingsStatus(error = error.message ?: "无法读取设置")
        }
    }

    fun run(action: suspend () -> String) {
        if (status.busy) return
        status = SettingsStatus(busy = true)
        scope.launch {
            try {
                status = SettingsStatus(note = action())
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                status = SettingsStatus(error = error.message ?: "操作失败", conflict = error is GatewayFailure && error.status == 409)
            }
        }
    }

    if (status.loading || status.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (status.error.isNotBlank() || status.note.isNotBlank()) SettingsFeedback(status)
    if (status.conflict || source == null && !status.loading) TextButton({
        if (source == null) version++ else confirmReload = true
    }) { Text("重新加载") }
    if (confirmReload) ConfirmSetting("重新加载设置？", "此页未保存的修改将清空。", { confirmReload = false }) {
        confirmReload = false
        source = null
        version++
    }
    val snapshot = source ?: return
    val runner: (suspend () -> String) -> Unit = { run(it) }
    val commit: (String, Pair<JSONObject, String>) -> Unit = { domain, (saved, revision) ->
        val current = source ?: snapshot
        val revisions = JSONObject(current.revisions.toString()).put(domain, revision)
        source = MobileSettings(saved, revisions)
        model.refreshPickerSettings()
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        when (page) {
            SettingsPage.General -> GeneralPreferences(snapshot, api, model, status.busy, runner, commit)
            SettingsPage.Personae -> PersonaPreferences(snapshot, api, status.busy, runner, commit)
            SettingsPage.Model -> ModelPreferences(snapshot, api, status.busy, runner, commit)
            SettingsPage.Web -> NetworkPreferences(snapshot, api, status.busy, runner, commit)
            else -> Unit
        }
    }
}

/** Edit account-specific appearance and the general chat prompts independently. */
@Composable
private fun GeneralPreferences(snapshot: MobileSettings, api: NativeGateway, model: NativeChatModel, busy: Boolean,
                               run: (suspend () -> String) -> Unit, commit: (String, Pair<JSONObject, String>) -> Unit) {
    val value = snapshot.values
    var draft by remember { mutableStateOf(GeneralDraft(value.optString("theme", "light"),
        value.optBoolean("normalize_input", true), value.optBoolean("tools_enabled", true),
        value.optBoolean("cross_session_memory_enabled", true),
        value.optString("welcome_message"), value.optString("general_prompt"))) }
    SettingHeading("外观")
    SettingSelect("主题", draft.theme, listOf("light" to "浅色", "dark" to "深色")) { theme ->
        run {
            commit("theme", api.writeSettings("/api/settings/theme", "PUT", JSONObject().put("theme", theme), snapshot.revisions.getString("theme")))
            draft = draft.copy(theme = theme)
            model.applyTheme(theme)
            "主题已保存"
        }
    }
    SettingHeading("输入和输出")
    SettingSwitch("优化输入", draft.normalize) { draft = draft.copy(normalize = it) }
    SettingSwitch("启用工具", draft.tools) { draft = draft.copy(tools = it) }
    SettingSwitch("跨会话记忆", draft.crossSessionMemory, enabled = !busy) { draft = draft.copy(crossSessionMemory = it) }
    Text("关闭后，后续消息停止读取和提取跨会话记忆与知识图谱，已保存的记忆和聊天记录会保留。",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    SettingHeading("对话")
    SettingField("新对话提示", draft.welcome, { draft = draft.copy(welcome = it) }, multiline = true)
    SettingField("通用提示词", draft.prompt, { draft = draft.copy(prompt = it) }, multiline = true)
    Button({
        val payload = JSONObject().put("normalize_input", draft.normalize).put("tools_enabled", draft.tools)
            .put("cross_session_memory_enabled", draft.crossSessionMemory)
            .put("welcome_message", draft.welcome).put("general_prompt", draft.prompt)
        run {
            commit("general", api.writeSettings("/api/settings", "PUT", payload, snapshot.revisions.getString("general")))
            "已保存通用设置"
        }
    }, enabled = !busy) { Text("保存") }
}

/** Maintain persona profiles and the account's default with the existing atomic API. */
@Composable
private fun PersonaPreferences(snapshot: MobileSettings, api: NativeGateway, busy: Boolean,
                               run: (suspend () -> String) -> Unit, commit: (String, Pair<JSONObject, String>) -> Unit) {
    var records by remember { mutableStateOf(snapshot.values.entries("personas").map { value ->
        PersonaDraft(value.getString("id"), value.optString("name"), value.optString("assistant_name"),
            value.optString("user_name"), value.optString("role"), value.optString("instructions"),
            value.optString("connection_id"), value.optString("model"))
    }) }
    var defaultId by remember { mutableStateOf(snapshot.values.optString("default_persona_id")) }
    var selected by remember { mutableStateOf(defaultId) }
    var deleting by remember { mutableStateOf(false) }
    val draft = records.firstOrNull { it.id == selected } ?: records.firstOrNull()

    /** Replace just the selected persona's draft. */
    fun edit(next: PersonaDraft) { records = records.map { if (it.id == next.id) next else it } }

    SettingSelect("选择人格", draft?.id.orEmpty(), records.map { it.id to it.name.ifBlank { "未命名人格" } }) { selected = it }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TextButton({
            val created = PersonaDraft(UUID.randomUUID().toString(), "新人格", "渡鸦", "你", "", "")
            records = records + created
            selected = created.id
            if (defaultId.isBlank()) defaultId = created.id
        }, enabled = !busy && records.size < 50) { Text("新增人格") }
        TextButton({
            if (draft != null) {
                val copy = draft.copy(id = UUID.randomUUID().toString(), name = (draft.name + " 副本").take(80))
                records = records + copy
                selected = copy.id
            }
        }, enabled = !busy && draft != null && records.size < 50) { Text("复制") }
    }
    if (draft != null) {
        SettingField("人格名称", draft.name, { edit(draft.copy(name = it)) })
        Row {
            TextButton({ defaultId = draft.id }, enabled = !busy && defaultId != draft.id) {
                Text(if (defaultId == draft.id) "默认人格" else "设为默认")
            }
            TextButton({ deleting = true }, enabled = !busy && records.size > 1) { Text("删除") }
        }
        val connections = snapshot.values.entries("connections").map { it.getString("id") to it.optString("name") }
        SettingSelect("人格使用的连接", draft.connection, listOf("" to "跟随对话模型") + connections) {
            edit(draft.copy(connection = it, model = ""))
        }
        if (draft.connection.isNotBlank()) {
            val profile = snapshot.values.entries("connections").firstOrNull { it.optString("id") == draft.connection }
            SettingField("人格模型", draft.model, { edit(draft.copy(model = it)) })
            if (profile != null) CatalogPicker(api, profile, "", busy) { edit(draft.copy(model = it)) }
        }
        SettingHeading("回复风格")
        SettingField("助手名称", draft.assistant, { edit(draft.copy(assistant = it)) })
        SettingField("对你的称呼", draft.user, { edit(draft.copy(user = it)) })
        SettingField("角色定位", draft.role, { edit(draft.copy(role = it)) }, multiline = true)
        SettingField("回复要求", draft.instructions, { edit(draft.copy(instructions = it)) }, multiline = true)
    }
    Button({
        val array = JSONArray(records.map { item -> JSONObject().put("id", item.id).put("name", item.name)
            .put("assistant_name", item.assistant).put("user_name", item.user).put("role", item.role)
            .put("instructions", item.instructions).put("connection_id", item.connection).put("model", item.model) })
        val payload = JSONObject().put("personas", array).put("default_persona_id", defaultId)
        run {
            commit("personas", api.writeSettings("/api/personas", "PUT", payload, snapshot.revisions.getString("personas")))
            "已保存人格"
        }
    }, enabled = !busy && records.isNotEmpty() && records.none { it.name.isBlank() }) { Text("保存全部人格") }
    if (deleting && draft != null) ConfirmSetting("删除「${draft.name}」？", "保存全部人格后生效。", { deleting = false }) {
        records = records.filterNot { it.id == draft.id }
        if (defaultId == draft.id) defaultId = records.first().id
        selected = records.first().id
        deleting = false
    }
}

/** Use saved connection metadata and host-side credential storage. */
@Composable
private fun ModelPreferences(snapshot: MobileSettings, api: NativeGateway, busy: Boolean,
                              run: (suspend () -> String) -> Unit, commit: (String, Pair<JSONObject, String>) -> Unit) {
    val profiles = snapshot.values.entries("connections")
    val active = snapshot.values.optString("active_connection_id")
    var selected by remember { mutableStateOf(active.ifBlank { profiles.firstOrNull()?.optString("id").orEmpty() }) }
    var draft by remember(selected) { mutableStateOf(profiles.firstOrNull { it.optString("id") == selected }?.profile()
        ?: ConnectionDraft(selected.ifBlank { UUID.randomUUID().toString() })) }
    var apiKey by remember(selected) { mutableStateOf("") }
    var deleting by remember { mutableStateOf(false) }
    var keyNote by remember(selected) { mutableStateOf("") }
    val saved = profiles.any { it.optString("id") == draft.id }
    LaunchedEffect(draft.id, saved, busy) {
        if (!saved || busy) return@LaunchedEffect
        try {
            val info = api.settingsRpc("credentialStatus", JSONObject().put("connectionId", draft.id)) as JSONObject
            keyNote = info.optString("warning").ifBlank { if (info.optBoolean("has_key")) "主机已保存密钥" else "" }
        } catch (error: Exception) { if (error is CancellationException) throw error }
    }
    SettingSelect("连接方案", selected, profiles.map { it.getString("id") to it.optString("name") }) {
        if (!busy) selected = it
    }
    TextButton({ selected = UUID.randomUUID().toString() }, enabled = !busy) { Text("新增连接") }
    SettingField("方案名称", draft.name, { draft = draft.copy(name = it) })
    SettingField("连接地址", draft.baseUrl, { draft = draft.copy(baseUrl = it) })
    SettingField("默认模型", draft.model, { draft = draft.copy(model = it) })
    CatalogPicker(api, draft.json(), apiKey, busy) { draft = draft.copy(model = it) }
    SettingField("超时（秒）", draft.timeout, { draft = draft.copy(timeout = it) }, number = true)
    SettingField("API 密钥（留空保留现有密钥）", apiKey, { apiKey = it }, secret = true)
    if (keyNote.isNotBlank()) Text(keyNote, style = MaterialTheme.typography.labelMedium)
    val valid = draft.name.isNotBlank() && draft.baseUrl.isNotBlank() && (draft.timeout.toIntOrNull() ?: 0) in 5..600
    fun params(): JSONObject = JSONObject().put("connection", draft.json()).apply {
        if (apiKey.isNotBlank()) put("apiKey", apiKey.trim())
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button({
            val payload = params()
            run {
                commit("models", api.writeSettingsRpc("saveConnection", payload, snapshot.revisions.getString("models")))
                apiKey = ""
                "已保存连接方案"
            }
        }, enabled = !busy && valid) { Text("保存") }
        OutlinedButton({
            val payload = params()
            run {
                val response = api.settingsRpc("testConnection", payload) as JSONObject
                response.optString("message", "模型测试完成")
            }
        }, enabled = !busy && valid && draft.model.isNotBlank()) { Text("测试连接") }
    }
    if (saved) Row {
        TextButton({
            run {
                commit("models", api.writeSettings("/api/connections/${draft.id}/activate", "POST", JSONObject(), snapshot.revisions.getString("models")))
                "已激活连接方案"
            }
        }, enabled = !busy && active != draft.id) { Text(if (active == draft.id) "已激活" else "激活方案") }
        TextButton({ deleting = true }, enabled = !busy && profiles.size > 1 && active != draft.id) { Text("删除") }
    }
    if (deleting) ConfirmSetting("删除「${draft.name}」？", "主机保存的连接方案将被删除。", { deleting = false }) {
        deleting = false
        run {
            val saved = api.writeSettings("/api/connections/${draft.id}", "DELETE", JSONObject(), snapshot.revisions.getString("models"))
            commit("models", saved)
            selected = saved.first.optString("active_connection_id")
            "已删除连接方案"
        }
    }
}

/** Offer provider catalog results without requiring a credential to be resaved. */
@Composable
private fun CatalogPicker(api: NativeGateway, connection: JSONObject, apiKey: String, busy: Boolean, choose: (String) -> Unit) {
    var options by remember { mutableStateOf(emptyList<Pair<String, String>>()) }
    var error by remember { mutableStateOf("") }
    var fetching by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    OutlinedButton({
        fetching = true
        error = ""
        val request = JSONObject().put("connection", connection)
        if (apiKey.isNotBlank()) request.put("apiKey", apiKey.trim())
        scope.launch {
            try {
                val result = api.settingsRpc("listModels", request) as JSONArray
                options = (0 until result.length()).flatMap { index ->
                    val group = result.getJSONObject(index)
                    group.entries("models").map { model -> model.getString("id").let { it to "${group.optString("label")} · $it" } }
                }
                if (options.isEmpty()) error = "没有获取到模型，可以手动填写"
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                error = failure.message ?: "获取模型失败"
            } finally { fetching = false }
        }
    }, enabled = !busy && !fetching && connection.optString("base_url").isNotBlank()) {
        Text(if (fetching) "正在获取模型…" else "获取模型")
    }
    if (options.isNotEmpty()) SettingSelect("模型目录", connection.optString("model"), options, choose)
    if (error.isNotBlank()) Text(error, color = MaterialTheme.colorScheme.error)
}

/** Edit and test the same search engine options as the mobile website. */
@Composable
private fun NetworkPreferences(snapshot: MobileSettings, api: NativeGateway, busy: Boolean,
                                run: (suspend () -> String) -> Unit, commit: (String, Pair<JSONObject, String>) -> Unit) {
    val value = snapshot.values.getJSONObject("web")
    var draft by remember { mutableStateOf(WebDraft(value.optBoolean("enabled"), value.optString("engine"),
        value.optBoolean("fallback"), value.optString("ddgs_backend"), value.optString("region"),
        value.optString("timeout"), value.optString("max_results"))) }
    SettingSwitch("启用联网搜索", draft.enabled) { draft = draft.copy(enabled = it) }
    SettingSelect("搜索引擎", draft.engine, listOf("auto" to "自动", "ddgs" to "DDGS", "baidu" to "百度", "bing" to "Bing")) {
        draft = draft.copy(engine = it)
    }
    SettingSwitch("失败时切换引擎", draft.fallback) { draft = draft.copy(fallback = it) }
    SettingSelect("DDGS 设置", draft.backend, listOf("auto" to "自动", "bing" to "Bing",
        "duckduckgo" to "DuckDuckGo", "brave" to "Brave")) { draft = draft.copy(backend = it) }
    SettingField("检索地区", draft.region, { draft = draft.copy(region = it) })
    SettingField("请求超时（秒）", draft.timeout, { draft = draft.copy(timeout = it) }, number = true)
    SettingField("每次结果数", draft.results, { draft = draft.copy(results = it) }, number = true)
    val valid = draft.region.matches(Regex("[a-zA-Z-]{2,20}")) && (draft.timeout.toIntOrNull() ?: 0) in 5..90 && (draft.results.toIntOrNull() ?: 0) in 1..10
    fun params(): JSONObject = JSONObject().put("settings", JSONObject().put("enabled", draft.enabled)
        .put("engine", draft.engine).put("fallback", draft.fallback).put("ddgs_backend", draft.backend)
        .put("region", draft.region).put("timeout", draft.timeout.toIntOrNull()).put("max_results", draft.results.toIntOrNull()))
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button({
            val payload = params()
            run {
                commit("web", api.writeSettingsRpc("saveWebSettings", payload, snapshot.revisions.getString("web")))
                "已保存联网设置"
            }
        }, enabled = !busy && valid) { Text("保存") }
        OutlinedButton({
            val payload = params()
            run { (api.settingsRpc("testWebSettings", payload) as JSONObject).optString("message", "测试完成") }
        }, enabled = !busy && valid) { Text("测试联网") }
    }
}

/** Parse only the domain collections each native editor can modify. */
private fun JSONObject.entries(key: String): List<JSONObject> =
    optJSONArray(key)?.let { array -> (0 until array.length()).map { array.getJSONObject(it) } }.orEmpty()
private fun JSONObject.profile() = ConnectionDraft(getString("id"), optString("name"), optString("base_url"), optString("model"), optString("timeout"))
private fun ConnectionDraft.json() = JSONObject().put("id", id).put("name", name.trim()).put("base_url", baseUrl.trim())
    .put("model", model.trim()).put("timeout", timeout.toIntOrNull() ?: 120)

/** Show compact section headings above a subtle divider. */
@Composable
internal fun SettingHeading(title: String) {
    Text(title, Modifier.padding(top = 4.dp, bottom = 4.dp), style = MaterialTheme.typography.titleSmall)
    HorizontalDivider()
}

/** Use one full-width field throughout the narrow settings pages. */
@Composable
internal fun SettingField(label: String, value: String, change: (String) -> Unit,
                          multiline: Boolean = false, number: Boolean = false, secret: Boolean = false) {
    OutlinedTextField(value, change, Modifier.fillMaxWidth(), label = { Text(label) }, singleLine = !multiline,
        minLines = if (multiline) 3 else 1, maxLines = if (multiline) 8 else 1, shape = MaterialTheme.shapes.small,
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = when { secret -> KeyboardType.Password; number -> KeyboardType.Number; else -> KeyboardType.Text }))
}

/** Present a mobile-width switch with its descriptive label. */
@Composable
internal fun SettingSwitch(label: String, checked: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        NativeCompactSwitch(label, checked, enabled, change)
    }
}

/** Show a settings value and use the same bottom sheet as the conversation pickers. */
@Composable
internal fun SettingSelect(label: String, selected: String, options: List<Pair<String, String>>, choose: (String) -> Unit) {
    var opened by remember { mutableStateOf(false) }
    val focus = LocalFocusManager.current
    Column(Modifier.fillMaxWidth()) {
        Text(label, style = MaterialTheme.typography.labelMedium)
        OutlinedButton({ focus.clearFocus(); opened = true }, Modifier.fillMaxWidth(), enabled = options.isNotEmpty()) {
            Text(options.firstOrNull { it.first == selected }?.second ?: "请选择",
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text("›")
        }
    }
    if (opened) NativeSelectionSheet(label, { opened = false }) {
        NativeOptionList(options.distinctBy { it.first }.map { NativeOption(it.first, it.second) }, selected) { identity ->
            opened = false
            choose(identity)
        }
    }
}

/** Require an explicit decision before discarding edits or deleting records. */
@Composable
internal fun ConfirmSetting(title: String, detail: String, dismiss: () -> Unit, confirm: () -> Unit) {
    AlertDialog(dismiss, title = { Text(title) }, text = { Text(detail) },
        confirmButton = { TextButton(confirm) { Text("确认") } }, dismissButton = { TextButton(dismiss) { Text("取消") } })
}

@Composable
private fun SettingsFeedback(state: SettingsStatus) {
    Text(state.error.ifBlank { state.note }, Modifier.padding(horizontal = 16.dp, vertical = 6.dp),
        color = if (state.error.isNotBlank()) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
}

