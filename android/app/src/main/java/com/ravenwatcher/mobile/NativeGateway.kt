package com.ravenwatcher.mobile

import android.content.ContentResolver
import android.webkit.CookieManager
import java.io.IOException
import java.io.OutputStream
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.buffer
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Headers
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.RequestBody
import okio.BufferedSink
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener

internal data class MobileConnection(val address: String, val sse: Boolean)
internal data class MobileAccount(val id: String, val name: String, val username: String, val admin: Boolean, val moderation: Boolean)
internal data class MobileSearchHit(val id: String, val role: String, val date: String, val excerpt: String)
internal data class MobileSearchPage(val hits: List<MobileSearchHit>, val next: String?)
internal data class MobileFile(val id: String, val name: String, val mime: String, val attachment: Boolean, val outputKey: String = "") {
    val path get() = "/api/" + (if (attachment) "chat-attachments/" else "tool-artifacts/") + id.segment()
    val original get() = if (attachment) "$path/content" else path
}
internal data class MobileCapability(val kind: String, val id: String, val name: String, val description: String = "") {
    /** Encode the stable identity used by the host and saved messages. */
    fun json() = JSONObject().put("kind", kind).put("id", id).put("name", name)
}
internal data class MobileTurnDraft(val text: String, val files: List<MobileFile>, val capabilities: List<MobileCapability>)
internal data class MobileSettings(val values: JSONObject, val revisions: JSONObject)
internal data class MobileSelection(
    val personaId: String = "", val connectionId: String = "", val model: String = "",
    val workspacePath: String = "", val workspacePaused: Boolean = false,
)
internal data class MobileConversation(
    val id: String, val title: String, val pinned: Boolean, val archived: Boolean, val selection: MobileSelection,
)
internal data class MobilePersona(val id: String, val name: String, val connectionId: String, val model: String)
internal data class MobileProfile(val id: String, val name: String, val model: String, val baseUrl: String, val timeout: Int)
internal data class MobileModelGroup(val label: String, val models: List<String>)
internal data class MobilePickerSettings(
    val personas: List<MobilePersona>,
    val profiles: List<MobileProfile>,
    val defaultPersona: String,
    val activeConnection: String,
    val theme: String,
    val welcomeMessage: String, val assistantName: String = "",
)
internal data class MobileTokenUsage(val total: Long?, val partial: Boolean, val details: List<Pair<String, Long>>)
internal data class MobileExtractionResult(val text: String, val action: String, val reason: String)
internal data class MobileExtraction(val id: String, val mode: String, val status: String, val count: Int, val error: String,
                                     val automatic: Boolean, val added: Int, val updated: Int, val reused: Int,
                                     val results: List<MobileExtractionResult>)

internal data class MobileMessage(
    val id: String, val role: String, val content: String, val status: String,
    val reasoning: String = "", val error: String = "", val assistant: String = "",
    val createdAt: String = "", val activities: List<MobileTaskActivity> = emptyList(), val files: List<MobileFile> = emptyList(),
    val turnUserId: String = "", val extractionAvailable: Boolean = false, val usage: MobileTokenUsage? = null,
    val duration: Long? = null, val capabilities: List<MobileCapability> = emptyList(), val startedAt: String = "",
) {
    val turnId: String get() = turnUserId.ifBlank { if (role == "user") id else "" }
}
internal data class MobilePage(val messages: List<MobileMessage>, val before: String?, val newer: String? = null)
internal data class MobileRun(val id: String, val messageId: String, val status: String) {
    val active get() = status == "pending" || status == "running"
}
internal data class MobileSubmission(
    val conversation: MobileConversation,
    val page: MobilePage,
    val run: MobileRun,
    /** User message kept in place when the server replaces the rest of its turn. */
    val replaceUserId: String?,
)

internal sealed interface MobileUpdate {
    data class Snapshot(val messages: List<MobileMessage>) : MobileUpdate
    data class Text(val messageId: String, val type: String, val value: String) : MobileUpdate
    data class Tool(val messageId: String, val activity: MobileTaskActivity, val files: List<MobileFile>) : MobileUpdate
    data class Done(val status: String, val usage: MobileTokenUsage? = null, val duration: Long? = null) : MobileUpdate
}

internal class GatewayFailure(val status: Int, message: String) : IOException(message)

