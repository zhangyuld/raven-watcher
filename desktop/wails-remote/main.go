package main

import (
	"bytes"
	"context"
	"embed"
	"encoding/json"
	"errors"
	"io/fs"
	"log"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	goruntime "runtime"
	"sync"
	"sync/atomic"

	"github.com/energye/systray"
	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/windows"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

const appTitle = "渡鸦远程桌面"

//go:embed all:dist shell/* build/windows/icon.ico build/appicon.png
var bundled embed.FS

type App struct {
	ctx              context.Context
	configFile       string
	assets           fs.FS
	origin           atomic.Pointer[url.URL]
	validated        atomic.Pointer[url.URL]
	quitting         atomic.Bool
	configMu         sync.Mutex
	probeMu          sync.Mutex
	notificationInit sync.Once
	noticeMu         sync.Mutex
	seenNotices      map[string]struct{}
	noticeOrder      []string
}

type ConnectionInfo struct {
	Origin string `json:"origin"`
}

// connection loads the last HTTPS address using the existing remote desktop settings format.
func (app *App) connection() {
	var saved ConnectionInfo
	raw, err := os.ReadFile(app.configFile)
	if err == nil && json.Unmarshal(raw, &saved) == nil {
		if origin, err := parseOrigin(saved.Origin); err == nil {
			app.origin.Store(origin)
		}
	}
}

// GetConnection returns the current HTTPS address for the connection form.
func (app *App) GetConnection() ConnectionInfo {
	if origin := app.origin.Load(); origin != nil {
		return ConnectionInfo{Origin: origin.String()}
	}
	return ConnectionInfo{}
}

// Connect checks compatibility and saves the address before switching the active gateway.
func (app *App) Connect(address string) error {
	app.configMu.Lock()
	defer app.configMu.Unlock()
	origin, err := parseOrigin(address)
	if err != nil {
		return err
	}
	if err = probeGateway(app.ctx, origin); err != nil {
		return err
	}
	data, err := json.Marshal(ConnectionInfo{Origin: origin.String()})
	if err != nil {
		return err
	}
	if err = os.MkdirAll(filepath.Dir(app.configFile), 0700); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(app.configFile), "server-*.tmp")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	_, writeErr := tmp.Write(data)
	if err = errors.Join(writeErr, tmp.Close()); err != nil {
		return err
	}
	if err = os.Rename(tmp.Name(), app.configFile); err != nil {
		return err
	}
	app.origin.Store(origin)
	app.validated.Store(origin)
	return nil
}

// Reconnect rechecks the selected host without reloading the Vue workspace.
func (app *App) Reconnect() error {
	origin := app.origin.Load()
	if origin == nil {
		return errors.New("请先配置服务地址")
	}
	if err := probeGateway(app.ctx, origin); err != nil {
		return err
	}
	app.validated.Store(origin)
	return nil
}

// ensureGateway probes a saved address before restoring its session in a new process.
func (app *App) ensureGateway(ctx context.Context, origin *url.URL) error {
	if app.validated.Load() == origin {
		return nil
	}
	app.probeMu.Lock()
	defer app.probeMu.Unlock()
	if app.validated.Load() != origin {
		if err := probeGateway(ctx, origin); err != nil {
			return err
		}
		app.validated.Store(origin)
	}
	return nil
}

// OpenWeb opens a compatible HTTPS host in the system browser.
func (app *App) OpenWeb(address string) error {
	origin, err := parseOrigin(address)
	if err != nil {
		return err
	}
	runtime.BrowserOpenURL(app.ctx, origin.String())
	return nil
}

// OpenDownload opens the selected host's public download page.
func (app *App) OpenDownload() {
	if origin := app.origin.Load(); origin != nil {
		runtime.BrowserOpenURL(app.ctx, origin.String()+"/download")
	}
}

