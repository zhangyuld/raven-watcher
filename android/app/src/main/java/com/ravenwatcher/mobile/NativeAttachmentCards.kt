package com.ravenwatcher.mobile

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.io.File
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val thumbnails = object : LruCache<Pair<NativeGateway, String>, Bitmap>(6 * 1024 * 1024) {
    override fun sizeOf(key: Pair<NativeGateway, String>, value: Bitmap): Int = value.byteCount
}

/** Show persisted attachments and staged uploads using the same tile layout. */
@Composable
internal fun NativeAttachmentCards(items: List<NativeDraftFile>, api: NativeGateway?, open: (MobileFile) -> Unit,
                                   remove: ((NativeDraftFile) -> Unit)? = null, retry: ((NativeDraftFile) -> Unit)? = null,
                                   compact: Boolean = false) {
    if (items.isEmpty()) return
    Row((if (compact) Modifier else Modifier.fillMaxWidth()).horizontalScroll(rememberScrollState()).padding(vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        items.forEach { item -> key(item.key) { AttachmentCard(item, api, open, remove, retry) } }
    }
}

/** Display a bounded thumbnail or a type glyph, with draft actions at the card edge. */
@Composable
private fun AttachmentCard(item: NativeDraftFile, api: NativeGateway?, open: (MobileFile) -> Unit,
                           remove: ((NativeDraftFile) -> Unit)?, retry: ((NativeDraftFile) -> Unit)?) {
    val context = LocalContext.current
    val file = item.file
    val photo = file != null && isNativeImage(file.name, file.mime)
    val thumbnail by produceState<Bitmap?>(null, api, file) {
        value = if (api != null && file != null && photo) loadThumbnail(context, api, file) else null
    }
    val colors = MaterialTheme.colorScheme
    Surface(onClick = { if (file != null) open(file) else retry?.invoke(item) },
        enabled = file != null || (retry != null && item.error.isNotBlank()), modifier = Modifier.size(80.dp),
        color = colors.surfaceContainerLow, shape = MaterialTheme.shapes.small,
        border = androidx.compose.foundation.BorderStroke(1.dp, if (item.error.isBlank()) colors.outlineVariant else colors.error)) {
        Box(Modifier.fillMaxSize()) {
            val bitmap = thumbnail
            if (bitmap != null) {
                Image(bitmap.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                Text(item.name, Modifier.align(Alignment.BottomStart).fillMaxWidth().background(colors.surface.copy(alpha = .92f))
                    .padding(horizontal = 4.dp, vertical = 2.dp), maxLines = 1, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.labelSmall)
            } else Column(Modifier.align(Alignment.Center).padding(5.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                val extension = item.name.substringAfterLast('.', "").lowercase()
                val glyph = when {
                    photo -> RavenGlyph.Photo
                    extension in setOf("ppt", "pptx") -> RavenGlyph.Slides
                    extension in setOf("xlsx", "xls", "csv", "tsv") -> RavenGlyph.Table
                    else -> RavenGlyph.Document
                }
                RavenIcon(glyph, Modifier.size(23.dp), colors.primary)
                Text(item.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelSmall)
                if (file == null) Text(if (item.error.isBlank()) "上传中…" else "点击重试",
                    style = MaterialTheme.typography.labelSmall, color = if (item.error.isBlank()) colors.onSurfaceVariant else colors.error)
            }
            if (remove != null) IconButton({ remove(item) }, Modifier.align(Alignment.TopEnd).size(28.dp)
                .semantics { contentDescription = "移除附件 ${item.name}" }) {
                Surface(shape = MaterialTheme.shapes.extraSmall, color = colors.surface.copy(alpha = .94f)) {
                    Text("×", Modifier.padding(horizontal = 4.dp), style = MaterialTheme.typography.labelMedium)
                }
            }
        }
    }
}

/** Decode only a small sampled image and keep transient downloads in private cache. */
private suspend fun loadThumbnail(context: Context, api: NativeGateway, file: MobileFile): Bitmap? {
    val identity = api to file.id
    thumbnails.get(identity)?.let { return it }
    return withContext(Dispatchers.IO) {
        var temporary: File? = null
        try {
            val download = File.createTempFile("chat-thumb-", ".bin", context.cacheDir)
            temporary = download
            api.download(file.original, limit = 10L * 1024 * 1024) { download.outputStream() }
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(download.path, bounds)
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return@withContext null
            val length = maxOf(bounds.outWidth, bounds.outHeight)
            var sample = 1
            while (length / sample > 320) sample *= 2
            BitmapFactory.decodeFile(download.path, BitmapFactory.Options().apply { inSampleSize = sample })
                ?.also { thumbnails.put(identity, it) }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            null
        } finally {
            temporary?.delete()
        }
    }
}

/** Render selected references as removable draft chips or read-only message chips. */
@Composable
internal fun NativeCapabilityTags(items: List<MobileCapability>, remove: ((MobileCapability) -> Unit)? = null,
                                  compact: Boolean = false) {
    if (items.isEmpty()) return
    Row((if (compact) Modifier else Modifier.fillMaxWidth()).horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        items.forEach { item ->
            val title = "${if (item.kind == "skill") "技能" else "工具"} · ${item.name}"
            if (remove != null) InputChip(selected = true, onClick = { remove(item) }, label = { Text(title) },
                trailingIcon = { Text("×", style = MaterialTheme.typography.labelMedium) })
            else Surface(shape = MaterialTheme.shapes.extraSmall, color = MaterialTheme.colorScheme.secondaryContainer) {
                Text(title, Modifier.padding(horizontal = 6.dp, vertical = 3.dp), style = MaterialTheme.typography.labelSmall)
            }
        }
    }
}
