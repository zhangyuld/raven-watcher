package com.ravenwatcher.mobile

import android.app.Application
import android.content.Context
import android.net.Uri
import android.webkit.CookieManager
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.IOException
import java.security.MessageDigest
import java.util.UUID
import kotlin.coroutines.resume
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.supervisorScope
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlin.coroutines.coroutineContext
import org.json.JSONArray
import org.json.JSONObject

internal data class NativeChatState(
    val connection: MobileConnection,
    val account: MobileAccount? = null,
    val connecting: Boolean = false,
    val restoringSession: Boolean = false,
    val loginUsername: String = "",
    val signingIn: Boolean = false,
    val conversations: List<MobileConversation> = emptyList(),
    val currentId: String = "",
    val currentArchived: Boolean = false,
    val archivedTitle: String? = null,
    val selection: MobileSelection = MobileSelection(),
    val pickerSettings: MobilePickerSettings? = null,
    val theme: String? = null,
    val pickerLoading: Boolean = false,
    val pickerError: String = "",
    val selectionSaving: Boolean = false,
    val messages: List<MobileMessage> = emptyList(),
    val before: String? = null,
    val newer: String? = null,
    val historyAnchor: String? = null,
    val historyRequest: Int = 0,
    val newerLoading: Boolean = false,
    val loading: Boolean = false,
    val olderLoading: Boolean = false,
    val draft: String = "",
    val draftExtras: NativeDraftExtras = NativeDraftExtras(),
    val optimistic: MobileMessage? = null,
    val submitting: Boolean = false,
    val uncertain: Boolean = false,
    val activeRun: MobileRun? = null,
    val detached: Boolean = false,
    val error: String = "",
)

/** Cache only recent pages and store drafts privately by service, account and conversation. */
internal class NativeChatModel(app: Application) : AndroidViewModel(app) {
    private val preferences = app.getSharedPreferences("raven_connection", Context.MODE_PRIVATE)
    private val drafts = app.getSharedPreferences("raven_native_drafts", Context.MODE_PRIVATE)
    private val savedAddress = preferences.getString("service", "").orEmpty()
    private val state = MutableStateFlow(NativeChatState(
        MobileConnection(savedAddress, preferences.getBoolean("use_sse", false)),
        loginUsername = rememberedUsername(savedAddress),
        restoringSession = rememberedUsername(savedAddress).isNotBlank(),
    ))
    val ui = state.asStateFlow()
    private var gateway: NativeGateway? = null
    private var connectionJob: Job? = null
    private var observationJob: Job? = null
    private var olderJob: Job? = null
    private var newerJob: Job? = null
    private var historySequence = 0
    private var listSequence = 0
    private var pickerJob: Job? = null
    private var generation = 0
    private var selectionRevision = 0
    private var viewRevision = 0
    private var accountEpoch = 0
    private var foreground = false
    private val pages = LinkedHashMap<String, MobilePage>()
    private val scroll = mutableMapOf<String, Pair<Int, Int>>()
    private val searchSessions = LinkedHashMap<String, NativeSearchSession>()
    private val draftExtrasByKey = mutableMapOf<String, NativeDraftExtras>()
    private val fileUploads = Semaphore(2)

    /** Preserve draft text and a pending request identity across process restoration. */
    private data class Pending(
        val id: String, val text: String, val created: Long = System.currentTimeMillis(),
        val selection: MobileSelection = MobileSelection(),
        val files: List<MobileFile> = emptyList(), val capabilities: List<MobileCapability> = emptyList(),
        val legacyMemory: Boolean? = null,
    )

    private fun key(id: String): String {
        val value = state.value
        val address = value.connection.address
        val owner = value.account?.id.orEmpty()
        return MessageDigest.getInstance("SHA-256").digest("$address\n$owner\n$id".toByteArray())
            .joinToString("") { "%02x".format(it) }
    }

    private fun pending(id: String) = drafts.getString(key(id) + ":pending", null)?.let {
        runCatching {
            val value = JSONObject(it)
            Pending(value.getString("id"), value.getString("text"), value.getLong("created"), MobileSelection(
                value.optString("persona"), value.optString("connection"), value.optString("model"),
            ), nativeDraftFiles(value.optJSONArray("files")), nativeCapabilities(value.optJSONArray("capabilities")),
                legacyMemory = value.opt("memory") as? Boolean)
        }.getOrNull()
    }

    private fun savePending(id: String, pending: Pending?) {
        val editor = drafts.edit()
        val key = key(id) + ":pending"
        if (pending == null) editor.remove(key)
        else editor.putString(key, JSONObject().put("id", pending.id).put("text", pending.text).put("created", pending.created)
            .put("persona", pending.selection.personaId).put("connection", pending.selection.connectionId)
            .put("model", pending.selection.model).apply { pending.legacyMemory?.let { put("memory", it) } }
            .put("files", JSONArray(pending.files.map(MobileFile::draftJson)))
            .put("capabilities", JSONArray(pending.capabilities.map(MobileCapability::json))).toString())
        editor.apply()
    }

    fun updateDraft(text: String) {
        if (text.length > 100000 || state.value.optimistic != null) return
        val value = state.value
        state.update { it.copy(draft = text) }
        drafts.edit().putString(key(value.currentId), text).apply()
    }

