package com.ravenwatcher.mobile

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.DragInteraction
import androidx.compose.foundation.clickable
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch

private val light = lightColorScheme(
    primary = Color(0xFF315D89), onPrimary = Color.White,
    primaryContainer = Color(0xFFE5EFF9), onPrimaryContainer = Color(0xFF183653),
    secondary = Color(0xFF4C6075), secondaryContainer = Color(0xFFE8EFF6), onSecondaryContainer = Color(0xFF273F57),
    tertiaryContainer = Color(0xFFDCEBFA), onTertiaryContainer = Color(0xFF183653),
    background = Color(0xFFF7F9FC), surface = Color(0xFFFCFDFF), surfaceTint = Color(0xFF315D89),
    surfaceVariant = Color(0xFFE8EDF3), surfaceDim = Color(0xFFDCE3EB), surfaceBright = Color.White,
    surfaceContainerLowest = Color.White, surfaceContainerLow = Color(0xFFF4F7FA),
    surfaceContainer = Color(0xFFEEF2F6), surfaceContainerHigh = Color(0xFFE8EDF3),
    surfaceContainerHighest = Color(0xFFE2E8EF), onBackground = Color(0xFF202A35),
    onSurface = Color(0xFF202A35), onSurfaceVariant = Color(0xFF546171),
    outline = Color(0xFF758293), outlineVariant = Color(0xFFD2DBE5),
)
private val dark = darkColorScheme(
    primary = Color(0xFFA8CAEE), onPrimary = Color(0xFF14334F),
    primaryContainer = Color(0xFF253E58), onPrimaryContainer = Color(0xFFDBEBFC),
    secondary = Color(0xFFABC0D5), secondaryContainer = Color(0xFF293848), onSecondaryContainer = Color(0xFFDBE8F5),
    tertiaryContainer = Color(0xFF324B65), onTertiaryContainer = Color(0xFFE4F0FD),
    background = Color(0xFF131920), surface = Color(0xFF171E26), surfaceTint = Color(0xFFA8CAEE),
    surfaceVariant = Color(0xFF303D4A), surfaceDim = Color(0xFF131920), surfaceBright = Color(0xFF343F4C),
    surfaceContainerLowest = Color(0xFF11171D), surfaceContainerLow = Color(0xFF1C242D),
    surfaceContainer = Color(0xFF222C36), surfaceContainerHigh = Color(0xFF293440),
    surfaceContainerHighest = Color(0xFF303D4A), onBackground = Color(0xFFE7EDF5),
    onSurface = Color(0xFFE7EDF5), onSurfaceVariant = Color(0xFFB4C0CE),
    outline = Color(0xFF8795A5), outlineVariant = Color(0xFF394857),
)
private val mobileShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp), small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp), large = RoundedCornerShape(20.dp),
    extraLarge = RoundedCornerShape(24.dp),
)

@Composable
internal fun RavenMobile(model: NativeChatModel, openWeb: () -> Unit) {
    val state by model.ui.collectAsStateWithLifecycle()
    var service by rememberSaveable { mutableStateOf(false) }
    MaterialTheme(
        colorScheme = if (state.theme == "dark" || (state.theme == null && isSystemInDarkTheme())) dark else light,
        shapes = mobileShapes,
    ) {
        Surface(Modifier.fillMaxSize()) {
            when {
                service || state.connection.address.isBlank() -> ConnectionScreen(state, model, openWeb,
                    close = if (state.connection.address.isBlank()) null else { { service = false } },
                    connected = { service = false })
                state.restoringSession -> NativeStartupLoading()
                state.account == null -> LoginScreen(state, model) { service = true }
                else -> key(state.account?.id) { ConversationScreen(state, model) { service = true } }
            }
        }
    }
}

@Composable
private fun AuthFrame(title: String, subtitle: String? = null, content: @Composable ColumnScope.() -> Unit) {
    Box(Modifier.fillMaxSize().safeDrawingPadding().imePadding(), contentAlignment = Alignment.Center) {
        Column(Modifier.widthIn(max = 420.dp).fillMaxWidth().verticalScroll(rememberScrollState())
            .padding(horizontal = 28.dp, vertical = 24.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = RoundedCornerShape(10.dp)) {
                    NativeRavenLogo(Modifier.padding(5.dp).size(28.dp))
                }
                Text("渡鸦 Raven-Watcher", style = MaterialTheme.typography.titleSmall)
            }
            Text(title, style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.SemiBold)
            if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            content()
        }
    }
}

