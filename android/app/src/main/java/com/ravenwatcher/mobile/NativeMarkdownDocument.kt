package com.ravenwatcher.mobile

import android.content.ActivityNotFoundException
import android.content.Intent
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.viewinterop.AndroidView
import kotlin.math.roundToInt
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.parser.Parser
import org.commonmark.renderer.html.HtmlRenderer

private val markdownExtensions = listOf(TablesExtension.create())
private val markdownParser = Parser.builder().extensions(markdownExtensions).build()
private val markdownRenderer = HtmlRenderer.builder().extensions(markdownExtensions)
    .escapeHtml(true).sanitizeUrls(true).build()

/** Render Markdown blocks and tables from the bounded original text. */
internal fun renderNativeMarkdown(source: String): String =
    markdownRenderer.render(markdownParser.parse(source))

/** Present locally rendered Markdown with text selection and scrolling inside wide blocks. */
@Composable
internal fun NativeMarkdownDocument(html: String, modifier: Modifier = Modifier) {
    val surface = MaterialTheme.colorScheme.surface
    val dark = surface.luminance() < .45f
    val textZoom = (LocalDensity.current.fontScale * 100).roundToInt()
    val document = remember(html, dark) { markdownDocument(html, dark) }
    AndroidView(
        factory = { context ->
            WebView(context).apply {
                settings.allowFileAccess = false
                settings.allowContentAccess = false
                settings.blockNetworkLoads = true
                webViewClient = MarkdownLinkClient()
            }
        },
        modifier = modifier,
        onRelease = { it.destroy() },
        update = { view ->
            view.setBackgroundColor(surface.toArgb())
            view.settings.textZoom = textZoom
            if (view.tag != document) {
                view.tag = document
                view.loadDataWithBaseURL(null, document, "text/html", "UTF-8", null)
            }
        },
    )
}

/** Hand web links to the system only when the reader taps them. */
private class MarkdownLinkClient : WebViewClient() {
    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
        val url = request.url
        if (request.isForMainFrame && request.hasGesture() &&
            (url.scheme == "https" || url.scheme == "http") && !url.host.isNullOrBlank() && url.userInfo == null) {
            try {
                view.context.startActivity(Intent(Intent.ACTION_VIEW, url).addCategory(Intent.CATEGORY_BROWSABLE))
            } catch (_: ActivityNotFoundException) {
                Toast.makeText(view.context, "没有可打开此链接的应用", Toast.LENGTH_SHORT).show()
            }
        }
        return true
    }
}

/** Apply the mobile palette and keep document-wide scrolling vertical. */
private fun markdownDocument(html: String, dark: Boolean): String {
    val colors = if (dark) "#171e26;--ink:#e7edf5;--muted:#b4c0ce;--edge:#394857;--soft:#222c36;--link:#a8caee"
        else "#fcfdff;--ink:#202a35;--muted:#546171;--edge:#d2dbe5;--soft:#eef3f8;--link:#315d89"
    val body = html.ifBlank { "<p>文件没有可显示的内容</p>" }
    return """
        <!doctype html>
        <html lang="zh-CN">
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
        <style>
          :root { --surface:$colors; color-scheme:${if (dark) "dark" else "light"}; }
          body { margin:0; background:var(--surface); color:var(--ink); font:15px/1.7 system-ui,sans-serif; }
          main { box-sizing:border-box; margin:auto; max-width:760px; padding:16px 16px 28px; overflow-wrap:anywhere; }
          main > :first-child { margin-top:0; }
          h1,h2,h3,h4,h5,h6 { margin:1.25em 0 .55em; line-height:1.35; }
          h1 { font-size:1.65em; } h2 { font-size:1.4em; } h3 { font-size:1.22em; }
          p,ul,ol,dl,blockquote,pre,table { margin:.75em 0; }
          ul,ol { padding-inline-start:1.5em; } li + li { margin-top:.18em; }
          li > ul,li > ol { margin:.2em 0; }
          blockquote { border-inline-start:3px solid var(--edge); color:var(--muted); padding:1px .85em; }
          a { color:var(--link); text-underline-offset:.16em; }
          hr { border:0; border-top:1px solid var(--edge); margin:1.25em 0; }
          pre,code { font-family:ui-monospace,monospace; background:var(--soft); border-radius:5px; }
          code { font-size:.9em; padding:.1em .25em; }
          pre { padding:.75em .9em; border:1px solid var(--edge); overflow-x:auto; }
          pre code { padding:0; white-space:pre; overflow-wrap:normal; }
          table { display:block; width:max-content; max-width:100%; overflow-x:auto; border-collapse:collapse; }
          th,td { min-width:5em; max-width:19em; padding:.45em .65em; border:1px solid var(--edge); }
          th { background:var(--soft); }
        </style>
        <main>$body</main>
        </html>
    """.trimIndent()
}