    /** Restore ready attachments and capability choices for this account and conversation. */
    private fun draftExtras(identity: String): NativeDraftExtras = draftExtrasByKey.getOrPut(identity) {
        drafts.getString("$identity:extras", null)?.let { saved ->
            runCatching {
                val value = JSONObject(saved)
                NativeDraftExtras(nativeDraftFiles(value.optJSONArray("files")).map { file ->
                    NativeDraftFile(file.id, file.name, file = file)
                }, nativeCapabilities(value.optJSONArray("capabilities")))
            }.getOrNull()
        } ?: NativeDraftExtras()
    }

    /** Publish only the originating conversation's draft and persist host-issued identities. */
    private fun updateDraftExtras(identity: String, update: (NativeDraftExtras) -> NativeDraftExtras) {
        val value = update(draftExtras(identity))
        draftExtrasByKey[identity] = value
        val editor = drafts.edit()
        if (value.readyFiles.isEmpty() && value.capabilities.isEmpty()) editor.remove("$identity:extras")
        else editor.putString("$identity:extras", JSONObject()
            .put("files", JSONArray(value.readyFiles.map(MobileFile::draftJson)))
            .put("capabilities", JSONArray(value.capabilities.map(MobileCapability::json))).toString())
        editor.apply()
        if (state.value.account != null && key(state.value.currentId) == identity)
            state.update { it.copy(draftExtras = value) }
    }

    /** Reserve the requested slots before starting uploads, even if the user switches chats. */
    fun addDraftFiles(conversation: String, uris: List<Uri>) {
        val initial = state.value
        if (initial.account == null || initial.currentId != conversation || initial.submitting || initial.uncertain || initial.currentArchived) return
        val identity = key(conversation)
        val current = draftExtras(identity)
        val candidates = uris.distinct().filter { uri -> current.files.none { it.uri == uri } }
        val items = candidates.take((10 - current.files.size).coerceAtLeast(0)).map {
            NativeDraftFile(UUID.randomUUID().toString(), "附件", uri = it)
        }
        if (items.size < candidates.size) state.update { it.copy(error = "每条消息最多添加 10 个附件") }
        updateDraftExtras(identity) { it.copy(files = it.files + items) }
        items.forEach { uploadDraftFile(identity, it) }
    }

    /** Retry the same picked file while its URI is available to this process. */
    fun retryDraftFile(item: NativeDraftFile) {
        if (item.error.isNotBlank() && !state.value.submitting && !state.value.uncertain)
            uploadDraftFile(key(state.value.currentId), item)
    }

    /** Unlink a draft attachment without deleting a file referenced by an accepted message. */
    fun removeDraftFile(item: NativeDraftFile) {
        if (state.value.submitting || state.value.uncertain) return
        updateDraftExtras(key(state.value.currentId)) { it.copy(files = it.files.filterNot { file -> file.key == item.key }) }
        val file = item.file ?: return
        val api = accountGateway() ?: return
        viewModelScope.launch { releaseUnlinkedFile(api, file) }
    }

    /** Load available choices through the same settings and catalogs as the host. */
    suspend fun draftCapabilities(kind: String): List<MobileCapability> {
        val api = accountGateway() ?: throw IOException("主机未连接")
        if (kind == "tool" && !api.settings().values.optBoolean("tools_enabled")) return emptyList()
        return api.capabilities(kind)
    }

    /** Include or remove a skill or tool within the service's per-turn limits. */
    fun toggleDraftCapability(item: MobileCapability) {
        val current = state.value
        if (current.account == null || current.submitting || current.uncertain || current.currentArchived) return
        val matches: (MobileCapability) -> Boolean = { it.kind == item.kind && it.id == item.id }
        val selected = current.draftExtras.capabilities
        val limit = if (item.kind == "skill") 5 else 16
        if (selected.none(matches) && selected.count { it.kind == item.kind } >= limit) {
            state.update { it.copy(error = "每条消息最多可选 $limit 项${if (item.kind == "skill") "技能" else "工具"}") }
            return
        }
        updateDraftExtras(key(current.currentId)) {
            it.copy(capabilities = if (selected.any(matches)) selected.filterNot(matches) else selected + item)
        }
    }

    /** Keep upload failures attached to their own draft card for retry. */
    private fun uploadDraftFile(identity: String, item: NativeDraftFile) {
        val uri = item.uri ?: return
        val api = accountGateway() ?: return
        val epoch = accountEpoch
        var name = item.name
        val resolver = getApplication<Application>().contentResolver
        updateDraftExtras(identity) { value -> value.copy(files = value.files.map {
            if (it.key == item.key) it.copy(error = "") else it
        }) }
        viewModelScope.launch {
            val uploaded = try {
                val source = withContext(Dispatchers.IO) { describeNativeFile(resolver, uri) }
                name = source.name
                if (epoch != accountEpoch || gateway !== api) return@launch
                if (draftExtras(identity).files.none { it.key == item.key }) return@launch
                updateDraftExtras(identity) { value -> value.copy(files = value.files.map {
                    if (it.key == item.key) it.copy(name = name) else it
                }) }
                fileUploads.withPermit {
                    if (epoch != accountEpoch || gateway !== api || draftExtras(identity).files.none { it.key == item.key })
                        return@launch
                    item.copy(name = name, file = api.uploadFile(resolver, source), error = "")
                }
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                item.copy(name = name, error = failure.message ?: "上传失败，请重试")
            }
            if (epoch == accountEpoch && gateway === api) {
                if (draftExtras(identity).files.any { it.key == item.key }) updateDraftExtras(identity) { value ->
                    value.copy(files = value.files.map { if (it.key == item.key) uploaded else it })
                } else uploaded.file?.let { releaseUnlinkedFile(api, it) }
            }
        }
    }