/** Reuses the gateway's account and CSRF contract, with WebView cookies scoped to the configured host. */
internal class NativeGateway(connection: MobileConnection) {
    private val base = connection.address.toHttpUrl()
    private val cookies = CookieManager.getInstance()
    private var csrf = ""
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS).build()
    private val slowClient = client.newBuilder().readTimeout(620, TimeUnit.SECONDS).build()
    private val json = "application/json; charset=utf-8".toMediaType()
    private val sse = connection.sse

    private fun endpoint(path: String, query: Map<String, String> = emptyMap()): HttpUrl =
        base.resolve(path)!!.newBuilder().apply { query.forEach { (key, value) -> addQueryParameter(key, value) } }.build()

    private fun request(path: String, method: String = "GET", body: JSONObject? = null,
                        query: Map<String, String> = emptyMap(), events: Boolean = false, revision: String? = null): Request {
        val url = endpoint(path, query)
        return Request.Builder().url(url).apply {
            cookies.getCookie(url.toString())?.let { header("Cookie", it) }
            header("X-Raven-CSRF", csrf)
            if (revision != null) header("X-Raven-Revision", revision)
            header("Accept", if (events) "text/event-stream" else "application/json")
            method(method, if (method in setOf("POST", "PUT")) (body ?: JSONObject()).toString().toRequestBody(json) else null)
        }.build()
    }

    /** Read and close the upstream result on OkHttp's worker, cancelling its call with the owning coroutine. */
    private suspend fun execute(request: Request, slow: Boolean = false): Pair<String, Headers> =
        suspendCancellableCoroutine { continuation ->
            val call = (if (slow) slowClient else client).newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, error: IOException) {
                    if (continuation.isActive) continuation.resumeWithException(error)
                }
                override fun onResponse(call: Call, response: Response) {
                    try {
                        response.use {
                            val text = it.body?.string().orEmpty()
                            if (!it.isSuccessful) throw failure(it.code, text)
                            if (continuation.isActive) continuation.resume(text to it.headers)
                        }
                    } catch (error: Exception) {
                        if (continuation.isActive) continuation.resumeWithException(error)
                    }
                }
            })
        }

    private suspend fun read(path: String, method: String = "GET", body: JSONObject? = null,
                             query: Map<String, String> = emptyMap()): Any {
        val (text, received) = execute(request(path, method, body, query))
        if (path == "/remote/login" || path == "/remote/logout") {
            withContext(Dispatchers.Main.immediate) {
                for (cookie in received.values("Set-Cookie")) suspendCancellableCoroutine { continuation ->
                    cookies.setCookie(endpoint(path).toString(), cookie) {
                        if (continuation.isActive) continuation.resume(Unit)
                    }
                }
            }
            withContext(Dispatchers.IO) { cookies.flush() }
        }
        return if (text.isBlank()) JSONObject.NULL else JSONTokener(text).nextValue()
    }

    suspend fun session(): MobileAccount {
        val value = read("/remote/session") as JSONObject
        csrf = value.getString("csrf")
        val account = value.optJSONObject("account") ?: throw GatewayFailure(409, "主机尚未启用账号体系，请使用网页兼容模式")
        return account(account)
    }

    /** Parse public account metadata shared by the session and account settings. */
    private fun account(value: JSONObject): MobileAccount = MobileAccount(value.getString("id"),
        value.optString("name").ifBlank { value.optString("username") }, value.optString("username"),
        value.optBoolean("admin"), value.optBoolean("moderationEnabled"))

    /** Load account settings with domain revisions for concurrent desktop edits. */
    suspend fun settings(): MobileSettings {
        val (body, headers) = execute(request("/api/settings"))
        return MobileSettings(JSONObject(body), JSONObject(headers["X-Raven-Revisions"] ?: "{}"))
    }

    /** Save only the supplied domain with the revision captured when opening its editor. */
    suspend fun writeSettings(path: String, method: String, body: JSONObject, revision: String): Pair<JSONObject, String> =
        savedSettings(request(path, method, body, revision = revision))

    /** Save RPC-backed preferences and capture the exact revision returned by the committed response. */
    suspend fun writeSettingsRpc(command: String, params: JSONObject, revision: String): Pair<JSONObject, String> =
        savedSettings(request("/remote/rpc", "POST", JSONObject().put("command", command).put("params", params), revision = revision))

    private suspend fun savedSettings(request: Request): Pair<JSONObject, String> {
        val (body, headers) = execute(request, slow = true)
        return JSONObject(body) to headers["X-Raven-Revision"].orEmpty()
    }

    /** Use the host's existing whitelisted RPC for providers and search engines. */
    suspend fun settingsRpc(command: String, params: JSONObject): Any {
        val req = request("/remote/rpc", "POST", JSONObject().put("command", command).put("params", params))
        val (body) = execute(req, slow = true)
        return JSONTokener(body).nextValue()
    }

    suspend fun updateAccount(body: JSONObject): MobileAccount = account(read("/remote/account", "POST", body) as JSONObject)
    /** Search saved questions or answers within one conversation. */
    suspend fun search(id: String, query: String, answers: Boolean, questions: Boolean, before: String?): MobileSearchPage {
        val params = mapOf("conversation_id" to id, "query" to query, "answers" to answers.toString(), "questions" to questions.toString()) +
            if (before == null) emptyMap() else mapOf("before" to before)
        val data = read("/api/chat-search", query = params) as JSONObject
        return MobileSearchPage(data.optJSONArray("items").objects {
            MobileSearchHit(it.getString("message_id"), it.getString("role"), it.optString("created_at"), it.optString("excerpt"))
        }, data.optString("next_cursor").takeIf { !data.isNull("next_cursor") && it.isNotBlank() })
    }

    /** Load a contiguous window centered on a message, or advance from its last row. */
    suspend fun messageWindow(id: String, anchor: String, after: Boolean = false, limit: Int = 10): MobilePage =
        page(read("/api/conversations/${id.segment()}/message-window", query =
            mapOf("anchor" to anchor, "after" to after.toString(), "limit" to limit.toString())) as JSONObject)

    /** Stream authenticated bytes directly to the caller's private preview or selected destination. */
    suspend fun download(path: String, query: Map<String, String> = emptyMap(), limit: Long, sink: () -> OutputStream): String =
        suspendCancellableCoroutine { continuation ->
            val call = client.newCall(request(path, query = query).newBuilder().header("Accept", "*/*").build())
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, error: IOException) {
                    if (continuation.isActive) continuation.resumeWithException(error)
                }
                override fun onResponse(call: Call, response: Response) {
                    try {
                        response.use {
                            val body = it.body ?: throw IOException("文件没有内容")
                            if (!it.isSuccessful) throw failure(it.code, body.string())
                            if (body.contentLength() > limit) throw IOException("文件超过预览或下载大小限制")
                            sink().use { output ->
                                val buffer = ByteArray(32 * 1024)
                                var total = 0L
                                body.byteStream().use { input ->
                                    while (true) {
                                        val count = input.read(buffer)
                                        if (count == -1) break
                                        total += count
                                        if (total > limit) throw IOException("文件超过预览或下载大小限制")
                                        output.write(buffer, 0, count)
                                    }
                                }
                            }
                            if (continuation.isActive) continuation.resume(it.header("Content-Type").orEmpty())
                        }
                    } catch (failure: Exception) {
                        if (continuation.isActive) continuation.resumeWithException(failure)
                    }
                }
            })
        }

    suspend fun fileText(file: MobileFile): JSONObject = read("${file.path}/preview") as JSONObject

    /** Read a bounded worksheet page from either authenticated file route. */
    suspend fun fileGrid(file: MobileFile, page: NativeGridRequest): NativeGridPage = withContext(Dispatchers.Default) {
        val query = mapOf("sheet" to page.sheet.toString(), "offset" to page.offset.toString())
        val payload = read("${file.path}/layout", query = query) as? JSONObject
            ?: throw IOException("主服务未返回表格预览")
        decodeNativeGridPage(payload)
    }

    /** Upload a single selected URI through the authenticated attachment endpoint. */
    suspend fun uploadFile(resolver: ContentResolver, source: NativePickedFile): MobileFile {
        val maximum = if (isNativeImage(source.name, source.mime)) 10L * 1024 * 1024 else 40L * 1024 * 1024 - 4096
        if (source.size > maximum) throw IOException("附件大小超过手机上传限制")
        val content = object : RequestBody() {
            override fun contentType() = source.mime.toMediaType()
            override fun contentLength() = source.size
            override fun writeTo(sink: BufferedSink) {
                (resolver.openInputStream(source.uri) ?: throw IOException("无法读取选中的文件")).use { input ->
                    val buffer = ByteArray(64 * 1024)
                    var total = 0L
                    while (true) {
                        val count = input.read(buffer)
                        if (count < 0) break
                        total += count
                        if (total > maximum) throw IOException("附件大小超过手机上传限制")
                        sink.write(buffer, 0, count)
                    }
                }
            }
        }
        val multipart = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", source.name, content).build()
        val (body, _) = execute(request("/api/chat-attachments").newBuilder().post(multipart).build(), slow = true)
        return nativeFile(JSONObject(body), attachment = true)
    }

    /** Reclaim an unlinked file through the host's reference-aware cleanup. */
    suspend fun unlinkFile(file: MobileFile) {
        read(file.path, "DELETE")
    }

    /** Read enabled skill or tool choices using the account's existing catalog. */
    suspend fun capabilities(kind: String): List<MobileCapability> {
        val endpoint = if (kind == "skill") "/api/skills" else "/api/tools"
        return (read(endpoint) as JSONArray).objects { item ->
            val id = item.optString(if (kind == "skill") "id" else "name")
            MobileCapability(kind, id.takeIf { item.optBoolean("enabled") }.orEmpty(),
                item.optString("name"), item.optString("description"))
        }.filter { it.id.isNotBlank() }
    }

    suspend fun verifyHost() {
        val health = read("/remote/health") as? JSONObject
        if (health?.optString("service") != "raven-watcher" || health.optInt("mobileApi") != 1)
            throw GatewayFailure(409, "主机版本暂不支持原生聊天，请升级主机或切换网页兼容模式")
    }

    suspend fun login(username: String, password: String): MobileAccount {
        read("/remote/login", "POST", JSONObject().put("username", username).put("password", password))
        return session()
    }

    suspend fun logout() { read("/remote/logout", "POST"); csrf = "" }

    suspend fun conversations(archived: Boolean = false): List<MobileConversation> =
        (read(if (archived) "/api/conversations/archived" else "/api/conversations") as JSONArray).objects(::conversation)

    /** Read the public account settings used by the chat header and welcome view. */
    suspend fun pickerSettings(): MobilePickerSettings {
        val value = read("/api/settings") as JSONObject
        return MobilePickerSettings(value.optJSONArray("personas").objects {
            MobilePersona(it.getString("id"), it.getString("name"), it.optString("connection_id"), it.optString("model"))
        }, value.optJSONArray("connections").objects {
            MobileProfile(it.getString("id"), it.getString("name"), it.optString("model"), it.getString("base_url"), it.optInt("timeout", 120))
        }, value.optString("default_persona_id"), value.optString("active_connection_id"),
            value.optString("theme", "light"), value.optionalText("welcome_message"),
            value.optJSONObject("persona")?.optString("assistant_name").orEmpty())
    }

    /** Route catalog discovery through the existing authenticated model RPC on the host. */
    suspend fun modelGroups(profile: MobileProfile): List<MobileModelGroup> {
        val connection = JSONObject().put("id", profile.id).put("name", profile.name).put("model", profile.model)
            .put("base_url", profile.baseUrl).put("timeout", profile.timeout)
        return (read("/remote/rpc", "POST", JSONObject().put("command", "listModels")
            .put("params", JSONObject().put("connection", connection))) as JSONArray).objects { group ->
            MobileModelGroup(group.optString("label", "其他模型"), group.optJSONArray("models").objects { it.getString("id") })
        }
    }

    suspend fun choosePersona(id: String, persona: String): MobileConversation =
        updateChoice(id, "persona", JSONObject().put("persona_id", persona))

    suspend fun chooseModel(id: String, connection: String, model: String): MobileConversation =
        updateChoice(id, "model", JSONObject().put("connection_id", connection).put("model", model))

    /** Pause or reuse the folder already bound to this conversation. */
    suspend fun chooseWorkspaceActive(id: String, enabled: Boolean): MobileConversation =
        updateChoice(id, "workspace-active", JSONObject().put("enabled", enabled))

    /** Apply a preference to the conversation rather than changing the account default. */
    private suspend fun updateChoice(id: String, field: String, value: JSONObject): MobileConversation =
        conversation(read("/api/conversations/${id.segment()}/$field", "PUT", value) as JSONObject)

    suspend fun messages(id: String, before: String? = null): MobilePage {
        val query = mapOf("limit" to "10") + if (before == null) emptyMap() else mapOf("before" to before)
        return page(read("/api/conversations/${id.segment()}/messages", query = query) as JSONObject)
    }

    suspend fun editConversation(id: String, field: String, value: Any) = conversation(
        read("/api/conversations/${id.segment()}/$field", "PUT",
            JSONObject().put(if (field == "pin") "pinned" else if (field == "archive") "archived" else field, value)) as JSONObject,
    )

    /** Remove complete turns on the host and return every affected message identity. */
    suspend fun deleteTurns(conversation: String, turns: Set<String>): Set<String> {
        val body = JSONObject().put("turn_ids", JSONArray(turns.toList()))
        val response = read("/api/conversations/${conversation.segment()}/messages/delete", "POST", body) as JSONObject
        val ids = response.getJSONArray("message_ids")
        return (0 until ids.length()).mapTo(mutableSetOf()) { ids.getString(it) }
    }

    /** Read results and statuses attached to one saved assistant reply. */
    suspend fun extractions(message: String): List<MobileExtraction> =
        (read("/api/cognition/messages/${message.segment()}/extractions") as JSONObject).optJSONArray("items").objects { job ->
            val summary = job.optJSONObject("summary")
            MobileExtraction(job.optString("id"), job.optString("mode"), job.optString("status"),
                job.optInt("count"), job.optionalText("error"), job.optString("admission") == "automatic",
                summary?.optInt("added") ?: 0, summary?.optInt("updated") ?: 0, summary?.optInt("reused") ?: 0,
                job.optJSONArray("result").objects { row ->
                    val text = when (row.optString("kind")) {
                        "memory" -> "${row.optString("category")} / ${row.optString("key")}：${row.optString("content")}"
                        "entity" -> "${row.optString("name")}（${row.optString("entity_type")}）"
                        "relation" -> "${row.optString("subject")} → ${row.optString("predicate")} → ${row.optString("object")}"
                        else -> ""
                    }
                    MobileExtractionResult(text, row.optionalText("action"), row.optionalText("reason"))
                }.filter { it.text.isNotBlank() })
        }

    /** Load the generated filenames eligible for optional conversation cleanup. */
    suspend fun conversationWorkspaceFiles(id: String): Pair<String, List<String>> {
        val data = read("/api/conversations/${id.segment()}/workspace-files") as JSONObject
        val files = data.getJSONArray("files")
        return data.getString("token") to List(files.length(), files::getString)
    }

    /** Delete the conversation and the confirmed file set, when selected. */
    suspend fun deleteConversation(id: String, cleanupToken: String? = null): Boolean {
        val query = cleanupToken?.let { "?cleanup_token=${it.segment()}" }.orEmpty()
        val result = read("/api/conversations/${id.segment()}$query", "DELETE") as JSONObject
        return result.optBoolean("workspace_cleanup_skipped")
    }

    suspend fun activeRun(id: String): MobileRun? =
        (read("/api/conversations/${id.segment()}/active-run") as? JSONObject)?.let(::run)

    /** Replay the legacy flag only for a pending request saved before memory became account-wide. */
    suspend fun submit(id: String, draft: MobileTurnDraft, requestId: String, selection: MobileSelection,
                       legacyMemory: Boolean?): MobileSubmission =
        submission(read("/api/chat/submit", "POST", JSONObject().put("conversation_id", id)
            .put("text", draft.text).put("client_request_id", requestId)
            .put("attachment_ids", JSONArray(draft.files.map(MobileFile::id)))
            .put("skill_ids", JSONArray(draft.capabilities.filter { it.kind == "skill" }.map(MobileCapability::id)))
            .put("tool_names", JSONArray(draft.capabilities.filter { it.kind == "tool" }.map(MobileCapability::id)))
            .put("capability_references", JSONArray(draft.capabilities.map(MobileCapability::json))).apply {
                if (id.isBlank()) {
                    put("initial_persona_id", selection.personaId)
                    put("initial_connection_id", selection.connectionId)
                    put("initial_model", selection.model)
                    legacyMemory?.let { put("memory_enabled", it) }
                }
            }) as JSONObject)

    /** Ask only for a previously accepted send after an uncertain connection failure. */
    suspend fun submitted(requestId: String): MobileSubmission? = try {
        submission(read("/api/chat/submissions/${requestId.segment()}") as JSONObject)
    } catch (error: GatewayFailure) {
        if (error.status == 404) null else throw error
    }

    suspend fun regenerate(conversation: String, message: String, text: String?): MobileSubmission =
        submission(read("/api/conversations/${conversation.segment()}/messages/${message.segment()}/regenerate", "POST",
            JSONObject().put("mode", if (text == null) "retry" else "edit").put("text", text.orEmpty()),
            mapOf("include_messages" to "true")) as JSONObject)

    suspend fun stop(id: String) { read("/api/runs/${id.segment()}/cancel", "POST") }

    fun updates(id: String): Flow<MobileUpdate> = if (sse) events(id) else poll(id)

    /** The long-poll cursor belongs to one observation; reconnecting first reads the latest snapshot. */
    private fun poll(id: String): Flow<MobileUpdate> = flow {
        var cursor: String? = null
        while (true) {
            val query = mapOf("wait" to "12") + (cursor?.let { mapOf("after" to it) } ?: emptyMap())
            val value = read("/api/runs/${id.segment()}/poll", query = query) as JSONObject
            if (value.optBoolean("changed")) emit(MobileUpdate.Snapshot(value.optJSONArray("messages").objects(::message)))
            cursor = value.getLong("cursor").toString()
            if (value.optBoolean("terminal")) {
                emit(MobileUpdate.Done(value.getJSONObject("run").optString("status", "failed")))
                break
            }
            if (value.optBoolean("changed")) delay(100)
        }
    }

    /** Consume complete SSE frames and ignore heartbeats; cancelling only drops the observation. */
    private fun events(id: String): Flow<MobileUpdate> = callbackFlow {
        val call = client.newCall(request("/api/runs/${id.segment()}/observe", events = true))
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, error: IOException) { close(error) }
            override fun onResponse(call: Call, response: Response) {
                try {
                    response.use {
                        if (!it.isSuccessful) throw failure(it.code, it.body?.string().orEmpty())
                        if (!it.header("Content-Type").orEmpty().startsWith("text/event-stream"))
                            throw IOException("主机未返回 SSE，请检查连接设置")
                        val reader = it.body?.charStream()?.buffered() ?: throw IOException("未收到聊天事件")
                        val data = mutableListOf<String>()
                        while (true) {
                            val line = reader.readLine() ?: break
                            if (line.startsWith("data:")) {
                                data.add(line.substring(5).removePrefix(" "))
                                if (data.sumOf(String::length) > 4_000_000) throw IOException("聊天事件过大")
                            } else if (line.isEmpty() && data.isNotEmpty()) {
                                val event = update(JSONObject(data.joinToString("\n")))
                                data.clear()
                                if (event != null && trySend(event).isFailure) throw IOException("消息接收暂时中断")
                                if (event is MobileUpdate.Done) { close(); return }
                            }
                        }
                        close(IOException("流式连接已中断，刷新可恢复同一个任务"))
                    }
                } catch (error: Exception) { close(error) }
            }
        })
        awaitClose { call.cancel() }
    }.buffer(256)

    private fun update(value: JSONObject): MobileUpdate? {
        val id = value.optString("message_id")
        return when (val type = value.optString("type")) {
            "snapshot" -> MobileUpdate.Snapshot(value.optJSONArray("messages").objects(::message))
            "done" -> MobileUpdate.Done(value.optString("status", "failed"),
                tokenUsage(value.optJSONObject("token_usage")), (value.opt("duration_ms") as? Number)?.toLong())
            "text", "reset", "reasoning" -> MobileUpdate.Text(id, type, value.optString("text"))
            "tool" -> MobileUpdate.Tool(id, taskActivity(value), files(value.optJSONArray("artifacts"), false))
            "error" -> MobileUpdate.Text(id, type, value.optString("message"))
            else -> null
        }
    }

    private fun failure(status: Int, text: String): GatewayFailure {
        val detail = runCatching { JSONObject(text).optString("detail") }.getOrNull().orEmpty()
        return GatewayFailure(status, detail.takeIf { it.isNotBlank() && !it.startsWith("[") } ?: "主机请求失败（$status）")
    }

    private fun conversation(value: JSONObject) = MobileConversation(
        value.getString("id"), value.optString("title", "新对话"),
        value.optBoolean("is_pinned") || value.optInt("is_pinned") == 1, !value.isNull("archived_at") && value.optString("archived_at").isNotBlank(),
        MobileSelection(value.optJSONArray("persona_ids")?.optString(0).orEmpty().ifBlank { value.optString("persona_id") },
            value.optString("connection_id"), value.optString("model"),
            value.optionalText("workspace_path"),
            value.optBoolean("workspace_paused", value.optInt("workspace_paused") != 0)),
    )

    private fun message(value: JSONObject) = MobileMessage(
        value.getString("id"), value.optString("role"), value.optString("content"), value.optString("status"),
        value.optString("reasoning"), value.optString("error"), value.optString("assistant_name"), value.optionalText("sent_at").ifBlank { value.optionalText("created_at") },
        value.optJSONArray("activities").objects(::taskActivity).filter { it.text.isNotBlank() },
        files(value.optJSONArray("attachments"), true) +
            value.optJSONArray("activities").objects { files(it.optJSONArray("artifacts"), false) }.flatten()
                .asReversed().distinctBy { it.outputKey.ifBlank { it.name } }.asReversed(),
        value.optionalText("turn_user_id"), value.optBoolean("extraction_available"),
        tokenUsage(value.optJSONObject("token_usage")), (value.opt("duration_ms") as? Number)?.toLong(),
        nativeCapabilities(value.optJSONArray("capability_references")), value.optionalText("started_at"),
    )

    /** Decode the same execution and UTF-16 offset metadata in saved history and streaming events. */
    private fun taskActivity(value: JSONObject): MobileTaskActivity = MobileTaskActivity(
        value.optString("text"), (value.opt("reasoning_offset") as? Number)?.toInt(),
        value.optionalText("execution_id"), value.optString("level") == "error",
    )

    /** Preserve absent fields and distinguish them from a real zero count. */
    private fun tokenUsage(value: JSONObject?): MobileTokenUsage? {
        if (value == null) return null
        val details = listOf("prompt_tokens" to "输入", "completion_tokens" to "输出", "cached_tokens" to "缓存命中",
            "prompt_cache_miss_tokens" to "缓存未命中", "reasoning_tokens" to "推理").mapNotNull { (key, label) ->
            (value.opt(key) as? Number)?.let { label to it.toLong() }
        }
        val total = (value.opt("total_tokens") as? Number)?.toLong()
        return if (total == null && details.isEmpty()) null else MobileTokenUsage(total, value.optBoolean("partial"), details)
    }

    /** Use persisted file identities, keeping only the final generated version for each output. */
    private fun files(items: JSONArray?, attachment: Boolean): List<MobileFile> =
        items.objects { nativeFile(it, attachment) }.filter { it.id.isNotBlank() }

    private fun run(value: JSONObject) = MobileRun(value.getString("id"), value.getString("message_id"), value.optString("status"))

    private fun page(value: JSONObject) = MobilePage(value.optJSONArray("items").objects(::message),
        value.optString("next_cursor").takeIf { !value.isNull("next_cursor") && it.isNotBlank() },
        value.optString("newer_cursor").takeIf { !value.isNull("newer_cursor") && it.isNotBlank() })

    private fun submission(value: JSONObject) = MobileSubmission(conversation(value.getJSONObject("conversation")),
        page(value.getJSONObject("messages")), run(value.getJSONObject("run")),
        value.optionalText("replace_user_id").takeIf(String::isNotBlank))
}

/** Android's JSONObject renders explicit null as text unless checked first. */
private fun JSONObject.optionalText(key: String): String = if (isNull(key)) "" else optString(key)

private fun String.segment(): String {
    require(matches(Regex("[A-Za-z0-9_-]{1,100}"))) { "标识无效" }
    return this
}

private fun <T> JSONArray?.objects(transform: (JSONObject) -> T): List<T> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it)?.let(transform) }
