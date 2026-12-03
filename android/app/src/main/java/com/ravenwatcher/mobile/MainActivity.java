package com.ravenwatcher.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.SslErrorHandler;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Switch;
import android.widget.ScrollView;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

/** Minimal Android host for the existing mobile webpage; all business data stays on the selected server. */
public final class MainActivity extends Activity {
    private static final int PICK_FILE = 41;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private SharedPreferences preferences;
    private String service = "";
    private String browserAgent = "";
    private boolean useSse;
    private boolean settingsOnly;
    private LinearLayout root;
    private FrameLayout content;
    private LinearLayout failure;
    private TextView failureText;
    private ProgressBar progress;
    private WebView web;
    private DownloadController downloads;
    private ValueCallback<Uri[]> fileCallback;
    private boolean pageFailed;
    private boolean clearHistory;
    private boolean keyboardVisible;
    private boolean backPending;
    private final Runnable timeout = () -> {
        if (web != null) { web.stopLoading(); showFailure("连接超时，请检查电脑端服务和内网穿透是否正在运行。"); }
    };

    /** Restore the saved address and private WebView session without embedding passwords in the APK. */
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        settingsOnly = getIntent().getBooleanExtra("settings_only", false);
        preferences = getSharedPreferences("raven_connection", MODE_PRIVATE);
        useSse = preferences.getBoolean("use_sse", false);
        try { service = ServerAddress.normalize(preferences.getString("service", "")); }
        catch (IllegalArgumentException ignored) { service = ""; }
        createLayout();
        createWebView();
        if (Build.VERSION.SDK_INT >= 33)
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::navigateBack);
        if (service.isEmpty()) { showFailure("填写服务地址后，连接你的渡鸦。"); editAddress(); }
        else {
            boolean restored = state != null && web.restoreState(state) != null && ServerAddress.sameOrigin(service, web.getUrl());
            if (!restored) loadService();
        }
    }

    /** Keep native controls above the webpage and use system insets for keyboard and gesture navigation. */
    private void createLayout() {
        root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL); root.setBackgroundColor(Color.rgb(32, 33, 36));
        setContentView(root);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                android.graphics.Insets keyboard = insets.getInsets(WindowInsets.Type.ime());
                keyboardVisible = insets.isVisible(WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, Math.max(bars.bottom, keyboard.bottom));
                return WindowInsets.CONSUMED;
            });
        } else root.setFitsSystemWindows(true);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal); progress.setMax(100);
        root.addView(progress, new LinearLayout.LayoutParams(-1, dp(2)));
        content = new FrameLayout(this); content.setBackgroundColor(Color.WHITE); root.addView(content, new LinearLayout.LayoutParams(-1, 0, 1));
        failure = new LinearLayout(this); failure.setOrientation(LinearLayout.VERTICAL); failure.setGravity(Gravity.CENTER); failure.setPadding(dp(28), dp(24), dp(28), dp(24)); failure.setBackgroundColor(Color.WHITE);
        TextView heading = new TextView(this); heading.setText("连接渡鸦"); heading.setTextColor(Color.rgb(30, 30, 30)); heading.setTextSize(22); failure.addView(heading);
        failureText = new TextView(this); failureText.setTextSize(15); failureText.setTextColor(Color.DKGRAY); failureText.setGravity(Gravity.CENTER); failureText.setPadding(0, dp(18), 0, dp(20)); failure.addView(failureText);
        Button retry = new Button(this); retry.setText("重试连接"); retry.setOnClickListener(v -> { if (service.isEmpty()) editAddress(); else loadService(); }); failure.addView(retry);
        Button address = new Button(this); address.setText("修改服务地址"); address.setOnClickListener(v -> editAddress()); failure.addView(address);
        content.addView(failure, new FrameLayout.LayoutParams(-1, -1)); failure.setVisibility(View.GONE);
    }

    /** Recreate a crashed renderer without restarting or cancelling the server-side chat task. */
    private void createWebView() {
        web = new WebView(this); content.addView(web, 0, new FrameLayout.LayoutParams(-1, -1));
        WebSettings settings = web.getSettings(); settings.setJavaScriptEnabled(true); settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false); settings.setAllowContentAccess(true); settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setJavaScriptCanOpenWindowsAutomatically(false); settings.setSupportMultipleWindows(false);
        settings.setMediaPlaybackRequiresUserGesture(true); settings.setGeolocationEnabled(false);
        browserAgent = settings.getUserAgentString(); applyStreamMode();
        CookieManager.getInstance().setAcceptCookie(true); CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        WebView.setWebContentsDebuggingEnabled(com.ravenwatcher.mobile.BuildConfig.DEBUG);
        downloads = new DownloadController(this, web, () -> service);
        web.setDownloadListener(downloads::start);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                if (request.isForMainFrame() && request.hasGesture() && ServerAddress.sameOrigin(service, view.getUrl()) && ServerAddress.sameOrigin(service, url)) {
                    String command = Uri.parse(url).getPath();
                    if ("/__raven_shell__/address".equals(command)) { editAddress(); return true; }
                    if ("/__raven_shell__/reload".equals(command)) { confirmReload(); return true; }
                    if ("/__raven_shell__/about".equals(command)) { showAbout(); return true; }
                    if ("/__raven_shell__/open-file".equals(command)) {
                        downloads.openDocument(request.getUrl(), view.getSettings().getUserAgentString());
                        return true;
                    }
                }
                if (ServerAddress.sameOrigin(service, url)) return false;
                if (request.isForMainFrame() && request.hasGesture()) openExternal(request.getUrl());
                return true;
            }
            @Override public void onPageStarted(WebView view, String url, Bitmap favicon) {
                pageFailed = false; failure.setVisibility(View.GONE); progress.setVisibility(View.VISIBLE);
                handler.removeCallbacks(timeout); handler.postDelayed(timeout, 30000);
            }
            @Override public void onPageFinished(WebView view, String url) {
                handler.removeCallbacks(timeout); progress.setVisibility(View.INVISIBLE); CookieManager.getInstance().flush();
                if (clearHistory && !pageFailed) { view.clearHistory(); clearHistory = false; }
            }
            @Override public void doUpdateVisitedHistory(WebView view, String url, boolean isReload) {
                if (settingsOnly && ServerAddress.sameOrigin(service, url)) {
                    String fragment = Uri.parse(url).getFragment();
                    if ("/".equals(fragment) || fragment == null) finish();
                }
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) showFailure("暂时无法连接服务，请检查网络、服务地址及内网穿透。\n" + error.getDescription());
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (request.isForMainFrame()) showFailure("服务返回 HTTP " + response.getStatusCode() + "，请检查服务是否正常运行。");
            }
            @Override public void onReceivedSslError(WebView view, SslErrorHandler ssl, SslError error) {
                ssl.cancel(); showFailure("HTTPS 证书校验失败，请检查服务地址和证书。");
            }
            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                handler.removeCallbacks(timeout); downloads.close(); content.removeView(view); view.destroy(); createWebView();
                showFailure("页面进程已退出，点击重试恢复。电脑端任务会继续运行。"); return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onProgressChanged(WebView view, int value) { progress.setProgress(value); }
            @Override public void onPermissionRequest(PermissionRequest request) { request.deny(); }
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (!ServerAddress.sameOrigin(service, view.getUrl())) return false;
                finishFile(null); fileCallback = callback;
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
                String[] accepted = params.getAcceptTypes();
                // Extension-only HTML accept values are not MIME types; keep the picker unrestricted in that case.
                if (accepted.length > 0 && java.util.Arrays.stream(accepted).allMatch(type -> type.contains("/")))
                    intent.putExtra(Intent.EXTRA_MIME_TYPES, accepted);
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                try { startActivityForResult(intent, PICK_FILE); }
                catch (ActivityNotFoundException error) { finishFile(null); toast("系统没有可用的文件选择器"); }
                return true;
            }
        });
    }

    /** Show native build and service information from the drawer's more menu. */
    private void showAbout() {
        new AlertDialog.Builder(this).setTitle("渡鸦 Raven-Watcher").setMessage("版本 " + BuildConfig.VERSION_NAME + "\n\n巡阅万千世界，维系诸界秩序。\n\n" + service).setPositiveButton("确定", null).show();
    }

    /** Ask the trusted webpage to revoke its server session; older or unavailable pages fall back to local cookie clearing. */
    private void logout() {
        if (!ServerAddress.sameOrigin(service, web.getUrl()) || pageFailed) { clearSession(this::loadService); return; }
        web.evaluateJavascript("!window.dispatchEvent(new Event('raven:logout',{cancelable:true}))", handled -> {
            if (!"true".equals(handled)) clearSession(this::loadService);
        });
    }

    /** Echo the current address and save only validated input; switching origins clears the old web session. */
    private void editAddress() {
        EditText input = new EditText(this); input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI); input.setSingleLine(true);
        input.setText(service); input.setSelectAllOnFocus(true); input.setHint("https://xxxx.trycloudflare.com");
        LinearLayout box = new LinearLayout(this); box.setOrientation(LinearLayout.VERTICAL); box.setPadding(dp(24), dp(6), dp(24), 0); box.addView(input);
        Switch sse = new Switch(this); sse.setText("使用 SSE"); sse.setChecked(useSse); sse.setPadding(0, dp(14), 0, 0); box.addView(sse);
        Switch nativeMode = new Switch(this); nativeMode.setText("使用原生界面");
        nativeMode.setChecked(settingsOnly); nativeMode.setPadding(0, dp(14), 0, 0); box.addView(nativeMode);
        TextView modeHint = new TextView(this); modeHint.setText("开启：SSE流式接收，适合固定域名。关闭：长轮询，兼容Quick Tunnel。仅影响当前手机，保存后重新连接。"); modeHint.setTextSize(12); modeHint.setTextColor(Color.DKGRAY); modeHint.setPadding(0, dp(8), 0, 0); box.addView(modeHint);
        TextView hint = new TextView(this); hint.setText("输入电脑端的浏览器访问地址。异网使用 HTTPS 内网穿透地址；局域网可使用 http://电脑IP:端口。Quick Tunnel 重启后可能需要更新地址。"); hint.setTextSize(13); hint.setPadding(0, dp(12), 0, 0); box.addView(hint);
        ScrollView form = new ScrollView(this); form.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("连接你的渡鸦").setView(form).setNegativeButton("取消", null).setPositiveButton("保存并连接", null).create();
        dialog.setOnShowListener(d -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            try {
                String next = ServerAddress.normalize(input.getText().toString());
                boolean changed = !ServerAddress.sameOrigin(service, next);
                service = next; useSse = sse.isChecked(); preferences.edit().putString("service", service)
                        .putBoolean("use_sse", useSse).putString("interface_mode", nativeMode.isChecked() ? "native" : "web").apply();
                web.stopLoading(); applyStreamMode();
                ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(input.getWindowToken(), 0);
                dialog.dismiss(); clearHistory = true;
                Runnable openMode = () -> {
                    if (nativeMode.isChecked()) {
                        startActivity(new Intent(this, NativeActivity.class).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP));
                        finish();
                    } else {
                        settingsOnly = false;
                        loadService();
                    }
                };
                if (changed) clearSession(openMode); else openMode.run();
            } catch (IllegalArgumentException error) { input.setError(error.getMessage()); }
        })); dialog.show();
    }

    /** Supply the saved per-device transport choice before the webpage starts; it grants no native or server permissions. */
    private void applyStreamMode() {
        web.getSettings().setUserAgentString(browserAgent + " RavenWatcherAndroid/" + com.ravenwatcher.mobile.BuildConfig.VERSION_NAME
                + " RavenShell/1 RavenOpenFile/1 RavenTransport/" + (useSse ? "sse" : "poll"));
    }

    /** Return to the service entry after explicit reconnect; SPA refresh retains its current route. */
    private void loadService() {
        if (service.isEmpty()) { editAddress(); return; }
        pageFailed = false; failure.setVisibility(View.GONE); web.loadUrl(service + (settingsOnly ? "#/settings" : ""));
    }

    /** Avoid silently discarding a webpage's unsent draft on native reload. */
    private void confirmReload() {
        new AlertDialog.Builder(this).setTitle("重新加载页面？").setMessage("正在运行的服务端任务不会取消，尚未保存的页面内容可能丢失。").setNegativeButton("取消", null)
                .setPositiveButton("重新加载", (d, w) -> { if (pageFailed || !ServerAddress.sameOrigin(service, web.getUrl())) loadService(); else web.reload(); }).show();
    }

    /** Remove only this APK's browser credentials, never server-side chat or configuration. */
    private void clearSession(Runnable done) {
        web.stopLoading(); web.clearCache(true); WebStorage.getInstance().deleteAllData();
        CookieManager.getInstance().removeAllCookies(removed -> { CookieManager.getInstance().flush(); done.run(); });
    }

    /** Surface main-frame failures in native UI while retaining a way to fix the saved address. */
    private void showFailure(String message) {
        pageFailed = true; handler.removeCallbacks(timeout); progress.setVisibility(View.INVISIBLE);
        failureText.setText(message); failure.setVisibility(View.VISIBLE); failure.bringToFront();
    }

    /** Keep external source links outside the authenticated service WebView. */
    private void openExternal(Uri uri) {
        if (!"https".equalsIgnoreCase(uri.getScheme()) && !"http".equalsIgnoreCase(uri.getScheme()) && !"mailto".equalsIgnoreCase(uri.getScheme())) return;
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); } catch (ActivityNotFoundException error) { toast("没有可用的应用打开链接"); }
    }

    /** Complete or cancel one pending HTML input without leaking stale activity callbacks. */
    private void finishFile(Uri[] files) {
        if (files != null && java.util.Arrays.stream(files).anyMatch(uri -> uri == null || !"content".equals(uri.getScheme()))) {
            files = null; toast("请选择系统文件管理器提供的附件");
        }
        if (fileCallback != null) { fileCallback.onReceiveValue(files); fileCallback = null; }
    }

    /** Pass document-provider URIs to the HTML input and downloads to the user's chosen destination. */
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (downloads.onResult(request, result, data)) return;
        if (request != PICK_FILE) return;
        if (result != RESULT_OK || data == null) { finishFile(null); return; }
        if (data.getClipData() != null) {
            Uri[] files = new Uri[data.getClipData().getItemCount()];
            for (int i = 0; i < files.length; i++) files[i] = data.getClipData().getItemAt(i).getUri();
            finishFile(files);
        } else finishFile(data.getData() == null ? null : new Uri[]{data.getData()});
    }

    /** Dismiss the keyboard and one web UI layer before backgrounding the chat root. */
    private void navigateBack() {
        if (backPending) return;
        boolean ime = keyboardVisible;
        if (Build.VERSION.SDK_INT < 30) {
            android.graphics.Rect visible = new android.graphics.Rect();
            root.getWindowVisibleDisplayFrame(visible);
            ime = root.getRootView().getHeight() - visible.bottom > dp(160);
        }
        if (ime) {
            ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(web.getWindowToken(), 0);
            web.evaluateJavascript("if(document.activeElement instanceof HTMLElement)document.activeElement.blur()", null);
            return;
        }
        if (pageFailed || !ServerAddress.sameOrigin(service, web.getUrl())) {
            if (settingsOnly) finish(); else moveTaskToBack(true);
            return;
        }
        backPending = true;
        WebView current = web;
        current.evaluateJavascript("(()=>{if(!window.dispatchEvent(new Event('raven:back',{cancelable:true})))return true;"
                + "if(location.hash.startsWith('#/settings')){location.replace(location.pathname+location.search+'#/');return true;}return false;})()", result -> {
            backPending = false;
            if (web == current && !isFinishing() && !isDestroyed() && !"true".equals(result)) {
                if (settingsOnly) finish(); else moveTaskToBack(true);
            }
        });
    }
    @Override public void onBackPressed() { navigateBack(); }
    @Override protected void onSaveInstanceState(Bundle state) { web.saveState(state); super.onSaveInstanceState(state); }
    @Override protected void onPause() { web.onPause(); CookieManager.getInstance().flush(); super.onPause(); }
    @Override protected void onResume() { super.onResume(); if (web != null) web.onResume(); }
    @Override protected void onDestroy() {
        handler.removeCallbacksAndMessages(null); finishFile(null); downloads.close(); content.removeView(web); web.stopLoading(); web.destroy(); super.onDestroy();
    }


    /** Convert layout density once per native dimension. */
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    /** Display an actionable shell-level result without modifying chat messages. */
    void toast(String text) { Toast.makeText(this, text, Toast.LENGTH_LONG).show(); }
}