    /** Cleanup is secondary to unlinking the local card and never discards draft state on failure. */
    private suspend fun releaseUnlinkedFile(api: NativeGateway, file: MobileFile) {
        try { api.unlinkFile(file) }
        catch (failure: Exception) { if (failure is CancellationException) throw failure }
    }

    /** Persist per-conversation reading positions in memory without writes on every scroll frame. */
    fun scrollPosition(id: String) = scroll[id]
    fun rememberScroll(id: String, index: Int, offset: Int) { scroll[id] = index to offset }

    /** Keep recent search results in memory for the current account. */
    fun searchSession(id: String): NativeSearchSession {
        val session = searchSessions.remove(id) ?: NativeSearchSession()
        searchSessions[id] = session
        if (searchSessions.size > 8) searchSessions.remove(searchSessions.keys.first())
        return session
    }

    /** Restore an interrupted task without replacing an already visible conversation. */
    fun setForeground(visible: Boolean) {
        if (foreground == visible) return
        foreground = visible
        if (visible) {
            val current = state.value
            val api = gateway
            if (current.account == null) {
                if (api == null && current.connection.address.isNotBlank()) connect()
            } else if (api != null && observationJob?.isActive != true) {
                when {
                    current.activeRun != null -> attachRun(api, current.currentId, current.activeRun)
                    current.uncertain || (current.currentId.isNotBlank() && current.newer == null &&
                        current.currentId !in pages) -> refresh()
                }
            }
        } else {
            observationJob?.cancel()
            olderJob?.cancel()
            state.update { it.copy(olderLoading = false) }
        }
    }

    /** Prefill only the last verified account name for this service origin. */
    private fun rememberedUsername(address: String): String {
        val previous = preferences.getString("last_account_service", "").orEmpty()
        return if (ServerAddress.sameOrigin(previous, address)) preferences.getString("last_account_username", "").orEmpty() else ""
    }

    /** Retain login when the address is unchanged and share the mode with the legacy Activity. */
    fun configure(address: String, sse: Boolean, web: Boolean, openWeb: () -> Unit) {
        val normalized = try { ServerAddress.normalize(address) }
        catch (error: IllegalArgumentException) { state.update { it.copy(error = error.message.orEmpty()) }; return }
        val previous = state.value.connection.address
        val changed = previous.isNotBlank() && !ServerAddress.sameOrigin(previous, normalized)
        connectionJob?.cancel()
        observationJob?.cancel()
        olderJob?.cancel()
        newerJob?.cancel()
        historySequence++
        pickerJob?.cancel()
        accountEpoch++
        state.value = NativeChatState(MobileConnection(normalized, sse), connecting = true,
            loginUsername = rememberedUsername(normalized), restoringSession = !web && rememberedUsername(normalized).isNotBlank())
        pages.clear(); scroll.clear()
        searchSessions.clear()
        draftExtrasByKey.clear()
        gateway = null
        preferences.edit().putString("service", normalized).putBoolean("use_sse", sse)
            .putString("interface_mode", if (web) "web" else "native").apply()
        connectionJob = viewModelScope.launch {
            if (changed) clearCookies()
            if (web) openWeb() else restoreConnection()
        }
    }

    fun connect() {
        if (state.value.connecting || state.value.connection.address.isBlank()) return
        state.update { it.copy(connecting = true, signingIn = false, error = "") }
        connectionJob = viewModelScope.launch { restoreConnection() }
    }

    private suspend fun restoreConnection() {
        state.update { it.copy(connecting = true, signingIn = false, error = "") }
        try {
            val api = NativeGateway(state.value.connection)
            api.verifyHost()
            gateway = api
            acceptAccount(api.session())
        } catch (error: GatewayFailure) {
            if (error.status == 401) clearAccount() else showError(error)
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            showError(error)
        } finally { state.update { it.copy(connecting = false, restoringSession = it.restoringSession && it.account != null) } }
    }

    fun login(username: String, password: String) {
        if (state.value.connecting || username.isBlank() || password.isBlank()) return
        val accountName = username.trim()
        val connection = state.value.connection
        state.update { it.copy(connecting = true, signingIn = true, loginUsername = accountName, error = "") }
        connectionJob = viewModelScope.launch {
            try {
                val api = gateway ?: NativeGateway(connection).also { it.verifyHost(); gateway = it }
                acceptAccount(api.login(accountName, password))
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                showError(error)
            } finally {
                if (state.value.connection == connection) state.update { it.copy(connecting = false, signingIn = false) }
            }
        }
    }

    fun logout() = perform {
        try { it.logout() } finally {
            clearCookies()
            clearAccount()
        }
    }

