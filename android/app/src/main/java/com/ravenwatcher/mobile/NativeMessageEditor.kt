package com.ravenwatcher.mobile

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp

private const val MESSAGE_EDIT_LIMIT = 100_000

/** Edit a saved message in a bottom sheet with actions outside the scrolling text field. */
@Composable
internal fun NativeMessageEditor(message: MobileMessage, dismiss: () -> Unit, resend: (String) -> Unit) {
    var draft by rememberSaveable(message.id) { mutableStateOf(message.content) }
    val container = MaterialTheme.colorScheme.surfaceContainerHighest
    NativeSelectionSheet("编辑消息", dismiss) {
        TextField(draft, { if (it.length <= MESSAGE_EDIT_LIMIT) draft = it },
            Modifier.fillMaxWidth().weight(1f, fill = false).heightIn(max = 280.dp)
                .semantics { contentDescription = "消息正文" },
            placeholder = { Text("输入消息") },
            minLines = 3, maxLines = 10, shape = RoundedCornerShape(14.dp),
            textStyle = MaterialTheme.typography.bodyLarge,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Default),
            colors = TextFieldDefaults.colors(focusedContainerColor = container, unfocusedContainerColor = container,
                focusedIndicatorColor = MaterialTheme.colorScheme.primary, unfocusedIndicatorColor = MaterialTheme.colorScheme.outlineVariant))
        HorizontalDivider(Modifier.padding(top = 14.dp), color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = .7f))
        Row(Modifier.fillMaxWidth().padding(top = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End), verticalAlignment = Alignment.CenterVertically) {
            TextButton(dismiss) { Text("取消") }
            Button({ resend(draft.trim()) }, enabled = draft.isNotBlank()) { Text("重新发送") }
        }
    }
}