// serve resolves trusted bundled assets and sends gateway requests through the HTTPS proxy.
func (app *App) serve(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/", "/index.html", "/raven-connection.html", "/raven-bridge.js", "/raven-setup.js", "/raven-setup.css", "/raven-logo.png":
			if r.Method != http.MethodGet && r.Method != http.MethodHead {
				writeError(w, http.StatusMethodNotAllowed, "请求方法不支持")
				return
			}
		}
		switch r.URL.Path {
		case "/", "/index.html", "/raven-connection.html":
			if r.URL.Path == "/raven-connection.html" || r.URL.Query().Get("connection") == "1" || app.origin.Load() == nil {
				app.serveShell(w, r, "connection.html", "text/html; charset=utf-8")
				return
			}
			data, err := fs.ReadFile(app.assets, "index.html")
			if err != nil {
				http.Error(w, "前端资源不存在", http.StatusInternalServerError)
				return
			}
			head := `<meta name="wails-options" content="noautoinject"><script src="/wails/ipc.js"></script><script src="/wails/runtime.js"></script><script src="/raven-bridge.js"></script><title>`
			data = bytes.Replace(data, []byte("<title>"), []byte(head), 1)
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			w.Header().Set("Cache-Control", "no-store")
			if r.Method != http.MethodHead {
				_, _ = w.Write(data)
			}
		case "/raven-bridge.js":
			app.serveShell(w, r, "bridge.js", "text/javascript; charset=utf-8")
		case "/raven-setup.js":
			app.serveShell(w, r, "setup.js", "text/javascript; charset=utf-8")
		case "/raven-setup.css":
			app.serveShell(w, r, "setup.css", "text/css; charset=utf-8")
		case "/raven-logo.png":
			app.serveShell(w, r, "logo.png", "image/png")
		case "/raven-native/open-original":
			app.openOriginal(w, r)
		default:
			if isGatewayPath(r.URL.Path) {
				origin := app.origin.Load()
				if origin == nil {
					writeError(w, http.StatusServiceUnavailable, "请先配置服务地址")
					return
				}
				if err := app.ensureGateway(r.Context(), origin); err != nil {
					writeError(w, http.StatusServiceUnavailable, err.Error())
					return
				}
				if origin != app.origin.Load() {
					writeError(w, http.StatusConflict, "服务地址已更换，请重试")
					return
				}
				proxyGateway(w, r, origin)
				return
			}
			next.ServeHTTP(w, r)
		}
	})
}

// serveShell serves a named local resource without exposing the shell's embedded filesystem.
func (app *App) serveShell(w http.ResponseWriter, r *http.Request, name, contentType string) {
	path := "shell/" + name
	if name == "logo.png" {
		path = "build/appicon.png"
	}
	data, err := bundled.ReadFile(path)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", contentType)
	w.Header().Set("Cache-Control", "no-store")
	if r.Method != http.MethodHead {
		_, _ = w.Write(data)
	}
}

type TaskNotice struct {
	Run          string `json:"run"`
	Status       string `json:"status"`
	Approval     string `json:"approval"`
	Conversation string `json:"conversation"`
	Recipient    string `json:"recipient"`
}