    private fun acceptAccount(account: MobileAccount) {
        accountEpoch++
        if (state.value.account?.id != account.id) searchSessions.clear()
        preferences.edit().putString("last_account_service", state.value.connection.address)
            .putString("last_account_username", account.username).apply()
        state.update { it.copy(account = account, loginUsername = account.username, error = "") }
        select("", persistView = false)
        refreshList(autoSelect = true)
        refreshPickerSettings()
    }

    private fun clearAccount() {
        accountEpoch++
        observationJob?.cancel()
        olderJob?.cancel()
        newerJob?.cancel()
        historySequence++
        pickerJob?.cancel()
        pages.clear(); scroll.clear()
        searchSessions.clear()
        draftExtrasByKey.clear()
        val connection = state.value.connection
        state.value = NativeChatState(connection, loginUsername = rememberedUsername(connection.address))
    }

    private suspend fun clearCookies() {
        suspendCancellableCoroutine { continuation ->
            CookieManager.getInstance().removeAllCookies {
                if (continuation.isActive) continuation.resume(Unit)
            }
        }
        withContext(Dispatchers.IO) { CookieManager.getInstance().flush() }
    }

    /** Refresh the recent drawer without changing the current conversation or archive view. */
    fun refreshList(autoSelect: Boolean = false) = perform {
        val epoch = accountEpoch
        val ticket = ++listSequence
        val choiceRevision = selectionRevision
        val openingView = viewRevision
        try {
            val list = it.conversations()
            if (epoch != accountEpoch || ticket != listSequence) return@perform
            state.update { current ->
                if (choiceRevision != selectionRevision || current.selectionSaving) {
                    val choices = current.conversations.associate { row -> row.id to row.selection }
                    current.copy(conversations = list.map { row -> choices[row.id]?.let { row.copy(selection = it) } ?: row })
                } else {
                    val active = list.firstOrNull { row -> row.id == current.currentId }
                    current.copy(conversations = list, selection = active?.selection ?: current.selection)
                }
            }
            if (!autoSelect || openingView != viewRevision || state.value.currentId.isNotBlank() || state.value.uncertain) return@perform
            val previous = drafts.getString(key("") + ":view", null)
            if (previous == "") return@perform
            val restored = list.firstOrNull { row -> row.id == previous }
                ?: previous?.let { id -> it.conversations(archived = true).firstOrNull { row -> row.id == id } }
            if (epoch != accountEpoch || ticket != listSequence || openingView != viewRevision) return@perform
            if (restored != null) select(restored.id, restored.takeIf(MobileConversation::archived))
            else if (state.value.draft.isBlank() && state.value.draftExtras == NativeDraftExtras())
                list.firstOrNull()?.let { row -> select(row.id) }
        } finally {
            if (autoSelect && epoch == accountEpoch) state.update { it.copy(restoringSession = false) }
        }
    }

    /** Remember the current conversation under the verified service and account identity. */
    private fun rememberView(id: String) {
        if (state.value.account != null) drafts.edit().putString(key("") + ":view", id).apply()
    }

    fun select(id: String, archived: MobileConversation? = null, persistView: Boolean = true) {
        viewRevision++
        if (persistView) rememberView(id)
        observationJob?.cancel()
        olderJob?.cancel()
        newerJob?.cancel()
        historySequence++
        rememberPage()
        val cached = pages[id]
        val waiting = pending(id)
        val conversation = archived ?: state.value.conversations.firstOrNull { row -> row.id == id }
        state.update { it.copy(currentId = id, messages = cached?.messages.orEmpty(), before = cached?.before,
            newer = null, historyAnchor = null, historyRequest = 0, newerLoading = false, archivedTitle = archived?.title,
            currentArchived = conversation?.archived ?: false, selection = conversation?.selection ?: MobileSelection(),
            loading = cached == null && id.isNotBlank(), olderLoading = false, activeRun = null, detached = false,
            error = "", draft = drafts.getString(key(id), "").orEmpty(), draftExtras = draftExtras(key(id)),
            optimistic = waiting?.let(::optimistic),
            uncertain = waiting != null) }
        if (id.isNotBlank() || waiting != null) refresh()
    }

    /** Refresh the account defaults after login or a return from the settings page. */
    fun refreshPickerSettings() {
        val api = gateway ?: return
        if (state.value.account == null || pickerJob?.isActive == true) return
        val epoch = accountEpoch
        state.update { it.copy(pickerLoading = true, pickerError = "") }
        pickerJob = viewModelScope.launch {
            try {
                val result = api.pickerSettings()
                if (epoch == accountEpoch) state.update { it.copy(pickerSettings = result, theme = result.theme) }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (epoch == accountEpoch) {
                    if (error is GatewayFailure && error.status == 401) showError(error)
                    else state.update { it.copy(pickerError = "未能读取人格和模型设置，请重试") }
                }
            } finally {
                if (epoch == accountEpoch) state.update { it.copy(pickerLoading = false) }
            }
        }
    }

    /** Discover models for the profile displayed in the active selector. */
    suspend fun discoverModels(profile: MobileProfile): List<MobileModelGroup> =
        gateway?.modelGroups(profile) ?: throw IOException("主机未连接")

    fun choosePersona(persona: String) = saveChoice({ it.copy(personaId = persona) }) { api, id ->
        api.choosePersona(id, persona)
    }