@Composable
private fun ConnectionScreen(state: NativeChatState, model: NativeChatModel, openWeb: () -> Unit,
                             close: (() -> Unit)?, connected: () -> Unit) {
    var address by rememberSaveable(state.connection.address) { mutableStateOf(state.connection.address) }
    var sse by rememberSaveable(state.connection.sse) { mutableStateOf(state.connection.sse) }
    var web by rememberSaveable { mutableStateOf(false) }
    if (close != null) BackHandler(onBack = close)
    AuthFrame("连接渡鸦", "填写主机的服务地址") {
        OutlinedTextField(address, { address = it }, Modifier.fillMaxWidth(), label = { Text("服务地址") },
            placeholder = { Text("https://你的渡鸦域名") }, singleLine = true, shape = MaterialTheme.shapes.small,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("使用 SSE")
                Text("关闭时使用长轮询，兼容 Quick Tunnel", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            NativeCompactSwitch("使用 SSE", sse) { sse = it }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("网页兼容模式")
                Text("使用现有移动网页，可连接旧版主机", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            NativeCompactSwitch("网页兼容模式", web) { web = it }
        }
        ErrorText(state.error)
        Button(onClick = {
            if (runCatching { ServerAddress.normalize(address) }.isSuccess) connected()
            model.configure(address, sse, web, openWeb)
        }, enabled = address.isNotBlank() && !state.connecting, modifier = Modifier.fillMaxWidth()) { Text("保存并连接") }
        if (close != null) TextButton(close, Modifier.align(Alignment.CenterHorizontally)) { Text("返回") }
    }
}

@Composable
private fun LoginScreen(state: NativeChatState, model: NativeChatModel, configure: () -> Unit) {
    var username by rememberSaveable(state.connection.address, state.loginUsername) { mutableStateOf(state.loginUsername) }
    var password by remember(state.connection.address) { mutableStateOf("") }
    val focus = LocalFocusManager.current
    val waiting = state.connecting
    AuthFrame("登录账户") {
        if (waiting) LinearProgressIndicator(Modifier.fillMaxWidth())
        OutlinedTextField(if (waiting) state.loginUsername else username, { username = it }, Modifier.fillMaxWidth(),
            label = { Text("用户名") }, singleLine = true, enabled = !waiting, shape = MaterialTheme.shapes.small)
        OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(), label = { Text("账户密码") },
            singleLine = true, visualTransformation = PasswordVisualTransformation(), enabled = !waiting,
            shape = MaterialTheme.shapes.small,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
        ErrorText(state.error)
        Button(onClick = {
            focus.clearFocus()
            model.login(username, password)
            password = ""
        }, enabled = !waiting && username.isNotBlank() && password.isNotBlank(), modifier = Modifier.fillMaxWidth()) {
            Text(if (state.signingIn) "正在登录…" else if (waiting) "正在连接…" else "登录")
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(configure, enabled = !waiting) { Text("修改服务地址") }
            if (state.error.isNotBlank()) TextButton(model::connect, enabled = !waiting) { Text("重新连接") }
        }
    }
}

private enum class ConversationAction { Rename, Delete }

/** Highlight the active row without the drawer item's default large height. */
@Composable
private fun Modifier.clipToConversation(current: Boolean, menuOpen: Boolean): Modifier =
    clip(MaterialTheme.shapes.small).background(when {
        current -> MaterialTheme.colorScheme.secondaryContainer
        menuOpen -> MaterialTheme.colorScheme.surfaceContainer
        else -> Color.Transparent
    }).semantics { selected = current }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ConversationScreen(state: NativeChatState, model: NativeChatModel, configure: () -> Unit) {
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    var menuId by remember { mutableStateOf<String?>(null) }
    var action by remember { mutableStateOf<Pair<ConversationAction, MobileConversation>?>(null) }
    var edit by remember(state.currentId) { mutableStateOf<MobileMessage?>(null) }
    var extracting by remember(state.currentId) { mutableStateOf<MobileMessage?>(null) }
    var selectedTurns by remember(state.currentId) { mutableStateOf(emptySet<String>()) }
    var confirmDelete by remember(state.currentId) { mutableStateOf(false) }
    var messageBusy by remember(state.currentId) { mutableStateOf(false) }
    var messageError by remember(state.currentId) { mutableStateOf("") }
    var refreshFeedback by remember(state.currentId) { mutableStateOf(RefreshFeedback.Idle) }
    LaunchedEffect(refreshFeedback) {
        if (refreshFeedback == RefreshFeedback.Done || refreshFeedback == RefreshFeedback.Failed) {
            delay(1150)
            refreshFeedback = RefreshFeedback.Idle
        }
    }
    val current by rememberUpdatedState(state.currentId)
    var more by remember { mutableStateOf(false) }
    var settingsOpen by rememberSaveable { mutableStateOf(false) }
    var searchOpen by rememberSaveable(state.currentId) { mutableStateOf(false) }
    var preview by remember(state.currentId) { mutableStateOf<MobileFile?>(null) }
    val focus = LocalFocusManager.current
    val covered = settingsOpen || searchOpen || preview != null
    BackHandler(drawer.isOpen && !covered) { scope.launch { drawer.close() } }
    Box(Modifier.fillMaxSize()) {
    ModalNavigationDrawer(drawerState = drawer, gesturesEnabled = !covered,
        scrimColor = MaterialTheme.colorScheme.scrim.copy(alpha = .32f), drawerContent = {
        ModalDrawerSheet(Modifier.widthIn(max = 272.dp).nativeGlass(), drawerContainerColor = Color.Transparent) {
            Column(Modifier.fillMaxHeight().padding(horizontal = 10.dp)) {
                ConversationDrawerHeader { focus.clearFocus(); scope.launch { drawer.close() }; settingsOpen = true }
                OutlinedButton({
                    model.select("")
                    model.refreshPickerSettings()
                    scope.launch { drawer.close() }
                },
                    Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), shape = RoundedCornerShape(12.dp)) {
                    RavenIcon(RavenGlyph.Plus, color = MaterialTheme.colorScheme.primary)
                    Spacer(Modifier.width(8.dp))
                    Text("新对话")
                }
                Spacer(Modifier.height(4.dp))
                LazyColumn(Modifier.weight(1f)) {
                    items(state.conversations, key = MobileConversation::id) { row ->
                        val currentRow = row.id == state.currentId
                        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clipToConversation(currentRow, menuId == row.id)
                            .clickable { model.select(row.id); scope.launch { drawer.close() } }
                            .padding(start = 10.dp, end = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(row.title, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.bodyMedium,
                                fontWeight = if (currentRow) FontWeight.SemiBold else FontWeight.Normal)
                            if (row.pinned) {
                                RavenIcon(RavenGlyph.Up, Modifier.padding(start = 6.dp).size(16.dp)
                                    .semantics { contentDescription = "已置顶" }, MaterialTheme.colorScheme.primary)
                            }
                            Box {
                                IconButton({ menuId = row.id }, Modifier.size(48.dp)
                                    .semantics { contentDescription = "${row.title}的更多操作" }) {
                                    ChatGlyphIcon(ChatGlyph.More, MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                DropdownMenu(menuId == row.id, { menuId = null }) {
                                    DropdownMenuItem({ Text("重命名") }, { menuId = null; action = ConversationAction.Rename to row })
                                    DropdownMenuItem({ Text(if (row.pinned) "取消置顶" else "置顶") }, {
                                        menuId = null; model.editConversation(row.id, "pin", !row.pinned)
                                    })
                                    DropdownMenuItem({ Text("归档") }, {
                                        menuId = null; model.editConversation(row.id, "archive", true)
                                    })
                                    DropdownMenuItem({ Text("删除", color = MaterialTheme.colorScheme.error) },
                                        { menuId = null; action = ConversationAction.Delete to row })
                                }
                            }
                        }
                    }
                }
                HorizontalDivider()
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(state.account?.name.orEmpty(), Modifier.weight(1f).padding(start = 12.dp), maxLines = 1,
                        overflow = TextOverflow.Ellipsis)
                    Box {
                        IconButton({ more = true }, Modifier.semantics { contentDescription = "账号更多操作" }) {
                            ChatGlyphIcon(ChatGlyph.More, MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = .78f))
                        }
                        DropdownMenu(more, { more = false }) {
                            DropdownMenuItem({ Text("服务信息") }, { more = false; configure() })
                            DropdownMenuItem({ Text("退出登录") }, { more = false; model.logout(); })
                        }
                    }
                }
            }
        }
    }) {
        Scaffold(
            contentWindowInsets = WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal),
            topBar = {
                Surface(color = Color.Transparent, shadowElevation = 4.dp) {
                    Row(Modifier.fillMaxWidth().nativeGlass().windowInsetsPadding(TopAppBarDefaults.windowInsets).height(48.dp).padding(end = 6.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        IconButton({ focus.clearFocus(); scope.launch { model.refreshList(); drawer.open() } },
                            modifier = Modifier.size(48.dp)
                                .semantics { contentDescription = "打开对话列表" }) {
                            ChatGlyphIcon(ChatGlyph.Menu, MaterialTheme.colorScheme.onSurface)
                        }
                        Box(Modifier.weight(1f)) { NativeConversationHeader(state, model) }
                        NativeHeaderIconButton("搜索当前对话", enabled = state.currentId.isNotBlank(),
                            onClick = { focus.clearFocus(); searchOpen = true }) {
                            ChatGlyphIcon(ChatGlyph.Search, MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        NativeHeaderIconButton(refreshFeedback.label, onClick = {
                            refreshFeedback = RefreshFeedback.Loading
                            model.refreshManually { result ->
                                refreshFeedback = when (result) {
                                    true -> RefreshFeedback.Done
                                    false -> RefreshFeedback.Failed
                                    null -> RefreshFeedback.Idle
                                }
                            }
                        }, enabled = refreshFeedback != RefreshFeedback.Loading && !state.submitting && !state.selectionSaving &&
                            (state.currentId.isNotBlank() || state.uncertain)) {
                            val colors = MaterialTheme.colorScheme
                            when (refreshFeedback) {
                                RefreshFeedback.Loading -> CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                                RefreshFeedback.Done -> ChatGlyphIcon(ChatGlyph.Check, colors.primary)
                                RefreshFeedback.Failed -> Text("!", color = colors.error, fontWeight = FontWeight.Bold)
                                RefreshFeedback.Idle -> ChatGlyphIcon(ChatGlyph.Refresh, colors.onSurfaceVariant)
                            }
                        }
                    }
                }
            },
        ) { insets ->
            Box(Modifier.fillMaxSize().padding(insets).consumeWindowInsets(insets)) {
                ConversationBackdrop(state)
                Column(Modifier.fillMaxSize()
                    .windowInsetsPadding((if (covered) WindowInsets.navigationBars else WindowInsets.navigationBars.union(WindowInsets.ime))
                        .only(WindowInsetsSides.Bottom))) {
                    key(state.currentId) {
                        ConversationHistory(state, model, selectedTurns, messageBusy, searchOpen,
                            onEdit = { message ->
                                val conversation = state.currentId
                                focus.clearFocus()
                                messageBusy = true
                                messageError = ""
                                scope.launch {
                                    try {
                                        if (model.pauseForEdit(conversation) && current == conversation) edit = message
                                        else if (current == conversation) messageError = "当前任务尚未停止，请稍后重试"
                                    } catch (failure: Exception) {
                                        if (failure is CancellationException) throw failure
                                        if (current == conversation) messageError = failure.message ?: "无法暂停当前任务"
                                    } finally { if (current == conversation) messageBusy = false }
                                }
                            },
                            retry = { model.editMessage(it, null) },
                            toggleTurn = { identity ->
                                if (identity in selectedTurns) selectedTurns = selectedTurns - identity
                                else if (selectedTurns.size < 200) selectedTurns = selectedTurns + identity
                            },
                            openExtractions = { focus.clearFocus(); extracting = it },
                            openFile = { focus.clearFocus(); preview = it })
                    }
                    ErrorText(state.error.ifBlank { messageError }, Modifier.padding(horizontal = 16.dp))
                    if (selectedTurns.isNotEmpty()) {
                        HorizontalDivider()
                        Surface(color = MaterialTheme.colorScheme.surfaceContainerLow) {
                            Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp),
                                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text("已选 ${selectedTurns.size} 轮", Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
                                TextButton({ selectedTurns = emptySet() }, enabled = !messageBusy) { Text("取消") }
                                Button({ confirmDelete = true }, enabled = !messageBusy && !state.submitting,
                                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error,
                                        contentColor = MaterialTheme.colorScheme.onError)) {
                                    Text("删除所选")
                                }
                            }
                        }
                    }
                    if (state.uncertain) TextButton({ model.send(retry = true) }, Modifier.align(Alignment.End)) { Text("确认并重试发送") }
                    NativeComposer(state, model, messageBusy || selectedTurns.isNotEmpty()) { file ->
                        focus.clearFocus()
                        preview = file
                    }
                }
            }
        }
    }
    AnimatedVisibility(settingsOpen, Modifier.fillMaxSize(),
        enter = fadeIn(tween(190)) + slideInHorizontally(tween(190)) { it / 16 },
        exit = fadeOut(tween(140)) + slideOutHorizontally(tween(140)) { it / 16 }) {
        NativeSettings(model, state) { settingsOpen = false; model.refreshPickerSettings(); model.refreshList() }
    }
    if (searchOpen) NativeSearch(state.currentId, model, close = { searchOpen = false })
    preview?.let { file -> NativeFilePreview(file, model) { preview = null } }
    }
    action?.let { (operation, row) ->
        if (operation == ConversationAction.Rename) EditTextDialog("重命名对话", row.title, 100, { action = null }) {
            model.editConversation(row.id, "title", it)
        } else ConfirmConversationDeletion(row.id, "删除对话？", "将删除「${row.title}」及其中的消息。",
            model.accountGateway(), { action = null }) { token ->
            action = null
            model.deleteConversation(row.id, token)
        }
    }
    if (confirmDelete) ConfirmChatDeletion("删除 ${selectedTurns.size} 轮消息？",
        "将删除所选输入和对应回复，并清理仅由它们支持的记忆和图谱。", { confirmDelete = false }) {
        val identities = selectedTurns
        val conversation = state.currentId
        confirmDelete = false
        messageBusy = true
        messageError = ""
        scope.launch {
            try {
                model.removeTurns(conversation, identities)
                if (current == conversation) selectedTurns = emptySet()
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                if (current == conversation) messageError = failure.message ?: "删除消息失败"
            } finally { if (current == conversation) messageBusy = false }
        }
    }
    extracting?.let { message -> NativeExtractionSheet(message, model) { extracting = null } }
    edit?.let { message -> NativeMessageEditor(message, { edit = null }) { text ->
        edit = null
        model.editMessage(message, text)
    } }
}

/** Keep the brand compact enough for the settings action on narrow screens. */
@Composable
private fun ConversationDrawerHeader(openSettings: () -> Unit) {
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val compact = maxWidth < 224.dp
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(start = if (compact) 4.dp else 8.dp),
            verticalAlignment = Alignment.CenterVertically) {
            NativeRavenLogo(Modifier.size(if (compact) 20.dp else 24.dp))
            Spacer(Modifier.width(if (compact) 6.dp else 8.dp))
            Text("渡鸦", Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis,
                style = if (compact) MaterialTheme.typography.titleSmall else MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold)
            TextButton(openSettings, contentPadding = PaddingValues(horizontal = if (compact) 6.dp else 10.dp)) {
                Text("设置")
            }
        }
    }
}

