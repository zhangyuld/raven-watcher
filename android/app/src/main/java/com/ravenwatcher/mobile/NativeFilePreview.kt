package com.ravenwatcher.mobile

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import android.webkit.MimeTypeMap
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val PREVIEW_BYTES = 48L * 1024 * 1024
private const val EXPORT_BYTES = 100L * 1024 * 1024

private sealed interface NativePreviewContent {
    data class Photo(val bitmap: Bitmap) : NativePreviewContent
    data class Pdf(val file: File, val pages: Int) : NativePreviewContent
    data class Markdown(val html: String, val truncated: Boolean) : NativePreviewContent
    data class Plain(val text: String, val truncated: Boolean) : NativePreviewContent
}

/** Keep credentials and original file requests inside the authenticated app. */
@Composable
internal fun NativeFilePreview(file: MobileFile, model: NativeChatModel, close: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val api = remember(file) { model.accountGateway() }
    val extension = file.name.substringAfterLast('.', "").lowercase()
    val spreadsheet = extension in setOf("xlsx", "csv", "tsv")
    val markdown = extension == "md" || extension == "markdown"
    var content by remember(file) { mutableStateOf<NativePreviewContent?>(null) }
    var error by remember(file) { mutableStateOf("") }
    var actionError by remember(file) { mutableStateOf("") }
    var actionBusy by remember(file) { mutableStateOf(false) }
    var loading by remember(file) { mutableStateOf(!spreadsheet) }
    var retry by remember(file) { mutableIntStateOf(0) }
    val mime = file.mime.takeUnless { it.isBlank() || it == "application/octet-stream" } ?: run {
        MimeTypeMap.getSingleton().getMimeTypeFromExtension(file.name.substringAfterLast('.', "").lowercase())
            ?: "application/octet-stream"
    }
    val image = isNativeImage(file.name, mime)
    val title = safeFileName(file.name)
    val cache = remember(file) { mutableListOf<File>() }
    DisposableEffect(file) {
        onDispose { cache.forEach(File::delete) }
    }

    LaunchedEffect(file, retry) {
        if (spreadsheet) return@LaunchedEffect
        if (api == null) { error = "请重新登录"; loading = false; return@LaunchedEffect }
        loading = true
        error = ""
        try {
            content = loadNativePreview(api, context, file, mime) { cache.add(it) }
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            error = failure.message ?: "无法预览该文件"
        } finally { loading = false }
    }

    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(mime)) { uri ->
        if (uri == null || api == null) return@rememberLauncherForActivityResult
        actionBusy = true
        actionError = ""
        scope.launch {
            try {
                api.download(file.original, limit = EXPORT_BYTES) {
                    context.contentResolver.openOutputStream(uri, "wt") ?: throw IOException("无法写入选中的位置")
                }
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                actionError = failure.message ?: "下载失败"
            } finally { actionBusy = false }
        }
    }

    fun openOriginal() {
        val gateway = api ?: return
        actionBusy = true
        actionError = ""
        scope.launch {
            var target: File? = null
            try {
                val parent = withContext(Dispatchers.IO) {
                    File(context.cacheDir, "raven-open").also { it.mkdirs() }
                        .resolve(java.util.UUID.randomUUID().toString()).also { it.mkdirs() }
                }
                val original = parent.resolve(title)
                target = original
                gateway.download(file.original, limit = EXPORT_BYTES) { original.outputStream() }
                val uri = FileProvider.getUriForFile(context, context.packageName + ".files", original)
                context.startActivity(Intent.createChooser(Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), "打开文件"))
            } catch (failure: Exception) {
                target?.delete()
                if (failure is CancellationException) throw failure
                actionError = failure.message ?: "无法用系统应用打开"
            } finally { actionBusy = false }
        }
    }

    NativeSubpage(file.name, close, titleStyle = MaterialTheme.typography.labelLarge) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            val previewLabel = when {
                image -> "图片预览"
                spreadsheet -> "表格预览"
                markdown -> "Markdown 预览"
                else -> "文档预览"
            }
            Text(previewLabel, Modifier.weight(1f), maxLines = 1,
                overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            TextButton({ save.launch(title) }, enabled = api != null && !actionBusy,
                contentPadding = PaddingValues(horizontal = 8.dp)) { Text("下载") }
            TextButton(::openOriginal, enabled = api != null && !actionBusy,
                contentPadding = PaddingValues(horizontal = 8.dp)) { Text("用系统应用打开") }
        }
        if (loading || actionBusy) LinearProgressIndicator(Modifier.fillMaxWidth()) else HorizontalDivider()
        if (actionError.isNotBlank()) Text(actionError, Modifier.padding(12.dp), color = MaterialTheme.colorScheme.error)
        if (spreadsheet) {
            if (api == null) Text("请重新登录", Modifier.padding(12.dp), color = MaterialTheme.colorScheme.error)
            else key(file) { NativeSpreadsheetPreview(file, api, Modifier.weight(1f)) }
            return@NativeSubpage
        }
        if (error.isNotBlank()) {
            Text(error, Modifier.padding(12.dp), color = MaterialTheme.colorScheme.error)
            TextButton({ retry++ }) { Text("重试预览") }
        }
        when (val loaded = content) {
            is NativePreviewContent.Photo -> PreviewPhoto(loaded.bitmap, file.name)
            is NativePreviewContent.Pdf -> key(loaded.file) {
                LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(loaded.pages) { index -> PreviewPdfPage(loaded.file, index) }
                }
            }
            is NativePreviewContent.Markdown -> {
                if (loaded.truncated) Text("仅展示部分内容，可下载完整文件", Modifier.padding(horizontal = 14.dp, vertical = 8.dp),
                    style = MaterialTheme.typography.labelMedium)
                NativeMarkdownDocument(loaded.html, Modifier.weight(1f).fillMaxWidth())
            }
            is NativePreviewContent.Plain -> Column(Modifier.verticalScroll(rememberScrollState()).padding(14.dp)) {
                if (loaded.truncated) Text("仅展示部分内容，可下载完整文件", style = MaterialTheme.typography.labelMedium)
                SelectionContainer { Text(loaded.text.ifBlank { "文件没有可显示的文字" }) }
            }
            null -> Unit
        }
    }
}

