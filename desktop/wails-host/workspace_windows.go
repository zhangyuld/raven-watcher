package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"strings"
	"time"
)

var localBackendClient = &http.Client{
	Transport:     &http.Transport{Proxy: nil, ResponseHeaderTimeout: 11 * time.Minute},
	CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse },
}

const applicationVersion = "1.1.0"

var workspaceBridge = []byte(`<meta name="wails-options" content="noautoinject"><script src="/wails/ipc.js"></script><script src="/wails/runtime.js"></script><script src="/workspace.js"></script><title>`)

// injectWorkspaceBridge makes the desktop API available before the Vue modules load.
func injectWorkspaceBridge(index []byte) []byte {
	return bytes.Replace(index, []byte("<title>"), workspaceBridge, 1)
}

type RendererRuntime struct {
	BaseURL string `json:"baseUrl"`
	Token   string `json:"token"`
	Version string `json:"version"`
}

// authorizedRuntime resolves a valid renderer session and its current Python process.
func (host *Host) authorizedRuntime() (*localSession, *backendProcess, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	if host.siteMaintenance() {
		return nil, nil, errors.New("主机正在备份或恢复数据")
	}
	registry, err := readAccounts(host.directory)
	if err != nil {
		return nil, nil, err
	}
	session := host.validSession(registry)
	if session == nil {
		return nil, nil, errors.New("请先登录渡鸦")
	}
	if session.account.ID != "legacy" {
		if process := host.secondary[session.account.ID]; process != nil && processRunning(process) {
			return session, process, nil
		}
		return nil, nil, errors.New("账户后端已退出，请重新登录")
	}
	host.mu.Lock()
	defer host.mu.Unlock()
	if host.process == nil || !processRunning(host.process) {
		return nil, nil, errors.New("主机后端尚未就绪")
	}
	return session, host.process, nil
}

// processRunning checks the owned worker without querying an unrelated OS process.
func processRunning(process *backendProcess) bool {
	select {
	case <-process.exit:
		return false
	default:
		return true
	}
}

// GetRuntime returns a same-origin URL and the renderer token; the Python token remains in Go.
func (host *Host) GetRuntime() (RendererRuntime, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil {
		return RendererRuntime{}, err
	}
	return RendererRuntime{BaseURL: "/api", Token: session.token, Version: applicationVersion}, nil
}

// serve exposes the bundled Vue workspace and its authenticated API through Wails.
func (host *Host) serve(next http.Handler) http.Handler {
	frontend := filepath.Join(host.resources, "frontend", "dist")
	files := http.FileServer(http.Dir(frontend))
	liveFrontend := workspaceVite()
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasPrefix(r.URL.Path, "/api/"):
			host.proxyWorkspace(w, r)
		case liveFrontend != nil && workspaceViteRoute(r):
			liveFrontend.ServeHTTP(w, r)
		case r.URL.Path == "/workspace":
			index, err := os.ReadFile(filepath.Join(frontend, "index.html"))
			if err != nil {
				http.Error(w, "前端资源不可用", http.StatusInternalServerError)
				return
			}
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			_, _ = w.Write(injectWorkspaceBridge(index))
		case strings.HasPrefix(r.URL.Path, "/assets/"):
			files.ServeHTTP(w, r)
		default:
			next.ServeHTTP(w, r)
		}
	})
}

// protectedRoute keeps credentials and process-control endpoints behind fixed Go methods.
func protectedRoute(method, route string) bool {
	return route == "/session" || strings.HasPrefix(route, "/session/") || strings.HasPrefix(route, "/desktop/") || strings.HasPrefix(route, "/diagnostics/") ||
		(method == http.MethodPut && strings.HasPrefix(route, "/connections/"))
}

// proxyWorkspace forwards an authenticated native renderer request to its owned service.
func (host *Host) proxyWorkspace(w http.ResponseWriter, r *http.Request) {
	session, process, err := host.authorizedRuntime()
	if err != nil || subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+session.token)) != 1 {
		writeWorkspaceError(w, http.StatusUnauthorized, "请先登录渡鸦")
		return
	}
	route := strings.TrimPrefix(r.URL.Path, "/api")
	if path.Clean(route) != route || protectedRoute(r.Method, route) || r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		writeWorkspaceError(w, http.StatusForbidden, "操作不受支持")
		return
	}
	endpoint := *r.URL
	endpoint.Scheme, endpoint.Host = "http", fmt.Sprintf("127.0.0.1:%d", process.port)
	endpoint.Path, endpoint.RawPath = route, ""
	request, err := http.NewRequestWithContext(r.Context(), r.Method, endpoint.String(), r.Body)
	if err != nil {
		writeWorkspaceError(w, http.StatusBadRequest, "请求格式无效")
		return
	}
	request.ContentLength = r.ContentLength
	for _, name := range []string{"Accept", "Content-Type", "Range"} {
		if value := r.Header.Get(name); strings.TrimSpace(value) != "" {
			request.Header.Set(name, value)
		}
	}
	request.Header.Set("Authorization", "Bearer "+process.token)
	response, err := localBackendClient.Do(request)
	if err != nil {
		writeWorkspaceError(w, http.StatusBadGateway, "本地后端暂不可用")
		return
	}
	defer response.Body.Close()
	if response.StatusCode >= 300 && response.StatusCode < 400 {
		writeWorkspaceError(w, http.StatusBadGateway, "本地后端返回了意外的重定向")
		return
	}
	for _, name := range []string{"Content-Type", "Content-Disposition", "Content-Range", "Accept-Ranges"} {
		if value := response.Header.Get(name); value != "" {
			w.Header().Set(name, value)
		}
	}
	w.Header().Set("Content-Security-Policy", "default-src 'none'; sandbox")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(response.StatusCode)
	_, _ = io.Copy(w, response.Body)
}

// writeWorkspaceError returns the error shape used by the existing Vue gateway client.
func writeWorkspaceError(w http.ResponseWriter, status int, detail string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{"detail": detail})
}

// backendJSONError preserves a bounded error from a private backend route.
type backendJSONError struct {
	status int
	detail string
}

func (failure *backendJSONError) Error() string { return failure.detail }

// backendJSON performs private RPCs using fixed routes owned by the Go process.
func backendJSON(ctx context.Context, process *backendProcess, method, route string, value any) (json.RawMessage, error) {
	ctx, cancel := context.WithTimeout(ctx, 605*time.Second)
	defer cancel()
	var body io.Reader
	if value != nil {
		raw, err := json.Marshal(value)
		if err != nil {
			return nil, err
		}
		body = bytes.NewReader(raw)
	}
	request, err := http.NewRequestWithContext(ctx, method, fmt.Sprintf("http://127.0.0.1:%d%s", process.port, route), body)
	if err != nil {
		return nil, err
	}
	request.Header.Set("Authorization", "Bearer "+process.token)
	if value != nil {
		request.Header.Set("Content-Type", "application/json")
	}
	response, err := localBackendClient.Do(request)
	if err != nil {
		return nil, errors.New("本地后端暂不可用")
	}
	defer response.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(response.Body, 8*1024*1024+1))
	if err != nil || len(raw) > 8*1024*1024 || !json.Valid(raw) {
		return nil, errors.New("本地后端响应无效")
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		var failure struct {
			Detail string `json:"detail"`
		}
		if json.Unmarshal(raw, &failure) == nil && failure.Detail != "" && len(failure.Detail) <= 4000 {
			return nil, &backendJSONError{status: response.StatusCode, detail: failure.Detail}
		}
		return nil, errors.New("本地后端请求失败")
	}
	return raw, nil
}