/** Draw the welcome view or watermark outside the keyboard-adjusted chat layout. */
@Composable
private fun ConversationBackdrop(state: NativeChatState) {
    BoxWithConstraints(Modifier.fillMaxSize().navigationBarsPadding(), contentAlignment = Alignment.TopCenter) {
        val topInset = maxHeight * .2f
        if (state.messages.isNotEmpty() || state.optimistic != null) {
            val watermarkSize = (maxWidth * .66f).coerceAtMost(360.dp)
            Column(Modifier.padding(start = 14.dp, end = 14.dp, top = topInset), horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                NativeRavenLogo(Modifier.size(watermarkSize), alpha = .065f)
                Text("巡阅万千世界，维系诸界秩序", style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = .10f))
            }
        } else if (!state.loading && !state.currentArchived) {
            ConversationWelcome(state.pickerSettings?.welcomeMessage.orEmpty(), Modifier.padding(top = topInset))
        }
    }
}

/** Match desktop's themed logo and account text in the empty chat. */
@Composable
private fun ConversationWelcome(message: String, modifier: Modifier = Modifier) {
    BoxWithConstraints(modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
        val logoSize = minOf(110.dp, maxWidth * .34f, maxHeight * .4f)
        Column(Modifier.widthIn(max = 680.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp),
            horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
            NativeRavenLogo(Modifier.size(logoSize))
            if (message.isNotBlank()) {
                Text(message, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center,
                    style = MaterialTheme.typography.bodyMedium, lineHeight = 26.sp)
            }
        }
    }
}