/** Allow pinch and pan while keeping the photo clipped to the reading area. */
@Composable
private fun PreviewPhoto(bitmap: Bitmap, name: String) {
    var zoom by remember(bitmap) { mutableFloatStateOf(1f) }
    var offset by remember(bitmap) { mutableStateOf(Offset.Zero) }
    BoxWithConstraints(Modifier.fillMaxSize().padding(6.dp).clipToBounds()) {
        val density = androidx.compose.ui.platform.LocalDensity.current
        val width = with(density) { maxWidth.toPx() }
        val height = with(density) { maxHeight.toPx() }
        val transform = rememberTransformableState { factor, pan, _ ->
            zoom = (zoom * factor).coerceIn(1f, 4f)
            val x = (zoom - 1f) * width / 2
            val y = (zoom - 1f) * height / 2
            offset = Offset((offset.x + pan.x).coerceIn(-x, x), (offset.y + pan.y).coerceIn(-y, y))
        }
        Image(bitmap.asImageBitmap(), name, Modifier.fillMaxSize().transformable(transform).graphicsLayer {
            scaleX = zoom
            scaleY = zoom
            translationX = offset.x
            translationY = offset.y
        }, contentScale = ContentScale.Fit)
    }
}

/** Open original media or Markdown and retain the model text view for other documents. */
private suspend fun loadNativePreview(api: NativeGateway, context: Context, file: MobileFile, mime: String,
                                      ownFile: (File) -> Unit): NativePreviewContent {
    val suffix = file.name.substringAfterLast('.', "").lowercase()
    if (isNativeImage(file.name, mime)) {
        val temporary = withContext(Dispatchers.IO) { File.createTempFile("raven-photo-", ".bin", context.cacheDir) }
        try {
            api.download(file.original, limit = PREVIEW_BYTES) { temporary.outputStream() }
            return withContext(Dispatchers.IO) {
                val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeFile(temporary.path, size)
                var sample = 1
                while (maxOf(size.outWidth, size.outHeight) / sample > 2048) sample *= 2
                val bitmap = BitmapFactory.decodeFile(temporary.path, BitmapFactory.Options().apply { inSampleSize = sample })
                    ?: throw IOException("无法读取图片")
                NativePreviewContent.Photo(bitmap)
            }
        } finally { temporary.delete() }
    }
    if (suffix == "pdf" || mime == "application/pdf") {
        val temporary = withContext(Dispatchers.IO) { File.createTempFile("raven-layout-", ".bin", context.cacheDir) }
        var keep = false
        try {
            api.download(file.original, limit = PREVIEW_BYTES) { temporary.outputStream() }
            val count = withContext(Dispatchers.IO) { openPdf(temporary).use { it.pageCount } }
            if (count == 0) throw IOException("PDF 没有页面")
            ownFile(temporary)
            keep = true
            return NativePreviewContent.Pdf(temporary, count)
        } finally { if (!keep) temporary.delete() }
    }
    val text = api.fileText(file)
    if (text.optString("kind") !in setOf("text", "markdown")) throw IOException("此格式可下载后用系统应用打开")
    if (suffix == "md" || suffix == "markdown") {
        val html = withContext(Dispatchers.Default) { renderNativeMarkdown(text.optString("text")) }
        return NativePreviewContent.Markdown(html, text.optBoolean("truncated"))
    }
    return NativePreviewContent.Plain(text.optString("model_text", text.optString("text")),
        text.optBoolean("model_truncated", text.optBoolean("truncated")))
}

