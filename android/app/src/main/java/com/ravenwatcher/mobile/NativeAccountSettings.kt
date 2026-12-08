package com.ravenwatcher.mobile

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import org.json.JSONObject

private data class AccountDraft(val name: String, val editingPassword: Boolean = false, val current: String = "",
                                val password: String = "", val confirmation: String = "")
private data class ArchiveState(val rows: List<MobileConversation> = emptyList(), val busy: Boolean = true, val error: String = "")
private enum class ArchiveAction { Restore, Delete }

/** The mobile account screen manages the signed-in user's own nickname and password. */
@Composable
internal fun NativeAccountSettings(api: NativeGateway, account: MobileAccount, model: NativeChatModel) {
    var draft by remember { mutableStateOf(AccountDraft(account.name)) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    var note by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    LaunchedEffect(api) {
        try {
            val latest = api.session()
            if (latest.id == account.id) {
                model.applyAccount(latest)
                if (draft.name == account.name) draft = draft.copy(name = latest.name)
            }
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            error = failure.message ?: "无法读取账号"
        }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(account.username + if (account.admin) " · 管理员" else "", style = MaterialTheme.typography.titleSmall)
        SettingField("昵称", draft.name, { draft = draft.copy(name = it) })
        if (draft.editingPassword) {
            SettingField("当前密码", draft.current, { draft = draft.copy(current = it) }, secret = true)
            SettingField("新密码", draft.password, { draft = draft.copy(password = it) }, secret = true)
            SettingField("确认密码", draft.confirmation, { draft = draft.copy(confirmation = it) }, secret = true)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({
                val current = draft
                if (current.editingPassword && (current.password != current.confirmation || current.current.isBlank() ||
                        current.password.length !in 6..12)) {
                    error = "请填写当前密码，并两次输入同一个 6–12 位新密码"
                    return@Button
                }
                busy = true
                error = ""
                note = ""
                val payload = JSONObject().put("name", current.name.trim()).apply {
                    if (current.editingPassword) put("currentPassword", current.current).put("password", current.password)
                }
                scope.launch {
                    try {
                        val saved = api.updateAccount(payload)
                        model.applyAccount(saved)
                        draft = AccountDraft(saved.name)
                        if (current.editingPassword) model.connect()
                        else note = "已保存昵称"
                    } catch (failure: Exception) {
                        if (failure is CancellationException) throw failure
                        draft = draft.copy(current = "", password = "", confirmation = "")
                        error = failure.message ?: "账号保存失败"
                    } finally { busy = false }
                }
            }, enabled = !busy && draft.name.isNotBlank()) { Text("保存") }
            OutlinedButton({ draft = AccountDraft(draft.name, !draft.editingPassword); error = ""; note = "" },
                enabled = !busy) { Text(if (draft.editingPassword) "取消改密" else "修改密码") }
            TextButton(model::logout, enabled = !busy) { Text("退出登录") }
        }
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (error.isNotBlank()) Text(error, color = MaterialTheme.colorScheme.error)
        if (note.isNotBlank()) Text(note, color = MaterialTheme.colorScheme.primary)
    }
}

/** Archive browsing shares the host's existing confirmation and deletion semantics. */
@Composable
internal fun NativeArchives(api: NativeGateway, model: NativeChatModel, close: () -> Unit) {
    var state by remember { mutableStateOf(ArchiveState()) }
    var refresh by remember { mutableIntStateOf(0) }
    var pending by remember { mutableStateOf<Pair<MobileConversation, ArchiveAction>?>(null) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(api, refresh) {
        state = state.copy(busy = true, error = "")
        try { state = ArchiveState(api.conversations(archived = true), busy = false) }
        catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            state = state.copy(busy = false, error = failure.message ?: "读取归档会话失败")
        }
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp), horizontalArrangement = Arrangement.End) {
        TextButton({ refresh++ }, enabled = !state.busy) { Text("刷新") }
    }
    if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (state.error.isNotBlank()) Text(state.error, Modifier.padding(14.dp), color = MaterialTheme.colorScheme.error)
    if (!state.busy && state.rows.isEmpty() && state.error.isBlank()) Text("暂无归档会话", Modifier.padding(14.dp))
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = 14.dp)) {
        items(state.rows, key = MobileConversation::id) { row ->
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton({
                    model.select(row.id, row)
                    close()
                }, modifier = Modifier.weight(1f), enabled = !state.busy) {
                    Text(row.title, Modifier.fillMaxWidth(), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                TextButton({ pending = row to ArchiveAction.Restore }, enabled = !state.busy) { Text("取消归档") }
                TextButton({ pending = row to ArchiveAction.Delete }, enabled = !state.busy) { Text("删除") }
            }
            HorizontalDivider()
        }
    }
    pending?.let { (row, action) ->
        val deleting = action == ArchiveAction.Delete
        /** Complete the confirmed archive action and refresh the list. */
        fun complete(cleanupToken: String?) {
            pending = null
            state = state.copy(busy = true, error = "")
            scope.launch {
                try {
                    val skipped = if (deleting) api.deleteConversation(row.id, cleanupToken) else {
                        api.editConversation(row.id, "archive", false)
                        false
                    }
                    if (model.ui.value.currentId == row.id) {
                        if (deleting) model.invalidateConversation(row.id) else model.select(row.id, row.copy(archived = false))
                    } else if (deleting) model.invalidateConversation(row.id)
                    state = state.copy(rows = state.rows.filterNot { it.id == row.id }, busy = false,
                        error = if (skipped) "对话已删除，部分生成文件因发生变化或无法访问而保留。" else "")
                    model.refreshList()
                } catch (failure: Exception) {
                    if (failure is CancellationException) throw failure
                    state = state.copy(busy = false, error = failure.message ?: "归档操作失败")
                }
            }
        }
        if (deleting) ConfirmConversationDeletion(row.id, "删除归档会话？", "将删除「${row.title}」及它的消息。",
            api, { pending = null }, ::complete)
        else ConfirmSetting("取消归档？", "「${row.title}」将回到对话列表。", { pending = null }) { complete(null) }
    }
}

