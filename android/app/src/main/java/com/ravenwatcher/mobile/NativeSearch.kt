package com.ravenwatcher.mobile

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.*
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/** Native subpage shell shared by chat search, preview and settings. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun NativeSubpage(title: String, close: () -> Unit, actions: @Composable RowScope.() -> Unit = {},
                           titleStyle: TextStyle? = null, glassHeader: Boolean = false,
                           content: @Composable ColumnScope.() -> Unit) {
    BackHandler(onBack = close)
    Scaffold(Modifier.fillMaxSize(), contentWindowInsets = WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal),
        topBar = {
            TopAppBar(title = { Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis,
                style = titleStyle ?: MaterialTheme.typography.titleLarge) },
                modifier = if (glassHeader) Modifier.nativeGlass() else Modifier,
                colors = if (glassHeader) TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent)
                    else TopAppBarDefaults.topAppBarColors(),
                navigationIcon = {
                    IconButton(close, Modifier.semantics { contentDescription = "返回" }) { Text("‹", style = MaterialTheme.typography.headlineMedium) }
                }, actions = actions, expandedHeight = 52.dp)
        }) { insets ->
        Column(Modifier.fillMaxSize().padding(insets).consumeWindowInsets(insets)
            .windowInsetsPadding(WindowInsets.navigationBars.union(WindowInsets.ime).only(WindowInsetsSides.Bottom)),
            content = content)
    }
}

/** Optional expanded result content. */
internal data class SearchDetail(val text: String = "", val error: String = "", val loading: Boolean = false)

/** Keyword, filters and loaded pages for the current conversation search. */
internal data class NativeSearchState(
    val draft: String = "", val query: String = "", val answers: Boolean = true, val questions: Boolean = false,
    val hits: List<MobileSearchHit> = emptyList(), val cursor: String? = null, val busy: Boolean = false, val error: String = "",
)

/** Reading position and loaded results carried across closing and reopening the search page. */
internal data class NativeSearchSnapshot(
    val state: NativeSearchState = NativeSearchState(),
    val index: Int = 0, val offset: Int = 0,
    val expanded: String? = null, val detail: SearchDetail = SearchDetail(),
    val restartFirstPage: Boolean = false,
)

/** A detached page can save only to the session object it originally opened. */
internal class NativeSearchSession(var snapshot: NativeSearchSnapshot = NativeSearchSnapshot())

