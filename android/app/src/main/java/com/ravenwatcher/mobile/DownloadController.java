package com.ravenwatcher.mobile;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.webkit.CookieManager;
import android.webkit.MimeTypeMap;
import android.webkit.URLUtil;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import androidx.core.content.FileProvider;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Supplier;
import org.json.JSONObject;

/** Save authenticated HTTP attachments and the existing frontend's blob downloads through Android's document picker. */
final class DownloadController implements AutoCloseable {
    private static final int SAVE_FILE = 42;
    private static final int LIMIT = 32 * 1024 * 1024;
    private static final int OPEN_LIMIT = 100 * 1024 * 1024;
    private final MainActivity activity;
    private final WebView web;
    private final Supplier<String> service;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final String bridge;
    private WebMessagePort[] ports;
    private byte[] bytes;
    private String source = "", cookie = "", agent = "", origin = "";
    private boolean busy;
    private volatile boolean closed;
    private final Runnable timeout = () -> fail("读取附件超时，请重新下载");

    /** Bind one renderer and load the private, independently testable Blob-transfer script. */
    DownloadController(MainActivity activity, WebView web, Supplier<String> service) {
        this.activity = activity; this.web = web; this.service = service;
        try (InputStream input = activity.getAssets().open("download-bridge.js")) {
            java.io.ByteArrayOutputStream output = new java.io.ByteArrayOutputStream();
            byte[] buffer = new byte[4096]; int read;
            while ((read = input.read(buffer)) != -1) output.write(buffer, 0, read);
            bridge = output.toString(StandardCharsets.UTF_8.name());
        } catch (Exception error) { throw new IllegalStateException("附件保存组件加载失败", error); }
    }

