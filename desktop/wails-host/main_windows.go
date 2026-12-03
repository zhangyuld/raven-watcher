package main

import (
	"context"
	"embed"
	"encoding/json"
	"io/fs"
	"log"
	"os"
	"path/filepath"
	goruntime "runtime"
	"sync"
	"sync/atomic"
	"time"

	"github.com/energye/systray"
	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/windows"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

//go:embed shell/*.html shell/*.css shell/*.js build/python-portable-release.json build/windows/icon.ico
var assets embed.FS

const hostTitle = "渡鸦主机"

type HostStatus struct {
	Phase   string `json:"phase"`
	Message string `json:"message"`
}

type Host struct {
	mu          sync.Mutex
	state       HostStatus
	ctx         context.Context
	cancel      context.CancelFunc
	stopRun     context.CancelFunc
	finished    chan struct{}
	process     *backendProcess
	python      string
	accountMu   sync.Mutex
	session     *localSession
	secondary   map[string]*backendProcess
	resources   string
	directory   string
	release     portableRelease
	notices     chan taskNotice
	remote      *remoteListener
	maintenance bool
	siteMu      sync.Mutex

	sitePreviewMu sync.Mutex
	sitePreview   *pendingSitePreview

	clientDownloadsMu sync.Mutex
	clientFile        *clientFileSelection
	quitting          atomic.Bool
}

// Status reports progress without exposing the backend address or its access token.
func (host *Host) Status() HostStatus {
	host.mu.Lock()
	defer host.mu.Unlock()
	return host.state
}

// update publishes one initialization state for the local progress window.
func (host *Host) update(phase, message string) {
	host.mu.Lock()
	defer host.mu.Unlock()
	host.state = HostStatus{Phase: phase, Message: message}
}

// Retry starts at most one initialization attempt after a failure.
func (host *Host) Retry() {
	host.mu.Lock()
	if host.ctx == nil || host.ctx.Err() != nil || host.finished != nil || host.maintenance {
		host.mu.Unlock()
		return
	}
	host.state = HostStatus{Phase: "preparing", Message: "正在检查本机 Python…"}
	done := make(chan struct{})
	host.finished = done
	ctx, cancel := context.WithCancel(host.ctx)
	host.stopRun = cancel
	host.mu.Unlock()
	go func() {
		defer cancel()
		host.run(ctx, done)
	}()
}

// run owns initialization, backend readiness and shutdown for one attempt.
func (host *Host) run(ctx context.Context, done chan struct{}) {
	defer func() {
		host.stopSecondary()
		host.mu.Lock()
		defer host.mu.Unlock()
		host.finished = nil
		host.stopRun = nil
		host.process = nil
		close(done)
	}()
	if err := recoverSite(host.directory); err != nil {
		host.update("failed", "整站迁移恢复失败，请检查数据目录")
		return
	}
	python, err := preparePython(ctx, host.resources, host.directory, host.release, func(message string) {
		host.update("preparing", message)
	})
	if err != nil {
		host.update("failed", err.Error())
		return
	}
	host.update("preparing", "正在启动主机后端…")
	process, err := startBackend(ctx, host.resources, host.directory, host.directory, "legacy", python, host.notices)
	if err != nil {
		host.update("failed", err.Error())
		return
	}
	restoreConnectionKeys(ctx, process)
	host.mu.Lock()
	host.python, host.process = python, process
	host.mu.Unlock()
	if host.remote != nil {
		host.remote.start(ctx)
	}
	host.update("ready", "Python 后端已就绪")
	select {
	case <-ctx.Done():
		process.stop()
	case <-process.exit:
		host.update("failed", "Python 后端已退出，请重试")
	}
}

// startup registers the tray and initializes the host in its user-data directory.
func (host *Host) startup(ctx context.Context) {
	host.mu.Lock()
	host.ctx, host.cancel = context.WithCancel(ctx)
	host.mu.Unlock()
	go host.runTray(ctx)
	host.startNotifications()
	host.Retry()
}

// showHostWindow restores the host from either the taskbar or the tray.
func showHostWindow(ctx context.Context) {
	if runtime.WindowIsMinimised(ctx) {
		runtime.WindowUnminimise(ctx)
	}
	runtime.WindowShow(ctx)
}

// runTray keeps the tray window and its Win32 message loop on the same thread.
func (host *Host) runTray(ctx context.Context) {
	goruntime.LockOSThread()
	defer goruntime.UnlockOSThread()
	systray.Run(func() {
		icon, _ := assets.ReadFile("build/windows/icon.ico")
		systray.SetIcon(icon)
		systray.SetTooltip(hostTitle)
		systray.SetOnClick(func(systray.IMenu) { showHostWindow(ctx) })
		systray.AddMenuItem("显示窗口", "显示"+hostTitle).Click(func() { showHostWindow(ctx) })
		systray.AddMenuItem("退出程序", "退出"+hostTitle).Click(func() {
			host.quitting.Store(true)
			runtime.Quit(ctx)
		})
	}, func() {})
}

// beforeClose hides ordinary window closes and allows shutdown after a tray exit.
func (host *Host) beforeClose(ctx context.Context) bool {
	if host.quitting.Load() {
		return false
	}
	runtime.WindowHide(ctx)
	return true
}

// shutdown gives the supervisor time to drain the owned backend.
func (host *Host) shutdown(_ context.Context) {
	systray.Quit()
	if host.cancel == nil {
		return
	}
	host.cancel()
	if host.remote != nil {
		host.remote.close()
	}
	host.mu.Lock()
	done := host.finished
	host.mu.Unlock()
	if done != nil {
		select {
		case <-done:
		case <-time.After(12 * time.Second):
		}
	}
}

func main() {
	executable, err := os.Executable()
	if err != nil {
		log.Fatal(err)
	}
	config, err := os.UserConfigDir()
	if err != nil {
		log.Fatal(err)
	}
	directory := filepath.Join(config, "Raven-Watcher", "Raven-Watcher-Host")
	if err := os.MkdirAll(directory, 0700); err != nil {
		log.Fatal(err)
	}
	var release portableRelease
	raw, err := assets.ReadFile("build/python-portable-release.json")
	if err != nil {
		log.Fatal(err)
	}
	if err = json.Unmarshal(raw, &release); err != nil {
		log.Fatal(err)
	}
	shell, err := fs.Sub(assets, "shell")
	if err != nil {
		log.Fatal(err)
	}
	host := &Host{resources: filepath.Join(filepath.Dir(executable), "resources"), directory: directory, release: release}
	host.remote = newRemoteListener(host)
	var corners sync.Once
	err = wails.Run(&options.App{
		Title: hostTitle, Width: 1240, Height: 820, MinWidth: 1220, MinHeight: 530, Frameless: true,
		Windows:     &windows.Options{WindowClassName: mainWindowClass, WebviewUserDataPath: filepath.Join(directory, "webview2")},
		AssetServer: &assetserver.Options{Assets: shell, Middleware: host.serve}, Bind: []interface{}{host},
		SingleInstanceLock: &options.SingleInstanceLock{
			UniqueId: "42ff4b78-87cb-494e-be56-28fdaf992d59",
			OnSecondInstanceLaunch: func(_ options.SecondInstanceData) {
				host.mu.Lock()
				ctx := host.ctx
				host.mu.Unlock()
				if ctx != nil && ctx.Err() == nil {
					showHostWindow(ctx)
				}
			},
		},
		OnDomReady: func(ctx context.Context) { corners.Do(func() { roundMainWindow(ctx) }) },
		OnStartup: host.startup, OnBeforeClose: host.beforeClose, OnShutdown: host.shutdown,
	})
	if err != nil {
		log.Fatal(err)
	}
}