/** Render only visible pages, limiting image dimensions for large PDF documents. */
@Composable
private fun PreviewPdfPage(file: File, index: Int) {
    var failed by remember(file, index) { mutableStateOf(false) }
    val bitmap by produceState<Bitmap?>(null, file, index) {
        try {
            value = withContext(Dispatchers.IO) {
                openPdf(file).use { renderer ->
                    renderer.openPage(index).use { page ->
                        val factor = minOf(1.5f, 1600f / maxOf(page.width, page.height))
                        Bitmap.createBitmap((page.width * factor).toInt().coerceAtLeast(1),
                            (page.height * factor).toInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888).apply {
                            eraseColor(android.graphics.Color.WHITE)
                            page.render(this, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                        }
                    }
                }
            }
        } catch (failure: Exception) {
            if (failure is CancellationException) throw failure
            failed = true
        }
    }
    val image = bitmap
    if (image != null) Image(image.asImageBitmap(), "第 ${index + 1} 页",
        Modifier.fillMaxWidth().aspectRatio(image.width.toFloat() / image.height), contentScale = ContentScale.Fit)
    else Box(Modifier.fillMaxWidth().height(180.dp), contentAlignment = Alignment.Center) {
        if (failed) Text("无法显示第 ${index + 1} 页") else CircularProgressIndicator()
    }
}

/** PdfRenderer owns the descriptor only after its constructor succeeds. */
private fun openPdf(file: File): PdfRenderer {
    val descriptor = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
    try { return PdfRenderer(descriptor) }
    catch (failure: Exception) { descriptor.close(); throw failure }
}

/** Prevent an artifact's display name from escaping its private directory. */
private fun safeFileName(name: String): String = name.substringAfterLast('/').substringAfterLast('\\')
    .filter { it >= ' ' && it !in ":*?\"<>|" }.take(180)
    .takeUnless { it.isBlank() || it in setOf(".", "..") } ?: "渡鸦文件"

