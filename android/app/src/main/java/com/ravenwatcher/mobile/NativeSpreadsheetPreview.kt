package com.ravenwatcher.mobile

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import java.io.IOException
import kotlinx.coroutines.CancellationException
import org.json.JSONObject

private const val MAX_GRID_COLUMNS = 80
private const val MAX_GRID_PAGE_SIZE = 100

/** A zero-based worksheet and row offset sent to the host. */
internal data class NativeGridRequest(val sheet: Int = 0, val offset: Int = 0)

/** One bounded slice of the spreadsheet and the metadata needed to navigate it. */
internal data class NativeGridPage(
    val sheets: List<String>, val rows: List<List<String>>, val rowCount: Int,
    val columns: Int, val widths: List<Int>, val columnsTruncated: Boolean, val pageSize: Int,
)

/** Decode the shared layout response and bound what the native grid can render. */
internal fun decodeNativeGridPage(payload: JSONObject): NativeGridPage {
    if (payload.optString("kind") != "grid") throw IOException("主服务未返回表格预览")
    val names = payload.getJSONArray("sheets")
    val data = payload.getJSONArray("rows")
    val columns = payload.getInt("columns").coerceIn(0, MAX_GRID_COLUMNS)
    val pageSize = payload.getInt("page_size").coerceIn(1, MAX_GRID_PAGE_SIZE)
    val widths = payload.optJSONArray("widths")
    val sheets = List(names.length()) { names.getString(it) }
    val rows = List(minOf(data.length(), pageSize)) { index ->
        val row = data.getJSONArray(index)
        List(minOf(row.length(), columns)) { row.optString(it) }
    }
    return NativeGridPage(sheets, rows, payload.getInt("row_count").coerceAtLeast(0), columns,
        List(columns) { widths?.optInt(it, 96) ?: 96 }, payload.optBoolean("columns_truncated"), pageSize)
}

/** Keep the last successful page visible while a new sheet or page is loading. */
private data class NativeGridViewState(
    val page: NativeGridPage? = null, val displayed: NativeGridRequest = NativeGridRequest(),
    val loading: Boolean = true, val error: String = "",
)

/** Render a paged spreadsheet without loading the original workbook on the phone. */
@Composable
internal fun NativeSpreadsheetPreview(file: MobileFile, api: NativeGateway, modifier: Modifier = Modifier) {
    var request by remember { mutableStateOf(NativeGridRequest()) }
    var retry by remember { mutableIntStateOf(0) }
    var state by remember { mutableStateOf(NativeGridViewState()) }
    /** Switching pages also retries a failed request when the user selects it again. */
    fun selectPage(target: NativeGridRequest) {
        if (target == request && state.error.isNotBlank()) retry++
        else request = target
    }
    LaunchedEffect(file, api, request, retry) {
        val requested = request
        state = state.copy(loading = true, error = "")
        try {
            state = NativeGridViewState(api.fileGrid(file, requested), requested, loading = false)
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            state = state.copy(loading = false, error = failure.message ?: "无法读取表格预览")
        }
    }

    val page = state.page
    val shown = state.displayed
    Column(modifier.fillMaxWidth()) {
        if (page != null && page.sheets.size > 1) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                page.sheets.forEachIndexed { index, title ->
                    FilterChip(selected = index == shown.sheet, enabled = !state.loading,
                        onClick = { selectPage(NativeGridRequest(sheet = index)) },
                        label = { Text(title, Modifier.widthIn(max = 180.dp), maxLines = 1, overflow = TextOverflow.Ellipsis) })
                }
            }
        }
        if (state.loading) {
            LinearProgressIndicator(Modifier.fillMaxWidth())
            if (page == null) Text("正在读取表格…", Modifier.padding(12.dp), style = MaterialTheme.typography.bodySmall)
        }
        if (state.error.isNotBlank()) {
            Text(state.error, Modifier.padding(horizontal = 12.dp, vertical = 6.dp), color = MaterialTheme.colorScheme.error)
            TextButton({ retry++ }, Modifier.padding(horizontal = 4.dp)) { Text("重试预览") }
        }
        if (page == null) return@Column
        if (page.rows.isEmpty() || page.columns == 0) {
            Text("当前工作表没有可显示的数据", Modifier.weight(1f).padding(12.dp), style = MaterialTheme.typography.bodySmall)
        } else key(shown.sheet) {
            NativeGridTable(page, shown.offset, Modifier.weight(1f))
        }
        if (page.columnsTruncated) {
            Text("预览前 ${page.columns} 列，完整表格可下载查看。", Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (page.rowCount > page.pageSize) {
            HorizontalDivider()
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                TextButton({ selectPage(shown.copy(offset = (shown.offset - page.pageSize).coerceAtLeast(0))) },
                    enabled = !state.loading && shown.offset > 0) { Text("上一页") }
                Text("${shown.offset + 1}–${shown.offset + page.rows.size} / ${page.rowCount} 行",
                    Modifier.weight(1f), style = MaterialTheme.typography.labelMedium,
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                TextButton({ selectPage(shown.copy(offset = shown.offset + page.pageSize)) },
                    enabled = !state.loading && shown.offset + page.pageSize < page.rowCount) { Text("下一页") }
            }
        }
    }
}

/** Scroll the column headings with their cells while keeping the headings above the row list. */
@Composable
private fun NativeGridTable(page: NativeGridPage, offset: Int, modifier: Modifier) {
    val colors = MaterialTheme.colorScheme
    val widths = remember(page.widths) { page.widths.map { it.coerceIn(64, 220).dp } }
    val indexWidth = 58.dp
    val rowHeight = with(LocalDensity.current) { MaterialTheme.typography.bodySmall.lineHeight.toDp() * 2 + 12.dp }
    val tableWidth = widths.fold(indexWidth, Dp::plus)
    val list = rememberLazyListState()
    LaunchedEffect(offset) { list.scrollToItem(0) }
    Box(modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
        Column(Modifier.width(tableWidth).fillMaxHeight()) {
            Row(Modifier.background(colors.surfaceContainer)) {
                NativeGridCell("行", indexWidth, rowHeight, heading = true)
                widths.forEachIndexed { column, width ->
                    val label = if (column < 26) "${'A' + column}" else "${'A' + (column / 26 - 1)}${'A' + (column % 26)}"
                    NativeGridCell(label, width, rowHeight, heading = true)
                }
            }
            HorizontalDivider()
            LazyColumn(Modifier.weight(1f), state = list) {
                itemsIndexed(page.rows) { index, cells ->
                    Row(Modifier.background(if (index % 2 == 0) colors.surface else colors.surfaceContainerLow)) {
                        NativeGridCell((offset + index + 1).toString(), indexWidth, rowHeight, heading = true)
                        widths.forEachIndexed { column, width ->
                            NativeGridCell(cells.getOrElse(column) { "" }, width, rowHeight)
                        }
                    }
                    HorizontalDivider()
                }
            }
        }
    }
}

/** Give long values room for two lines while keeping columns aligned across rows. */
@Composable
private fun NativeGridCell(value: String, width: Dp, height: Dp, heading: Boolean = false) {
    val colors = MaterialTheme.colorScheme
    Row(Modifier.width(width).height(height).background(if (heading) colors.surfaceContainer else Color.Transparent),
        verticalAlignment = Alignment.CenterVertically) {
        Text(value, Modifier.weight(1f).padding(horizontal = 8.dp), maxLines = 2, overflow = TextOverflow.Ellipsis,
            style = MaterialTheme.typography.bodySmall,
            color = if (heading) colors.onSurfaceVariant else colors.onSurface)
        VerticalDivider()
    }
}