    fun chooseModel(connection: String, model: String) = saveChoice({ it.copy(connectionId = connection, model = model) }) { api, id ->
        api.chooseModel(id, connection, model)
    }

    /** Retain the saved folder and change only whether later replies use it. */
    fun chooseWorkspaceActive(enabled: Boolean) {
        val current = state.value
        if (current.account?.admin != true || current.currentId.isBlank() || current.selection.workspacePath.isBlank()) return
        saveChoice({ it.copy(workspacePaused = !enabled) }) { api, id -> api.chooseWorkspaceActive(id, enabled) }
    }

    /** A new conversation keeps its choice locally until submitted. Existing ones update only their own row. */
    private fun saveChoice(draft: (MobileSelection) -> MobileSelection,
                           save: suspend (NativeGateway, String) -> MobileConversation) {
        val initial = state.value
        val api = gateway ?: return
        if (initial.loading || initial.submitting || initial.selectionSaving || initial.currentArchived) return
        val id = initial.currentId
        if (id.isBlank()) {
            state.update { it.copy(selection = draft(it.selection)) }
            return
        }
        val epoch = accountEpoch
        selectionRevision++
        state.update { it.copy(selectionSaving = true, error = "") }
        viewModelScope.launch {
            try {
                val result = save(api, id)
                if (epoch != accountEpoch) return@launch
                state.update { current -> current.copy(
                    conversations = current.conversations.map { row -> if (row.id == id) result else row },
                    selection = if (current.currentId == id) result.selection else current.selection,
                ) }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (epoch == accountEpoch && state.value.currentId == id) showError(error)
            } finally {
                if (epoch == accountEpoch) {
                    selectionRevision++
                    state.update { it.copy(selectionSaving = false) }
                }
            }
        }
    }

    /** Return the current account gateway so temporary panels use the same session. */
    fun accountGateway(): NativeGateway? = gateway.takeIf { state.value.account != null }

    /** Update the active UI identity and theme after a successful account or preference save. */
    fun applyAccount(account: MobileAccount) {
        state.update { if (it.account?.id == account.id) it.copy(account = account) else it }
    }

    fun applyTheme(theme: String) { state.update { it.copy(theme = theme) } }

    /** Replace the visible history with a server window after a search jump. */
    suspend fun jumpTo(conversation: String, message: String): Boolean {
        val api = accountGateway() ?: return false
        val ticket = historySequence
        val window = api.messageWindow(conversation, message)
        coroutineContext.ensureActive()
        if (ticket != historySequence || accountGateway() !== api || state.value.currentId != conversation) return false
        if (window.messages.none { it.id == message }) throw IOException("这条消息已不存在，请重新搜索")
        historySequence++
        olderJob?.cancel()
        newerJob?.cancel()
        state.update { it.copy(messages = window.messages, before = window.before, newer = window.newer,
            historyAnchor = message, historyRequest = it.historyRequest + 1, loading = false,
            olderLoading = false, newerLoading = false, error = "") }
        return true
    }

    /** Extend the history toward the present without discarding the rows already read. */
    fun newer() {
        val current = state.value
        val cursor = current.newer ?: return
        val api = gateway ?: return
        if (current.newerLoading) return
        val ticket = historySequence
        state.update { it.copy(newerLoading = true) }
        newerJob = viewModelScope.launch {
            try {
                val window = api.messageWindow(current.currentId, cursor, after = true)
                if (ticket == historySequence) {
                    state.update { it.copy(messages = merge(it.messages, window.messages), newer = window.newer, newerLoading = false) }
                    if (window.newer == null) refresh()
                }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (ticket == historySequence) showError(error)
            } finally {
                if (ticket == historySequence) state.update { it.copy(newerLoading = false) }
            }
        }
    }

    /** Refresh exactly the current conversation and finish the button feedback independently of streaming. */
    fun refreshManually(onComplete: (Boolean?) -> Unit) {
        if (state.value.newer != null) latest(onComplete) else refresh(onComplete)
    }

    /** Discard the search window and load the real latest page. */
    fun latest(onComplete: ((Boolean?) -> Unit)? = null) {
        if (state.value.submitting) { onComplete?.invoke(null); return }
        historySequence++
        olderJob?.cancel()
        newerJob?.cancel()
        state.update { it.copy(historyAnchor = null, historyRequest = it.historyRequest + 1,
            newer = null, olderLoading = false, newerLoading = false, messages = emptyList(), before = null, loading = true) }
        refresh(onComplete)
    }