/** Search only the active conversation and open its server-side message window. */
@Composable
internal fun NativeSearch(conversation: String, model: NativeChatModel, close: () -> Unit) {
    val session = remember(conversation, model) { model.searchSession(conversation) }
    val restored = remember(session) { session.snapshot }
    var state by remember(session) { mutableStateOf(restored.state) }
    var expanded by remember(session) { mutableStateOf(restored.expanded) }
    var detail by remember(session) { mutableStateOf(restored.detail) }
    var detailJob by remember { mutableStateOf<Job?>(null) }
    var job by remember { mutableStateOf<Job?>(null) }
    var jumping by remember { mutableStateOf(false) }
    var jumpError by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    val results = rememberLazyListState(restored.index, restored.offset)
    DisposableEffect(session, results) {
        onDispose {
            val restart = state.busy && state.cursor == null
            session.snapshot = NativeSearchSnapshot(
                state.copy(busy = false),
                if (restart) 0 else results.firstVisibleItemIndex,
                if (restart) 0 else results.firstVisibleItemScrollOffset,
                expanded.takeUnless { detail.loading }, if (detail.loading) SearchDetail() else detail,
                restartFirstPage = restart,
            )
        }
    }

    /** Cancel superseded requests and preserve the loaded rows when paging. */
    fun search(query: String, next: Boolean = false) {
        val previous = state
        val api = model.accountGateway() ?: return
        if (jumping || (next && (previous.busy || previous.cursor == null))) return
        job?.cancel()
        if (!next && query.isNotBlank()) focus.clearFocus()
        state = previous.copy(query = query, hits = if (next) previous.hits else emptyList(),
            cursor = if (next) previous.cursor else null, busy = query.isNotBlank() && (previous.answers || previous.questions), error = "")
        if (!next) {
            jumpError = ""
            detailJob?.cancel()
            expanded = null
        }
        job = scope.launch {
            if (!next) results.scrollToItem(0)
            if (query.isBlank() || !previous.answers && !previous.questions) return@launch
            try {
                val page = api.search(conversation, query, previous.answers, previous.questions, if (next) previous.cursor else null)
                state = state.copy(hits = (state.hits + page.hits).distinctBy(MobileSearchHit::id),
                    cursor = page.next.takeUnless { next && it == previous.cursor }, busy = false)
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                state = state.copy(busy = false, error = error.message ?: "搜索失败")
            }
        }
    }

    val cursor = state.cursor
    val reachedEnd by remember {
        derivedStateOf { results.layoutInfo.visibleItemsInfo.any { it.key == "search-page-end" } }
    }
    LaunchedEffect(session) {
        if (restored.restartFirstPage) search(state.query)
    }
    LaunchedEffect(cursor, reachedEnd, state.busy, state.error, jumping) {
        if (cursor != null && reachedEnd && !state.busy && !jumping && state.error.isBlank()) search(state.query, next = true)
    }

    /** Expand the selected result without changing the submitted query. */
    fun toggleDetail(hit: MobileSearchHit) {
        detailJob?.cancel()
        if (expanded == hit.id) {
            expanded = null
            return
        }
        val api = model.accountGateway() ?: return
        expanded = hit.id
        detail = SearchDetail(loading = true)
        detailJob = scope.launch {
            try {
                val message = api.messageWindow(conversation, hit.id, limit = 0).messages.firstOrNull()
                detail = SearchDetail(text = message?.content.orEmpty())
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                detail = SearchDetail(error = error.message ?: "无法读取详情")
            }
        }
    }

    /** Close the search only when the requested message was loaded. */
    fun jump(hit: MobileSearchHit) {
        if (jumping) return
        jumping = true
        jumpError = ""
        scope.launch {
            try {
                if (model.jumpTo(conversation, hit.id)) close()
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                jumpError = error.message ?: "无法定位这条消息"
            } finally { jumping = false }
        }
    }

    NativeSubpage("搜索当前对话", close) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            NativeSearchField(state.draft, { state = state.copy(draft = it.take(160)) }, Modifier.weight(1f)
                .onPreviewKeyEvent { key ->
                    if (key.key == Key.Enter && key.type == KeyEventType.KeyUp) { search(state.draft.trim()); true } else false
                },
                placeholder = "搜索当前对话", submit = { search(state.draft.trim()) },
                clear = if (jumping) null else ({ state = state.copy(draft = ""); search("") }), compact = true)
            Button({ search(state.draft.trim()) }, enabled = !jumping && state.draft.isNotBlank() && (state.answers || state.questions),
                shape = MaterialTheme.shapes.extraSmall, modifier = Modifier.heightIn(min = 36.dp),
                contentPadding = PaddingValues(horizontal = 12.dp)) {
                Text("搜索", style = MaterialTheme.typography.labelMedium)
            }
        }
        Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SearchTypeChip("检索回答", state.answers, enabled = !jumping) {
                state = state.copy(answers = !state.answers)
                search(state.draft.trim())
            }
            SearchTypeChip("检索问题", state.questions, enabled = !jumping) {
                state = state.copy(questions = !state.questions)
                search(state.draft.trim())
            }
        }
        if (jumping || (state.busy && state.cursor == null)) LinearProgressIndicator(Modifier.fillMaxWidth()) else HorizontalDivider()
        if (jumpError.isNotBlank()) Text(jumpError, Modifier.padding(14.dp), color = MaterialTheme.colorScheme.error)
        if (state.cursor == null && state.error.isNotBlank()) Text(state.error, Modifier.padding(14.dp), color = MaterialTheme.colorScheme.error)
        if (!state.answers && !state.questions) Text("请选择至少一种消息", Modifier.padding(14.dp))
        else if (!state.busy && state.error.isBlank() && state.query.isNotBlank() && state.hits.isEmpty())
            Text("没有找到相关消息", Modifier.padding(14.dp))
        LazyColumn(Modifier.fillMaxWidth().weight(1f), state = results, contentPadding = PaddingValues(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)) {
            items(state.hits, key = MobileSearchHit::id) { hit ->
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(start = 12.dp, end = 8.dp, top = 10.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            val question = hit.role == "user"
                            RavenIcon(if (question) RavenGlyph.Question else RavenGlyph.Reply, Modifier.size(15.dp),
                                MaterialTheme.colorScheme.primary)
                            Text(if (question) "提问" else "回答", style = MaterialTheme.typography.labelMedium,
                                fontWeight = FontWeight.SemiBold)
                            Text(hit.date.replace('T', ' ').take(16), style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        val isOpen = expanded == hit.id
                        val text = if (!isOpen) hit.excerpt else when {
                            detail.loading -> "正在读取详情…"
                            detail.error.isNotBlank() -> detail.error
                            else -> detail.text
                        }
                        SearchSnippet(text, state.query, isOpen)
                        Row(Modifier.align(Alignment.End)) {
                            TextButton({ toggleDetail(hit) }) {
                                Text(if (expanded == hit.id) "收起" else "详情")
                            }
                            TextButton({ jump(hit) }, enabled = !state.busy && !jumping) { Text("跳转") }
                        }
                    }
                }
            }
            if (state.cursor != null) item(key = "search-page-end") {
                if (state.error.isNotBlank()) Column {
                    Text(state.error, color = MaterialTheme.colorScheme.error)
                    TextButton({ search(state.query, next = true) }) { Text("重试加载更多") }
                }
                else if (state.busy) Text("正在加载更多…", style = MaterialTheme.typography.labelMedium)
                else Spacer(Modifier.height(1.dp))
            }
        }
    }
}