    /** Accept downloads only from the configured service, with no JavaScript-to-native interface exposed to pages. */
    void start(String url, String userAgent, String disposition, String mime, long length) {
        if (closed || busy) { activity.toast("请先完成当前附件保存"); return; }
        origin = service.get();
        boolean blob = url.startsWith("blob:");
        if (!ServerAddress.sameOrigin(origin, web.getUrl()) || !ServerAddress.sameOrigin(origin, blob ? url.substring(5) : url)) {
            activity.toast("请在来源网站中下载外部文件"); return;
        }
        if (length > LIMIT) { activity.toast("首版支持保存不超过32MB的附件"); return; }
        busy = true; source = url; agent = userAgent; cookie = CookieManager.getInstance().getCookie(url);
        String name = URLUtil.guessFileName(url, disposition, mime).replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_");
        if (name.length() > 160) name = name.substring(name.length() - 160);
        final String filename = name;
        if (!blob) { selectDestination(filename, mime); return; }
        // Transfer a private port only to the configured top-level origin, not to subframes or external sites.
        ports = web.createWebMessageChannel();
        ports[0].setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort port, WebMessage message) {
                handler.removeCallbacks(timeout);
                try {
                    String raw = message.getData();
                    if (closed || !ServerAddress.sameOrigin(origin, web.getUrl()) || raw == null || raw.length() > LIMIT * 4L / 3 + 4096)
                        throw new IllegalArgumentException();
                    JSONObject data = new JSONObject(raw);
                    if (data.has("error")) throw new IllegalArgumentException();
                    String encoded = data.getString("data");
                    int comma = encoded.indexOf(',');
                    if (comma < 0 || !encoded.substring(0, comma).endsWith(";base64")) throw new IllegalArgumentException();
                    bytes = Base64.decode(encoded.substring(comma + 1), Base64.DEFAULT);
                    if (bytes.length > LIMIT) throw new IllegalArgumentException();
                    closePorts(); selectDestination(filename, mime);
                } catch (Exception error) { fail("附件读取失败或超过32MB，请重试"); }
            }
        });
        String token = "raven-download-" + UUID.randomUUID();
        String script = bridge + "(" + JSONObject.quote(token) + "," + JSONObject.quote(url) + "," + LIMIT + ")";
        handler.postDelayed(timeout, 45000);
        web.evaluateJavascript(script, ignored -> {
            if (!closed && ports != null && ServerAddress.sameOrigin(origin, web.getUrl())) {
                URI uri = URI.create(origin);
                Uri target = Uri.parse(uri.getScheme() + "://" + uri.getRawAuthority());
                web.postWebMessage(new WebMessage(token, new WebMessagePort[]{ports[1]}), target);
            }
        });
    }

    /** Read one identified host attachment and open its private copy after a user gesture. */
    void openDocument(Uri command, String userAgent) {
        if (closed || busy) { activity.toast("请先完成当前文件操作"); return; }
        String base = service.get();
        if (!ServerAddress.sameOrigin(base, web.getUrl()) || !ServerAddress.sameOrigin(base, command.toString())) return;
        String id = command.getQueryParameter("id"), kind = command.getQueryParameter("source");
        if (id == null || !id.matches("[A-Za-z0-9_-]{1,128}")) return;
        String path;
        if ("attachment".equals(kind)) path = "/api/chat-attachments/" + id + "/content";
        else if ("artifact".equals(kind)) path = "/api/tool-artifacts/" + id;
        else return;
        String url = URI.create(base).resolve(path).toString();
        String name = documentName(command.getQueryParameter("name"));
        String format = MimeTypeMap.getFileExtensionFromUrl(Uri.encode(name));
        String mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(format.toLowerCase(Locale.ROOT));
        String accountCookie = CookieManager.getInstance().getCookie(url);
        busy = true;
        worker.execute(() -> {
            File root = new File(activity.getCacheDir(), "raven-open");
            clearOldCopies(root);
            File directory = new File(root, UUID.randomUUID().toString());
            File file = new File(directory, name);
            try {
                if (!directory.mkdirs()) throw new IOException();
                try (OutputStream output = new FileOutputStream(file)) {
                    copyHttp(url, base, accountCookie, userAgent, output, OPEN_LIMIT);
                }
                handler.post(() -> {
                    try {
                        if (closed || !ServerAddress.sameOrigin(base, web.getUrl())
                                || !Objects.equals(accountCookie, CookieManager.getInstance().getCookie(url))) {
                            file.delete(); directory.delete(); return;
                        }
                        Uri uri = FileProvider.getUriForFile(activity, activity.getPackageName() + ".files", file);
                        Intent intent = new Intent(Intent.ACTION_VIEW)
                                .setDataAndType(uri, mime == null ? "application/octet-stream" : mime)
                                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                        activity.startActivity(Intent.createChooser(intent, "打开文件"));
                    } catch (RuntimeException error) {
                        file.delete(); directory.delete();
                        activity.toast("无法用系统应用打开文件");
                    } finally { reset(); }
                });
            } catch (Exception error) {
                file.delete(); directory.delete();
                handler.post(() -> fail("打开文件失败，请重试或下载原文件"));
            }
        });
    }

    /** Convert a display name into one bounded, non-traversable cache filename. */
    private static String documentName(String value) {
        String name = value == null ? "" : value.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_").trim();
        if (name.length() > 160) name = name.substring(name.length() - 160);
        return name.isEmpty() || ".".equals(name) || "..".equals(name) ? "渡鸦文件" : name;
    }

    /** Remove expired app-owned copies while leaving recently opened ones available. */
    private static void clearOldCopies(File root) {
        long cutoff = System.currentTimeMillis() - 24L * 60 * 60 * 1000;
        File[] directories = root.listFiles(file -> file.isDirectory() && file.lastModified() < cutoff);
        if (directories == null) return;
        for (File directory : directories) {
            File[] files = directory.listFiles(File::isFile);
            if (files != null) for (File file : files) file.delete();
            directory.delete();
        }
    }

    /** Let the user choose a scoped destination without requesting broad storage permission. */
    private void selectDestination(String filename, String mime) {
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(mime == null || mime.isEmpty() ? "application/octet-stream" : mime).putExtra(Intent.EXTRA_TITLE, filename);
        try { activity.startActivityForResult(intent, SAVE_FILE); }
        catch (ActivityNotFoundException error) { fail("系统没有可用的文件保存器"); }
    }

    /** Stream approved downloads off the UI thread and release pending data on cancellation. */
    boolean onResult(int request, int result, Intent data) {
        if (request != SAVE_FILE) return false;
        if (closed || !busy) return true;
        if (result != Activity.RESULT_OK || data == null || data.getData() == null) { reset(); return true; }
        Uri destination = data.getData();
        byte[] content = bytes;
        String url = source, savedCookie = cookie, userAgent = agent, savedOrigin = origin;
        worker.execute(() -> {
            try (OutputStream output = activity.getContentResolver().openOutputStream(destination, "w")) {
                if (output == null) throw new IllegalArgumentException();
                if (content != null) output.write(content);
                else copyHttp(url, savedOrigin, savedCookie, userAgent, output, LIMIT);
            } catch (Exception error) { handler.post(() -> fail("文件保存失败，请重新下载")); return; }
            handler.post(() -> { if (!closed) { activity.toast("文件已保存"); reset(); } });
        });
        return true;
    }

    /** Preserve first-party cookies on same-origin redirects, with time and size limits on each transfer. */
    private void copyHttp(String url, String base, String savedCookie, String userAgent, OutputStream output, int limit) throws Exception {
        for (int redirect = 0; redirect < 5; redirect++) {
            if (!ServerAddress.sameOrigin(base, url) || closed) throw new IllegalArgumentException();
            HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
            connection.setInstanceFollowRedirects(false); connection.setConnectTimeout(15000); connection.setReadTimeout(30000);
            if (savedCookie != null) connection.setRequestProperty("Cookie", savedCookie);
            if (userAgent != null) connection.setRequestProperty("User-Agent", userAgent);
            try {
                int status = connection.getResponseCode();
                if (status >= 300 && status < 400) {
                    String location = connection.getHeaderField("Location");
                    if (location == null) throw new IllegalArgumentException();
                    url = URI.create(url).resolve(location).toString(); continue;
                }
                if (status < 200 || status >= 300 || connection.getContentLengthLong() > limit) throw new IllegalArgumentException();
                try (InputStream input = connection.getInputStream()) {
                    byte[] buffer = new byte[8192]; int read, total = 0;
                    while ((read = input.read(buffer)) != -1) {
                        total += read;
                        if (closed || total > limit || Thread.currentThread().isInterrupted()) throw new IllegalArgumentException();
                        output.write(buffer, 0, read);
                    }
                }
                return;
            } finally { connection.disconnect(); }
        }
        throw new IllegalArgumentException();
    }

    /** Close the one-use message channel after its transfer or error. */
    private void closePorts() { if (ports != null) { for (WebMessagePort port : ports) try { port.close(); } catch (IllegalStateException ignored) {} ports = null; } }
    /** Clear in-memory attachment data immediately after completion or cancellation. */
    private void reset() { handler.removeCallbacks(timeout); closePorts(); bytes = null; source = ""; cookie = ""; busy = false; }
    /** Report failures without retaining downloaded content or credentials in logs. */
    private void fail(String message) { if (!closed) { activity.toast(message); reset(); } }
    /** Stop owned work when the activity or renderer is destroyed. */
    @Override public void close() { closed = true; handler.removeCallbacksAndMessages(null); reset(); worker.shutdownNow(); }
}