    /** Reconcile the visible page and attach only to its active task, with stale responses ignored. */
    fun refresh(onComplete: ((Boolean?) -> Unit)? = null) {
        val api = gateway
        val id = state.value.currentId
        if (api == null || state.value.account == null || !foreground || state.value.submitting) {
            onComplete?.invoke(null)
            return
        }
        var reported = false
        /** Complete only the first relevant sync or recovery result for a manual request. */
        fun finish(result: Boolean?) {
            if (reported) return
            reported = true
            onComplete?.invoke(result)
        }
        if (state.value.uncertain) {
            val payload = pending(id)
            if (payload != null) perform { current ->
                try {
                    val result = current.submitted(payload.id)
                    if (gateway !== current || pending(id)?.id != payload.id) {
                        if (id.isBlank()) finish(null)
                        return@perform
                    }
                    if (result == null) {
                        if (id.isBlank()) finish(true)
                        return@perform
                    }
                    savePending(id, null)
                    clearSentDraft(id, payload)
                    finish(true)
                    acceptResult(id, result)
                } catch (failure: Exception) {
                    if (id.isBlank()) finish(if (failure is CancellationException) null else false)
                    throw failure
                }
            }
            if (id.isBlank() && payload != null) return
        }
        if (id.isBlank()) {
            finish(null)
            return
        }
        observationJob?.cancel()
        val revision = ++generation
        observationJob = viewModelScope.launch {
            try {
                supervisorScope {
                    val currentPage = async { api.messages(id) }
                    val running = async { api.activeRun(id) }
                    val page = currentPage.await()
                    if (state.value.currentId != id || revision != generation) return@supervisorScope
                    applyPage(page)
                    val run = running.await()
                    if (revision != generation) return@supervisorScope
                    state.update { it.copy(activeRun = run, detached = false, error = "") }
                    finish(true)
                    if (run != null) observe(api, id, run)
                }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (revision == generation && state.value.currentId == id) {
                    finish(false)
                    showError(error)
                    state.update { it.copy(detached = it.activeRun != null) }
                }
            } finally {
                finish(null)
                if (revision == generation && state.value.currentId == id) state.update { it.copy(loading = false) }
            }
        }
    }

    fun older() {
        val current = state.value
        val before = current.before ?: return
        val api = gateway ?: return
        if (current.olderLoading) return
        state.update { it.copy(olderLoading = true) }
        val revision = historySequence
        olderJob = viewModelScope.launch {
            try {
                val page = api.messages(current.currentId, before)
                if (revision == historySequence && state.value.currentId == current.currentId)
                    state.update { it.copy(messages = (page.messages + it.messages).distinctBy(MobileMessage::id), before = page.before) }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (revision == historySequence) showError(error)
            } finally {
                if (revision == historySequence) state.update { it.copy(olderLoading = false) }
            }
        }
    }

    /** Do not issue automatic POST retries. Replaying an uncertain send uses the original request identity. */
    fun send(retry: Boolean = false) {
        val current = state.value
        if (current.account == null || current.submitting || current.selectionSaving || current.activeRun != null || current.currentArchived) return
        val id = current.currentId
        if (!retry && current.draftExtras.files.any { it.file == null }) return
        val payload = if (retry) pending(id) else Pending(UUID.randomUUID().toString(), current.draft.trim(), selection = current.selection,
            files = current.draftExtras.readyFiles, capabilities = current.draftExtras.capabilities)
        if (payload == null || (payload.text.isBlank() && payload.files.isEmpty()) || (current.uncertain && !retry)) return
        if (System.currentTimeMillis() - payload.created > 6 * 24 * 60 * 60 * 1000L) {
            state.update { it.copy(error = "这次发送记录已过期，请先刷新确认主机记录") }
            return
        }
        savePending(id, payload)
        state.update { it.copy(submitting = true, optimistic = optimistic(payload), uncertain = false, error = "") }
        val epoch = accountEpoch
        perform { api ->
            try {
                val result = api.submit(id, MobileTurnDraft(payload.text, payload.files, payload.capabilities),
                    payload.id, payload.selection, payload.legacyMemory)
                if (accountEpoch != epoch) return@perform
                savePending(id, null)
                clearSentDraft(id, payload)
                acceptResult(id, result)
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (accountEpoch != epoch) return@perform
                val uncertain = error !is GatewayFailure || error.status >= 500 || error.status == 409
                if (!uncertain) savePending(id, null)
                if (state.value.currentId == id) state.update {
                    it.copy(uncertain = uncertain, optimistic = if (uncertain) it.optimistic else null)
                }
                throw error
            } finally {
                if (accountEpoch == epoch) state.update { it.copy(submitting = false) }
            }
        }
    }

    /** Clear only the draft entries used by the accepted request. */
    private fun clearSentDraft(id: String, payload: Pending) {
        val identity = key(id)
        if (drafts.getString(identity, "").orEmpty().trim() == payload.text) drafts.edit().remove(identity).apply()
        updateDraftExtras(identity) { value -> value.copy(
            files = value.files.filterNot { it.file in payload.files },
            capabilities = value.capabilities.filterNot { item -> payload.capabilities.any { it.kind == item.kind && it.id == item.id } },
        ) }
    }

    /** Show the same file cards and references during the send acknowledgement. */
    private fun optimistic(value: Pending) = MobileMessage(value.id, "user", value.text, "pending",
        files = value.files, capabilities = value.capabilities)

    /** Stop the visible reply before presenting the user-message editor. */
    suspend fun pauseForEdit(conversation: String): Boolean {
        val api = gateway ?: return false
        val active = state.value.activeRun ?: return state.value.currentId == conversation
        api.stop(active.id)
        if (gateway !== api || state.value.currentId != conversation) return false
        val running = api.activeRun(conversation)
        if (gateway !== api || state.value.currentId != conversation) return false
        if (running != null) return false
        state.update { it.copy(activeRun = null) }
        refresh()
        return true
    }

