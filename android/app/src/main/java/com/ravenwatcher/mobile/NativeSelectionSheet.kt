package com.ravenwatcher.mobile

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/** Render typed settings choices without mixing them with chat action menus. */
internal data class NativeOption(val id: String, val label: String, val detail: String = "")

/** Open a native modal from the bottom, aligned to the right on wider screens. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun NativeSelectionSheet(title: String, dismiss: () -> Unit, back: (() -> Unit)? = null, glass: Boolean = false,
                                  content: @Composable ColumnScope.() -> Unit) {
    ModalBottomSheet(onDismissRequest = dismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        sheetMaxWidth = Dp.Unspecified, containerColor = Color.Transparent, dragHandle = null) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.BottomEnd) {
            Surface(Modifier.widthIn(max = 520.dp).fillMaxWidth(),
                color = if (glass) Color.Transparent else MaterialTheme.colorScheme.surfaceContainerLow,
                shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp)) {
                val material = if (glass) Modifier.nativeGlass() else Modifier
                Column(Modifier.fillMaxWidth().then(material).imePadding().padding(start = 18.dp, end = 18.dp, bottom = 12.dp)) {
                    BottomSheetDefaults.DragHandle(Modifier.align(Alignment.CenterHorizontally))
                    Row(Modifier.fillMaxWidth().padding(bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                        if (back != null) TextButton(back) { Text("返回") }
                    }
                    content()
                }
            }
        }
    }
}

/** Scroll a single-choice list independently of the underlying page. */
@Composable
internal fun NativeOptionList(options: List<NativeOption>, selected: String, choose: (String) -> Unit) {
    val selectedIndex = options.indexOfFirst { it.id == selected }
    val listState = rememberLazyListState((selectedIndex - 1).coerceAtLeast(0))
    val maxHeight = (LocalConfiguration.current.screenHeightDp * .54f).coerceAtLeast(100f).dp
    LazyColumn(Modifier.fillMaxWidth().heightIn(max = maxHeight).selectableGroup(), state = listState) {
        items(options, key = NativeOption::id) { option ->
            NativeOptionRow(option, option.id == selected) { choose(option.id) }
        }
    }
}

/** Show the selection state visually and through Android accessibility. */
@Composable
internal fun NativeOptionRow(option: NativeOption, selected: Boolean, choose: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
        .clip(MaterialTheme.shapes.small)
        .background(if (selected) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent)
        .selectable(selected, role = Role.RadioButton, onClick = choose)
        .padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(option.label, Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal)
        if (option.detail.isNotBlank()) Text(option.detail, style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        Box(Modifier.width(18.dp), contentAlignment = Alignment.Center) {
            if (selected) Text("✓", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.titleSmall)
        }
    }
}