/** Keep inactive search types quiet and mark selected types with a check. */
@Composable
private fun SearchTypeChip(label: String, selected: Boolean, enabled: Boolean, toggle: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    FilterChip(selected = selected, onClick = toggle, enabled = enabled, border = null,
        colors = FilterChipDefaults.filterChipColors(
            labelColor = colors.onSurfaceVariant,
            selectedContainerColor = colors.secondaryContainer,
            selectedLabelColor = colors.onSecondaryContainer,
        ),
        leadingIcon = if (selected) ({ Text("✓", color = colors.primary, style = MaterialTheme.typography.labelLarge) }) else null,
        label = { Text(label, fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal) })
}

/** Share a single-line field and use a tighter size in catalog sheets. */
@Composable
internal fun NativeSearchField(value: String, change: (String) -> Unit, modifier: Modifier, placeholder: String,
                               submit: () -> Unit, clear: (() -> Unit)? = null, compact: Boolean = false) {
    val colors = MaterialTheme.colorScheme
    val text = if (compact) MaterialTheme.typography.bodySmall else MaterialTheme.typography.bodyMedium
    val shape = if (compact) MaterialTheme.shapes.extraSmall else MaterialTheme.shapes.small
    val height = if (compact) 36.dp else 48.dp
    val inset = if (compact) 8.dp else 12.dp
    val showClear = clear != null && value.isNotEmpty()
    val interaction = remember { MutableInteractionSource() }
    val focused by interaction.collectIsFocusedAsState()
    BasicTextField(value, change,
        modifier.semantics { contentDescription = placeholder },
        singleLine = true, textStyle = text.copy(color = colors.onSurface), cursorBrush = SolidColor(colors.primary),
        interactionSource = interaction,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { submit() }),
        decorationBox = { field ->
            Row(Modifier.fillMaxWidth().heightIn(min = height)
                .background(if (focused) colors.surface else colors.surfaceContainerLow, shape)
                .border(1.dp, if (focused) colors.primary else colors.outlineVariant, shape)
                .padding(start = inset, end = if (showClear) 0.dp else inset),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(if (compact) 6.dp else 8.dp)) {
                ChatGlyphIcon(ChatGlyph.Search, colors.onSurfaceVariant, Modifier.size(if (compact) 14.dp else 18.dp))
                Box(Modifier.weight(1f)) {
                    if (value.isEmpty()) Text(placeholder, style = text, color = colors.onSurfaceVariant, maxLines = 1,
                        overflow = TextOverflow.Ellipsis)
                    field()
                }
                if (clear != null && showClear) IconButton(clear,
                    Modifier.size(height).semantics { contentDescription = "清除搜索内容" }) { Text("×") }
            }
        })
}

/** Keep the first hit in view when the original snippet would hide it. */
@Composable
private fun SearchSnippet(text: String, query: String, expanded: Boolean) {
    val colors = MaterialTheme.colorScheme
    val highlight = SpanStyle(color = colors.onTertiaryContainer, background = colors.tertiaryContainer,
        fontWeight = FontWeight.Medium)
    val marked = remember(text, query, highlight) { highlightSearchMatches(text, query, highlight) }
    if (expanded) {
        Text(marked, Modifier.padding(top = 5.dp))
        return
    }
    val firstHit = remember(text, query) { if (query.isBlank()) -1 else text.indexOf(query, ignoreCase = true) }
    val measurer = rememberTextMeasurer()
    val style = LocalTextStyle.current
    BoxWithConstraints(Modifier.fillMaxWidth().padding(top = 5.dp)) {
        val width = with(LocalDensity.current) { maxWidth.roundToPx() }
        val excerpt = if (firstHit > 0) {
            val layout = measurer.measure(marked, style, maxLines = 3, overflow = TextOverflow.Ellipsis,
                constraints = Constraints(maxWidth = width))
            if (firstHit + query.length > layout.getLineEnd(layout.lineCount - 1, visibleEnd = true)) {
                remember(text, query, highlight, firstHit) { highlightSearchMatches("…" + text.substring(firstHit), query, highlight) }
            } else marked
        } else marked
        Text(excerpt, style = style, maxLines = 3, overflow = TextOverflow.Ellipsis)
    }
}

/** Apply highlight spans to literal, case-insensitive matches. */
private fun highlightSearchMatches(text: String, query: String, highlight: SpanStyle): AnnotatedString =
    buildAnnotatedString {
        var start = 0
        while (query.isNotBlank() && start < text.length) {
            val found = text.indexOf(query, startIndex = start, ignoreCase = true)
            if (found < 0) break
            append(text.substring(start, found))
            start = found + query.length
            withStyle(highlight) { append(text.substring(found, start)) }
        }
        append(text.substring(start))
    }