/** Keep the visible message window and the actual bottom anchor separate. */
@Composable
private fun ColumnScope.ConversationHistory(state: NativeChatState, model: NativeChatModel, selectedTurns: Set<String>,
                                            busy: Boolean, searchOpen: Boolean, onEdit: (MobileMessage) -> Unit, retry: (MobileMessage) -> Unit,
                                            toggleTurn: (String) -> Unit, openExtractions: (MobileMessage) -> Unit,
                                            openFile: (MobileFile) -> Unit) {
    val position = remember { model.scrollPosition(state.currentId) }
    val list = rememberLazyListState(position?.first ?: 0, position?.second ?: 0)
    val messages = state.messages + listOfNotNull(state.optimistic)
    val scope = rememberCoroutineScope()
    val viewportHeight by remember { derivedStateOf { list.layoutInfo.viewportSize.height } }
    var follow by remember { mutableStateOf(position == null) }
    var manualScroll by remember { mutableStateOf(false) }
    var distanceTravelled by remember { mutableFloatStateOf(0f) }
    var dragAway by remember { mutableFloatStateOf(0f) }
    var keyboardDismissed by remember { mutableStateOf(false) }
    var showReturn by remember { mutableStateOf(false) }
    var taskAnchor by remember { mutableStateOf<String?>(null) }
    var taskReserve by remember { mutableIntStateOf(0) }
    var highlighted by remember { mutableStateOf<String?>(null) }
    val focus = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    val density = LocalDensity.current
    val showAt = with(density) { 240.dp.toPx() }
    val hideAt = with(density) { 100.dp.toPx() }
    val dismissAt = with(density) { 16.dp.toPx() }
    val endSpacing = with(density) { 13.dp.toPx() }
    val historyPadding = with(density) { 12.dp.roundToPx() }
    val scrolling = remember(list, dismissAt, focus, keyboard) {
        object : NestedScrollConnection {
            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
                distanceTravelled = (distanceTravelled + consumed.y).coerceAtLeast(0f)
                if (manualScroll && source == NestedScrollSource.UserInput && !keyboardDismissed) {
                    dragAway = (dragAway + consumed.y).coerceAtLeast(0f)
                    if (dragAway >= dismissAt) {
                        keyboardDismissed = true
                        focus.clearFocus()
                        keyboard?.hide()
                    }
                }
                return Offset.Zero
            }
        }
    }
    val latestState by rememberUpdatedState(state)
    val searchCovered by rememberUpdatedState(searchOpen)
    val beforeOffset = if (state.before != null) 1 else 0
    val bottomIndex = messages.size + beforeOffset
    LaunchedEffect(list) {
        list.interactionSource.interactions.collect { interaction ->
            if (interaction is DragInteraction.Start) {
                follow = false
                manualScroll = true
                dragAway = 0f
                keyboardDismissed = false
            }
        }
    }
    LaunchedEffect(list) {
        snapshotFlow { Triple(list.firstVisibleItemIndex, list.firstVisibleItemScrollOffset, list.isScrollInProgress) }
            .collect { (index, offset, scrolling) ->
                if (!scrolling && manualScroll) {
                    follow = taskAnchor == null && !list.canScrollForward
                    manualScroll = false
                }
                if (!scrolling && !latestState.loading) model.rememberScroll(latestState.currentId, index, offset)
            }
    }
    // Classify a restored bottom position after the list has measured its saved anchor.
    LaunchedEffect(list) {
        if (position != null) {
            snapshotFlow { list.layoutInfo.totalItemsCount }.first { it > 0 }
            if (latestState.historyAnchor == null && latestState.newer == null && !list.canScrollForward)
                follow = true
        }
    }
    LaunchedEffect(state.historyRequest) {
        highlighted = null
        if (state.historyRequest > 0) {
            taskAnchor = null
            taskReserve = 0
            distanceTravelled = 0f
            manualScroll = false
        }
        val anchor = state.historyAnchor
        follow = anchor == null && (state.historyRequest > 0 || position == null)
        if (anchor != null) {
            val index = messages.indexOfFirst { it.id == anchor }
            if (index >= 0) {
                list.scrollToItem(index + beforeOffset)
                snapshotFlow { !searchCovered }.first { it }
                highlighted = anchor
                delay(2200)
                highlighted = null
            }
        }
    }
    LaunchedEffect(taskAnchor) {
        val id = taskAnchor ?: return@LaunchedEffect
        val index = messages.indexOfFirst { it.id == id }
        if (index < 0 || viewportHeight <= 0) return@LaunchedEffect
        // Make the latest reply reachable before measuring how much space it actually needs.
        val reserve = (viewportHeight - 2 * historyPadding - 1).coerceAtLeast(0)
        taskReserve = reserve
        try {
            snapshotFlow { list.layoutInfo.afterContentPadding }.first { it >= historyPadding + reserve }
            list.animateScrollToItem(index + beforeOffset)
            val layout = list.layoutInfo
            val end = layout.visibleItemsInfo.lastOrNull { it.key == "bottom" || it.key == "newer" }
            taskReserve = if (end == null) 0 else
                (layout.viewportEndOffset - end.offset - end.size - historyPadding).coerceAtLeast(0)
        } catch (error: CancellationException) {
            if (taskAnchor == id) {
                taskAnchor = null
                taskReserve = 0
            }
            throw error
        }
    }
    val last = messages.lastOrNull()
    LaunchedEffect(list, last?.id, showAt, hideAt, endSpacing) {
        snapshotFlow {
            if (!list.canScrollForward) 0f else {
                val layout = list.layoutInfo
                val end = layout.visibleItemsInfo.lastOrNull { item -> item.key == "bottom" || item.key == last?.id }
                if (end != null) (end.offset + end.size + layout.afterContentPadding - taskReserve - layout.viewportEndOffset +
                    if (end.key == "bottom") 0f else endSpacing).coerceAtLeast(0f)
                // A restored or rebuilt list can be away from the tail without any gesture distance.
                else if (distanceTravelled == 0f && !manualScroll && layout.visibleItemsInfo.isNotEmpty()) showAt + 1f
                else distanceTravelled
            }
        }.collect { distance ->
            if (!list.canScrollForward) distanceTravelled = 0f
            showReturn = distance > showAt || (showReturn && distance > hideAt)
        }
    }
    LaunchedEffect(state.historyRequest, bottomIndex, last?.id, last?.content?.length, last?.reasoning?.length,
        last?.activities?.size, last?.files?.size, last?.status, follow, state.newer, viewportHeight) {
        if (messages.isNotEmpty() && follow && state.newer == null && viewportHeight > 0)
            list.scrollToItem(bottomIndex)
    }
    LaunchedEffect(list, state.before, state.newer, messages.size) {
        snapshotFlow { list.isScrollInProgress to list.layoutInfo.visibleItemsInfo.map { it.key } }
            .collect { (scrolling, visible) ->
                if (scrolling && manualScroll && "older" in visible) model.older()
                if (scrolling && manualScroll && "newer" in visible) model.newer()
            }
    }
    Box(Modifier.fillMaxWidth().weight(1f)) {
        when {
            state.loading && messages.isEmpty() -> CircularProgressIndicator(Modifier.align(Alignment.Center))
            messages.isEmpty() -> {
                if (state.currentArchived) Text("暂无消息", Modifier.align(Alignment.Center),
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            else -> LazyColumn(state = list, modifier = Modifier.fillMaxSize().nestedScroll(scrolling),
                contentPadding = PaddingValues(start = 14.dp, top = 12.dp, end = 14.dp,
                    bottom = 12.dp + with(density) { taskReserve.toDp() }),
                verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (state.before != null) item(key = "older") {
                    TextButton(model::older, Modifier.fillMaxWidth(), enabled = !state.olderLoading) {
                        Text(if (state.olderLoading) "正在读取…" else "加载更早消息")
                    }
                }
                items(messages, key = MobileMessage::id) { message ->
                    val actionEnabled = !busy && !state.submitting && !state.selectionSaving && !state.loading &&
                        !state.uncertain && !state.currentArchived && state.optimistic?.id != message.id
                    MessageBubble(message, model.accountGateway(), actionEnabled, selectedTurns.isNotEmpty(), message.turnId in selectedTurns,
                        highlighted = message.id == highlighted,
                        edit = { onEdit(message) }, retry = { retry(message) }, select = { toggleTurn(message.turnId) },
                        extractions = { openExtractions(message) }, openFile = openFile, taskExpansion = { expanded ->
                            if (expanded) {
                                follow = false
                                taskAnchor = message.id
                            } else if (taskAnchor == message.id) {
                                taskAnchor = null
                                taskReserve = 0
                            }
                        })
                }
                if (state.newer != null) item(key = "newer") {
                    TextButton(model::newer, Modifier.fillMaxWidth(), enabled = !state.newerLoading) {
                        Text(if (state.newerLoading) "正在读取…" else "加载更新消息")
                    }
                } else item(key = "bottom") {
                    Spacer(Modifier.height(1.dp))
                }
            }
        }
        val latestAssistant = messages.lastOrNull { it.role == "assistant" }
        val running = state.activeRun != null || latestAssistant?.status in setOf("pending", "running")
        NativeReturnToBottom((showReturn || state.newer != null) && !state.loading && messages.isNotEmpty(),
            running, !state.submitting, Modifier.align(Alignment.BottomCenter).padding(bottom = 8.dp)) {
            manualScroll = false
            taskAnchor = null
            taskReserve = 0
            if (state.newer != null) {
                follow = true
                model.latest()
            } else scope.launch {
                follow = false
                list.animateScrollToItem(bottomIndex)
                follow = true
            }
        }
    }
}

/** Keep the icon centered in a narrow header action without a press ripple. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NativeHeaderIconButton(label: String, enabled: Boolean, onClick: () -> Unit, content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalRippleConfiguration provides null) {
        IconButton(onClick, Modifier.size(width = 32.dp, height = 48.dp).semantics { contentDescription = label },
            enabled = enabled, content = content)
    }
}

private enum class RefreshFeedback(val label: String) {
    Idle("刷新当前对话"), Loading("正在刷新"), Done("刷新完成"), Failed("刷新失败")
}

/** Render user bubbles, assistant content and their turn-level actions. */
@Composable
private fun MessageBubble(message: MobileMessage, api: NativeGateway?, editable: Boolean, selecting: Boolean, selected: Boolean,
                          highlighted: Boolean, edit: () -> Unit, retry: () -> Unit, select: () -> Unit,
                          extractions: () -> Unit, openFile: (MobileFile) -> Unit, taskExpansion: (Boolean) -> Unit) {
    if (message.role == "event") {
        Text(message.content, Modifier.fillMaxWidth().padding(vertical = 6.dp),
            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    val user = message.role == "user"
    val content = if (message.files.any { !isNativeImage(it.name, it.mime) }) {
        val compact = message.content.trimEnd()
        if (compact.isEmpty() || message.content.substring(compact.length).any { it == '\n' || it == '\r' }) compact else message.content
    } else message.content
    val shape = MaterialTheme.shapes.medium
    val showChoice = selecting && message.turnId.isNotBlank()
    BoxWithConstraints(Modifier.fillMaxWidth().heightIn(min = if (showChoice) 48.dp else 0.dp)) {
        val availableWidth = if (showChoice) maxWidth - 48.dp else maxWidth
        if (showChoice) {
            Checkbox(selected, { select() }, enabled = editable,
                modifier = Modifier.align(Alignment.TopStart).size(48.dp)
                    .semantics { contentDescription = "选择整轮消息" })
        }
        Column(Modifier.align(if (user) Alignment.CenterEnd else Alignment.CenterStart)
            .then(if (user) Modifier.widthIn(max = minOf(maxWidth * .86f, availableWidth))
                else Modifier.padding(start = if (showChoice) 48.dp else 0.dp).fillMaxWidth()),
            horizontalAlignment = if (user) Alignment.End else Alignment.Start) {
            Column(Modifier.then(when {
                highlighted -> Modifier.border(2.dp, MaterialTheme.colorScheme.primary, shape)
                selected -> Modifier.border(1.dp, MaterialTheme.colorScheme.primary.copy(alpha = .6f), shape)
                else -> Modifier
            })
                .then(if (user) Modifier.background(MaterialTheme.colorScheme.primaryContainer, shape)
                    else Modifier.fillMaxWidth().background(
                        if (selected) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent, shape))
                .padding(horizontal = if (user) 12.dp else 4.dp, vertical = 8.dp),
                horizontalAlignment = if (user) Alignment.End else Alignment.Start) {
                if (!user && message.assistant.isNotBlank()) Text(message.assistant, style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.SemiBold)
                if (!user) NativeTaskProcess(message, taskExpansion)
                val files = message.files.map { NativeDraftFile(it.id, it.name, file = it) }
                if (user) NativeAttachmentCards(files, api, openFile, compact = true)
                if (content.isNotEmpty()) SelectionContainer {
                    if (user) Text(content, color = MaterialTheme.colorScheme.onPrimaryContainer)
                    else Text(remember(content) { inlineMarkdown(content) }, lineHeight = 23.sp)
                } else if (!user && message.status in setOf("running", "pending")) {
                    Text("正在生成…", style = MaterialTheme.typography.bodySmall)
                }
                if (!user) NativeAttachmentCards(files, api, openFile)
                NativeCapabilityTags(message.capabilities, compact = user)
                ErrorText(message.error)
                if (user && message.status == "pending") Text("等待主机确认", style = MaterialTheme.typography.labelSmall)
                if (editable && !selecting && !user && message.status in setOf("failed", "cancelled", "interrupted"))
                    TextButton(retry, contentPadding = PaddingValues(0.dp)) { Text("重试") }
            }
            NativeMessageMeta(message, editable, selecting, edit, select, extractions)
        }
    }
}

/** Offer verified workspace files when deleting an entire conversation. */
@Composable
internal fun ConfirmConversationDeletion(id: String, title: String, detail: String, gateway: NativeGateway?,
                                         dismiss: () -> Unit, confirm: (String?) -> Unit) {
    var preview by remember(id) { mutableStateOf<Pair<String, List<String>>?>(null) }
    var loading by remember(id) { mutableStateOf(true) }
    var cleanup by remember(id) { mutableStateOf(false) }
    LaunchedEffect(id, gateway) {
        try {
            preview = gateway?.conversationWorkspaceFiles(id)
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
        } finally { loading = false }
    }
    AlertDialog(dismiss, title = { Text(title) }, text = {
        Column {
            Text(detail)
            if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            preview?.second?.takeIf { it.isNotEmpty() }?.let { files ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(cleanup, { cleanup = it })
                    Text("同时移除 ${files.size} 个关联的工作区生成文件")
                }
                Column(Modifier.heightIn(max = 180.dp).verticalScroll(rememberScrollState())) {
                    files.forEach { Text(it) }
                }
            }
        }
    }, confirmButton = { Button({ confirm(preview?.first?.takeIf { cleanup }) }, enabled = !loading) { Text("删除") } },
        dismissButton = { TextButton(dismiss) { Text("取消") } })
}

/** Confirm destructive chat actions with their target and a distinct delete button. */
@Composable
private fun ConfirmChatDeletion(title: String, detail: String, dismiss: () -> Unit, confirm: () -> Unit) {
    AlertDialog(dismiss, title = { Text(title) }, text = { Text(detail) },
        icon = { RavenIcon(RavenGlyph.Delete, Modifier.size(24.dp), MaterialTheme.colorScheme.error) },
        confirmButton = {
            Button(confirm, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error,
                contentColor = MaterialTheme.colorScheme.onError)) { Text("删除") }
        },
        dismissButton = { TextButton(dismiss) { Text("取消") } })
}

/** Basic native Markdown presentation while preserving unrecognized content as plain text. */
private fun inlineMarkdown(text: String): AnnotatedString = buildAnnotatedString {
    val tokens = Regex("(?s)```[^\n]*\n.*?```|[*][*][^*\n]+[*][*]|`[^`\n]+`")
    var start = 0
    for (match in tokens.findAll(text)) {
        append(text.substring(start, match.range.first))
        val token = match.value
        when {
            token.startsWith("```") -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = Color(0x308D9DAE))) {
                append(token.substringAfter('\n').dropLast(3))
            }
            token.startsWith("**") -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(token.drop(2).dropLast(2)) }
            else -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(token.drop(1).dropLast(1)) }
        }
        start = match.range.last + 1
    }
    append(text.substring(start))
}

@Composable
private fun ErrorText(value: String, modifier: Modifier = Modifier) {
    if (value.isNotBlank()) Text(value, modifier, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun EditTextDialog(title: String, initial: String, max: Int, dismiss: () -> Unit, commit: (String) -> Unit) {
    var value by rememberSaveable { mutableStateOf(initial) }
    AlertDialog(onDismissRequest = dismiss, title = { Text(title) },
        text = { OutlinedTextField(value, { if (it.length <= max) value = it }, Modifier.fillMaxWidth(),
            minLines = 1, maxLines = 6, shape = MaterialTheme.shapes.small) },
        confirmButton = { TextButton({ dismiss(); commit(value.trim()) }, enabled = value.isNotBlank()) { Text("确认") } },
        dismissButton = { TextButton(dismiss) { Text("取消") } })
}