    /** Delete full turns through the same source-aware service as desktop. */
    suspend fun removeTurns(conversation: String, turns: Set<String>) {
        val api = gateway ?: return
        val epoch = accountEpoch
        val removed = api.deleteTurns(conversation, turns)
        if (epoch != accountEpoch || gateway !== api) return
        pages.remove(conversation)
        if (state.value.currentId == conversation) {
            historySequence++
            olderJob?.cancel()
            newerJob?.cancel()
            val current = state.value
            val rows = current.messages.filterNot { it.id in removed || it.turnId in turns }
            state.update { it.copy(messages = rows,
                before = rows.firstOrNull()?.id?.takeIf { _ -> it.before != null },
                newer = rows.lastOrNull()?.id?.takeIf { _ -> it.newer != null },
                activeRun = it.activeRun?.takeUnless { run -> run.messageId in removed },
                olderLoading = false, newerLoading = false, error = "") }
            if (rows.isEmpty() && current.newer != null) latest() else refresh()
        }
        refreshList()
    }

    /** Apply the accepted replacement before observing the new reply. */
    fun editMessage(message: MobileMessage, text: String?) {
        val id = state.value.currentId
        if (state.value.submitting || id.isBlank() || state.value.activeRun != null) return
        state.update { it.copy(submitting = true, error = "") }
        val epoch = accountEpoch
        perform {
            try {
                val response = it.regenerate(id, message.id, text)
                if (accountEpoch == epoch) {
                    val result = response.copy(replaceUserId = response.replaceUserId ?: message.id.takeIf { text != null })
                    if (state.value.currentId == id) {
                        historySequence++
                        olderJob?.cancel()
                        newerJob?.cancel()
                    } else if (result.replaceUserId != null) {
                        scroll.remove(id)
                    }
                    acceptResult(id, result, regenerated = true)
                }
            } finally { if (accountEpoch == epoch) state.update { current -> current.copy(submitting = false) } }
        }
    }

    private fun acceptResult(previousId: String, result: MobileSubmission, regenerated: Boolean = false) {
        val id = result.conversation.id
        val cached = pages[id] ?: MobilePage(emptyList(), null)
        val page = acceptedPage(cached, result)
        if (state.value.currentId == previousId) {
            observationJob?.cancel()
            generation++
            state.update {
                val visible = if (it.newer != null && result.replaceUserId == null) page
                    else acceptedPage(MobilePage(it.messages, it.before), result)
                it.copy(currentId = id, currentArchived = result.conversation.archived, selection = result.conversation.selection,
                    messages = visible.messages, before = visible.before,
                    loading = if (regenerated) false else it.loading,
                    olderLoading = if (regenerated) false else it.olderLoading,
                    newerLoading = if (regenerated) false else it.newerLoading,
                    historyRequest = it.historyRequest + if (result.replaceUserId != null) 1 else 0,
                    newer = null, historyAnchor = null,
                    draft = drafts.getString(key(previousId), "").orEmpty().takeIf { _ -> previousId == id }.orEmpty(),
                    draftExtras = draftExtras(key(id)),
                    optimistic = null, uncertain = false, activeRun = result.run.takeIf(MobileRun::active), detached = false)
            }
            rememberView(id)
            rememberPage()
            if (foreground && result.run.active) {
                val api = gateway ?: return
                attachRun(api, id, result.run)
            }
        } else rememberPage(id, page)
        state.update { current ->
            val list = current.conversations.filterNot { it.id == id }
            current.copy(conversations = (list + result.conversation)
                .sortedByDescending(MobileConversation::pinned).let { ordered ->
                    val group = ordered.filter { it.pinned == result.conversation.pinned && it.id != id }
                    if (result.conversation.pinned) listOf(result.conversation) + group + ordered.filterNot { it.pinned }
                    else ordered.filter { it.pinned } + result.conversation + group
                })
        }
        refreshList()
    }

    /** Attach to a known server run directly, including after the Android activity resumes. */
    private fun attachRun(api: NativeGateway, id: String, run: MobileRun) {
        val epoch = accountEpoch
        observationJob = viewModelScope.launch {
            try {
                state.update { it.copy(detached = false) }
                observe(api, id, run)
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (epoch == accountEpoch && state.value.currentId == id) {
                    showError(error)
                    state.update { it.copy(detached = it.activeRun != null) }
                }
            }
        }
    }

    private suspend fun observe(api: NativeGateway, id: String, run: MobileRun) {
        api.updates(run.id).collect { update ->
            if (state.value.currentId != id || state.value.activeRun?.id != run.id) return@collect
            when (update) {
                is MobileUpdate.Snapshot -> state.update { current ->
                    val visible = MobilePage(current.messages, current.before)
                    val page = if (current.newer == null) mergeSnapshot(visible, update.messages)
                        else visible.copy(messages = merge(current.messages,
                            update.messages.filter { incoming -> current.messages.any { it.id == incoming.id } }))
                    current.copy(messages = page.messages, before = page.before)
                }
                is MobileUpdate.Text -> state.update {
                    it.copy(messages = it.messages.map { message ->
                        if (message.id != update.messageId.ifBlank { run.messageId }) message
                        else when (update.type) {
                            "text" -> message.copy(content = message.content + update.value, status = "running")
                            "reset" -> message.copy(content = update.value)
                            "reasoning" -> message.copy(reasoning = message.reasoning + update.value)
                            else -> message.copy(error = update.value)
                        }
                    })
                }
                is MobileUpdate.Tool -> state.update { current ->
                    current.copy(messages = current.messages.map { message ->
                        if (message.id != update.messageId.ifBlank { run.messageId }) message
                        else message.copy(
                            activities = if (update.activity.text.isBlank()) message.activities else message.activities + update.activity,
                            files = (message.files + update.files).asReversed().distinctBy { file ->
                                if (file.attachment) file.id else file.outputKey.ifBlank { file.name }
                            }.asReversed(),
                        )
                    })
                }
                is MobileUpdate.Done -> {
                    state.update { it.copy(activeRun = null, detached = false,
                        messages = it.messages.map { row -> if (row.id == run.messageId) row.copy(status = update.status, usage = update.usage ?: row.usage,
                            duration = update.duration ?: row.duration) else row }) }
                    rememberPage()
                }
            }
        }
        if (state.value.currentId == id && state.value.activeRun == null) {
            applyPage(api.messages(id))
            refreshList()
        }
    }