var noticeID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,64}$`)

// ShowNotice displays a native Windows notification using the existing task event contract.
func (app *App) ShowNotice(event TaskNotice) error {
	labels := map[string]string{
		"completed": "对话回复已完成", "failed": "任务执行失败", "approval": "有任务等待审批",
	}
	label := labels[event.Status]
	if label == "" || !noticeID.MatchString(event.Run) || !noticeID.MatchString(event.Conversation) ||
		!sessionToken.MatchString(event.Recipient) || (event.Status == "approval" && !noticeID.MatchString(event.Approval)) {
		return errors.New("任务通知格式无效")
	}
	id := event.Recipient + ":" + event.Run + ":" + event.Status + ":" + event.Approval
	app.noticeMu.Lock()
	defer app.noticeMu.Unlock()
	if _, alreadySeen := app.seenNotices[id]; alreadySeen {
		return nil
	}
	if err := runtime.SendNotification(app.ctx, runtime.NotificationOptions{
		ID: id, Title: appTitle, Body: label,
		Data: map[string]interface{}{"recipient": event.Recipient, "conversation": event.Conversation},
	}); err != nil {
		return err
	}
	app.seenNotices[id] = struct{}{}
	app.noticeOrder = append(app.noticeOrder, id)
	if len(app.noticeOrder) > 512 {
		delete(app.seenNotices, app.noticeOrder[0])
		app.noticeOrder = app.noticeOrder[1:]
	}
	return nil
}

// showRemoteWindow restores the client from either the taskbar or the tray.
func showRemoteWindow(ctx context.Context) {
	if runtime.WindowIsMinimised(ctx) {
		runtime.WindowUnminimise(ctx)
	}
	runtime.WindowShow(ctx)
}

// startup saves the frontend context and starts the tray loop.
func (app *App) startup(ctx context.Context) {
	app.ctx = ctx
	go app.runTray(ctx)
}

// runTray keeps the tray window and its Win32 message loop on the same thread.
func (app *App) runTray(ctx context.Context) {
	goruntime.LockOSThread()
	defer goruntime.UnlockOSThread()
	systray.Run(func() {
		icon, _ := bundled.ReadFile("build/windows/icon.ico")
		systray.SetIcon(icon)
		systray.SetTooltip(appTitle)
		systray.SetOnClick(func(systray.IMenu) { showRemoteWindow(ctx) })
		systray.AddMenuItem("显示窗口", "显示渡鸦远程桌面").Click(func() { showRemoteWindow(ctx) })
		systray.AddMenuItem("退出程序", "退出渡鸦远程桌面").Click(func() {
			app.quitting.Store(true)
			runtime.Quit(ctx)
		})
	}, func() {})
}

// main starts the Windows client with embedded assets and the system WebView2.
func main() {
	root, err := os.UserConfigDir()
	if err != nil {
		log.Fatal(err)
	}
	root = filepath.Join(root, "Raven-Watcher", "Raven-Watcher-Remote")
	dist, err := fs.Sub(bundled, "dist")
	if err != nil {
		log.Fatal(err)
	}
	app := &App{configFile: filepath.Join(root, "server.json"), assets: dist, seenNotices: make(map[string]struct{})}
	app.connection()
	var corners sync.Once
	err = wails.Run(&options.App{
		Title: appTitle, Width: 1240, Height: 820, MinWidth: 1220, MinHeight: 530, Frameless: true,
		Windows:     &windows.Options{WindowClassName: mainWindowClass, WebviewUserDataPath: filepath.Join(root, "webview2")},
		AssetServer: &assetserver.Options{Assets: dist, Middleware: app.serve},
		Bind:        []interface{}{app},
		SingleInstanceLock: &options.SingleInstanceLock{
			UniqueId: "e2dda3a5-4b8d-4bb9-a67a-dd270f199a68",
			OnSecondInstanceLaunch: func(_ options.SecondInstanceData) {
				if app.ctx != nil {
					showRemoteWindow(app.ctx)
				}
			},
		},
		OnStartup: app.startup,
		OnDomReady: func(ctx context.Context) {
			corners.Do(func() { roundMainWindow(ctx) })
			app.notificationInit.Do(func() {
				if err := runtime.InitializeNotifications(ctx); err != nil {
					log.Printf("初始化桌面通知: %v", err)
					return
				}
				runtime.OnNotificationResponse(ctx, func(result runtime.NotificationResult) {
					if result.Error == nil {
						runtime.EventsEmit(ctx, "raven:notice-activation", result.Response.UserInfo)
					}
				})
			})
		},
		OnBeforeClose: func(ctx context.Context) bool {
			if app.quitting.Load() {
				return false
			}
			runtime.WindowHide(ctx)
			return true
		},
		OnShutdown: func(ctx context.Context) {
			systray.Quit()
			runtime.CleanupNotifications(ctx)
		},
	})
	if err != nil {
		log.Fatal(err)
	}
}