    fun stop() {
        val run = state.value.activeRun ?: return
        val id = state.value.currentId
        perform { api ->
            api.stop(run.id)
            if (state.value.currentId == id && state.value.activeRun?.id == run.id) refresh()
        }
    }

    fun editConversation(id: String, field: String, value: Any) = perform {
        it.editConversation(id, field, value)
        if (field == "archive" && state.value.currentId == id) select("")
        refreshList()
    }

    /** Remove a conversation, optionally including the files previewed by the user. */
    fun deleteConversation(id: String, cleanupToken: String? = null) = perform {
        val skipped = it.deleteConversation(id, cleanupToken)
        invalidateConversation(id)
        refreshList()
        if (skipped) throw IOException("对话已删除，部分生成文件因发生变化或无法访问而保留。")
    }

    /** Drop local state after the host confirms deletion, including from the archives page. */
    fun invalidateConversation(id: String) {
        if (state.value.currentId == id) select("")
        pages.remove(id)
        scroll.remove(id)
        searchSessions.remove(id)
        savePending(id, null)
        val identity = key(id)
        draftExtrasByKey.remove(identity)
        drafts.edit().remove(identity).remove("$identity:extras").apply()
    }

    /** Replace server messages by identity and keep any previously paged portion of the history. */
    private fun applyPage(page: MobilePage) {
        state.update {
            if (it.newer != null) return@update it.copy(loading = false)
            val overlap = it.messages.indexOfFirst { row -> page.messages.any { incoming -> incoming.id == row.id } }
            it.copy(messages = it.messages.take(overlap.coerceAtLeast(0)) + page.messages,
                before = if (overlap > 0) it.before else page.before, loading = false)
        }
        rememberPage()
    }

    private fun merge(old: List<MobileMessage>, latest: List<MobileMessage>): List<MobileMessage> {
        val updated = latest.associateBy(MobileMessage::id)
        val known = old.mapTo(mutableSetOf(), MobileMessage::id)
        return old.map { updated[it.id] ?: it } + latest.filter { it.id !in known }
    }

    /** Keep the loaded prefix before the replaced turn and append the server's ordered result. */
    private fun acceptedPage(current: MobilePage, result: MobileSubmission): MobilePage {
        val replaced = result.replaceUserId
            ?: return MobilePage(merge(current.messages, result.page.messages), current.before ?: result.page.before)
        val cut = current.messages.indexOfFirst { it.id == replaced }
        if (cut <= 0 || result.page.messages.firstOrNull()?.id != replaced) return result.page
        return MobilePage(current.messages.take(cut) + result.page.messages, current.before)
    }

    /** Run snapshots can start earlier than the two messages returned at acceptance. */
    private fun mergeSnapshot(current: MobilePage, latest: List<MobileMessage>): MobilePage {
        val incomingIds = latest.mapTo(mutableSetOf(), MobileMessage::id)
        val overlap = current.messages.indexOfFirst { it.id in incomingIds }
        if (overlap < 0) return current.copy(messages = merge(current.messages, latest))
        val messages = current.messages.take(overlap) + latest
        return MobilePage(messages, current.before?.let { messages.first().id })
    }

    private fun rememberPage() {
        val current = state.value
        if (current.currentId.isNotBlank() && !current.loading && current.newer == null)
            rememberPage(current.currentId, MobilePage(current.messages, current.before))
    }

    private fun rememberPage(id: String, page: MobilePage) {
        pages.remove(id)
        pages[id] = page
        if (pages.size > 12) {
            val oldest = pages.keys.first()
            pages.remove(oldest); scroll.remove(oldest)
        }
    }

    private fun perform(action: suspend (NativeGateway) -> Unit) {
        val api = gateway ?: return
        val epoch = accountEpoch
        viewModelScope.launch {
            try { action(api) }
            catch (error: Exception) {
                if (error is CancellationException) throw error
                if (epoch == accountEpoch) showError(error)
            }
        }
    }

    private fun showError(error: Exception) {
        if (error is GatewayFailure && error.status == 401 && state.value.account != null) clearAccount()
        state.update { it.copy(error = if (error is GatewayFailure) error.message.orEmpty()
            else if (error is IOException) "连接暂时中断，请刷新或重试" else "未能处理主机响应，请稍后重试") }
    }
}
