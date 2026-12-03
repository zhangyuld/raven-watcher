package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const remoteUploadLimit = 40 * 1024 * 1024

type remoteGateway struct {
	auth     *remoteAuth
	host     *Host
	assets   http.Handler
	settings sync.Mutex
	notices  remoteNoticeQueue
}

// newRemoteGateway assembles the account-bound HTTP handler used by the loopback listener.
func newRemoteGateway(host *Host) *remoteGateway {
	return &remoteGateway{
		auth:   newRemoteAuth(host),
		host:   host,
		assets: http.FileServer(http.Dir(filepath.Join(host.resources, "frontend", "dist"))),
	}
}

// ServeHTTP separates static pages, the protocol probe and authenticated calls.
func (gateway *remoteGateway) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	route := r.URL.Path
	if route == "/remote/health" && r.Method == http.MethodGet {
		if !acceptsRemoteOrigin(r) {
			writeWorkspaceError(w, http.StatusForbidden, "访问来源无效")
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		writeRemoteJSON(w, map[string]any{"service": "raven-watcher", "desktopApi": 1, "mobileApi": 1})
		return
	}
	if strings.HasPrefix(route, "/api/") || strings.HasPrefix(route, "/remote/") {
		gateway.auth.serve(w, r, gateway.forward)
		return
	}
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		writeWorkspaceError(w, http.StatusMethodNotAllowed, "请求方法不支持")
		return
	}
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Header().Set("Referrer-Policy", "no-referrer")
	switch {
	case route == "/downloads/index.json" || strings.HasPrefix(route, "/downloads/files/"):
		gateway.host.serveClientDownloads(w, r)
		return
	case route == "/download":
		r = r.Clone(r.Context())
		r.URL.Path, r.URL.RawPath = "/", ""
	case route == "/":
	case strings.HasPrefix(route, "/assets/") && route == r.URL.EscapedPath() &&
		!strings.ContainsAny(route, "\\:") && !strings.Contains(route, "..") && !strings.HasSuffix(route, "/"):
	default:
		http.NotFound(w, r)
		return
	}
	gateway.assets.ServeHTTP(w, r)
}

// remoteProcess resolves an authenticated account to an isolated Python worker.
func (host *Host) remoteProcess(identity remoteIdentity) (*backendProcess, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	if host.siteMaintenance() {
		return nil, errors.New("主机正在备份或恢复数据")
	}
	registry, err := readAccounts(host.directory)
	if err != nil {
		return nil, err
	}
	if !validRemoteRecord(identity.session, registry, time.Now().UnixMilli()) {
		return nil, errors.New("账户会话已失效")
	}
	host.mu.Lock()
	primary, python := host.process, host.python
	host.mu.Unlock()
	if primary == nil || !processRunning(primary) || host.ctx.Err() != nil {
		return nil, errors.New("主机后端尚未就绪")
	}
	if identity.account.ID == "legacy" {
		return primary, nil
	}
	if err := host.startSecondary(identity.account.ID, python); err != nil {
		return nil, err
	}
	return host.secondary[identity.account.ID], nil
}

// remoteSettingsDomain identifies writes that require an optimistic settings revision.
func remoteSettingsDomain(route string) string {
	switch {
	case route == "/settings/theme":
		return "theme"
	case route == "/settings":
		return "general"
	case route == "/personas":
		return "personas"
	case strings.HasPrefix(route, "/connections/"):
		return "models"
	}
	return ""
}

var remoteSettingsFields = map[string][]string{
	"general":  {"normalize_input", "tools_enabled", "welcome_message", "general_prompt", "discussion", "cross_session_memory_enabled"},
	"theme":    {"theme"},
	"personas": {"personas", "default_persona_id"},
	"models":   {"connections", "active_connection_id"},
	"web":      {"web"},
}

// remoteSettingsRevisions hashes the visible settings independently for each editor.
func remoteSettingsRevisions(raw []byte) (map[string]string, error) {
	var values map[string]json.RawMessage
	if err := json.Unmarshal(raw, &values); err != nil || values == nil {
		return nil, errors.New("设置响应无效")
	}
	revisions := make(map[string]string, len(remoteSettingsFields))
	for domain, fields := range remoteSettingsFields {
		var payload []json.RawMessage
		for _, field := range fields {
			payload = append(payload, values[field])
		}
		encoded, err := json.Marshal(payload)
		if err != nil {
			return nil, err
		}
		sum := sha256.Sum256(encoded)
		revisions[domain] = hex.EncodeToString(sum[:])
	}
	return revisions, nil
}

// currentRemoteRevisions obtains current revision values through the private Python API.
func currentRemoteRevisions(ctx context.Context, process *backendProcess) (map[string]string, error) {
	value, err := backendJSON(ctx, process, http.MethodGet, "/settings", nil)
	if err != nil {
		return nil, err
	}
	return remoteSettingsRevisions(value)
}

// forward sends authorized work to the owning Python worker and keeps its token inside Go.
func (gateway *remoteGateway) forward(w http.ResponseWriter, r *http.Request, identity remoteIdentity) {
	if r.URL.Path == "/remote/task-notices" && r.Method == http.MethodGet && r.Header.Get("X-Raven-Client") == "remote-desktop" {
		gateway.pollNotices(w, r, identity)
		return
	}
	if r.URL.Path == "/remote/rpc" && r.Method == http.MethodPost {
		gateway.rpc(w, r, identity)
		return
	}
	if !strings.HasPrefix(r.URL.Path, "/api/") {
		writeWorkspaceError(w, http.StatusNotFound, "远程操作尚未接入")
		return
	}
	process, err := gateway.auth.host.remoteProcess(identity)
	if err != nil {
		writeWorkspaceError(w, http.StatusServiceUnavailable, "账户后端暂不可用")
		return
	}
	route := strings.TrimPrefix(r.URL.Path, "/api")
	var body io.Reader
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		content, err := io.ReadAll(http.MaxBytesReader(w, r.Body, remoteUploadLimit))
		if err != nil {
			var tooLarge *http.MaxBytesError
			if errors.As(err, &tooLarge) {
				writeWorkspaceError(w, http.StatusRequestEntityTooLarge, "附件或请求超过40MiB限制")
			} else {
				writeWorkspaceError(w, http.StatusBadRequest, "请求内容无法读取")
			}
			return
		}
		body = bytes.NewReader(content)
	}
	domain := ""
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		domain = remoteSettingsDomain(route)
	}
	if domain != "" {
		gateway.settings.Lock()
		defer gateway.settings.Unlock()
		revisions, err := currentRemoteRevisions(r.Context(), process)
		if err != nil {
			writeWorkspaceError(w, http.StatusBadGateway, "无法读取本地设置")
			return
		}
		if r.Header.Get("X-Raven-Revision") != revisions[domain] {
			writeWorkspaceError(w, http.StatusConflict, "设置已在其他设备修改，请保留草稿并重新加载后再保存")
			return
		}
	}
	upstream, err := http.NewRequestWithContext(r.Context(), r.Method, fmt.Sprintf("http://127.0.0.1:%d%s", process.port, r.URL.RequestURI()[4:]), body)
	if err != nil {
		writeWorkspaceError(w, http.StatusBadRequest, "请求格式无效")
		return
	}
	for _, name := range []string{"Content-Type", "Accept", "Range"} {
		if value := r.Header.Get(name); strings.TrimSpace(value) != "" {
			upstream.Header.Set(name, value)
		}
	}
	upstream.Header.Set("Authorization", "Bearer "+process.token)
	upstream.Header.Set("X-Raven-Upstream-Remote", "1")
	if r.Header.Get("X-Raven-Client") == "remote-desktop" {
		upstream.Header.Set("X-Raven-Upstream-Notice", identity.noticeRecipient())
	}
	response, err := localBackendClient.Do(upstream)
	if err != nil {
		writeWorkspaceError(w, http.StatusBadGateway, "本地后端暂不可用")
		return
	}
	defer response.Body.Close()
	if response.StatusCode >= 300 && response.StatusCode < 400 {
		writeWorkspaceError(w, http.StatusBadGateway, "本地后端返回了意外的重定向")
		return
	}
	if route == "/settings" && r.Method == http.MethodGet && response.StatusCode == http.StatusOK {
		raw, err := io.ReadAll(io.LimitReader(response.Body, 8*1024*1024+1))
		revisions, revisionErr := remoteSettingsRevisions(raw)
		if err != nil || revisionErr != nil || len(raw) > 8*1024*1024 {
			writeWorkspaceError(w, http.StatusBadGateway, "本地后端设置响应无效")
			return
		}
		headers, _ := json.Marshal(revisions)
		w.Header().Set("X-Raven-Revisions", string(headers))
		writeRemoteJSON(w, json.RawMessage(raw))
		return
	}
	if domain != "" && response.StatusCode < 300 {
		revisions, err := currentRemoteRevisions(r.Context(), process)
		if err == nil {
			w.Header().Set("X-Raven-Revision", revisions[domain])
		}
	}
	for _, name := range []string{"Content-Type", "Content-Disposition", "Content-Range", "Accept-Ranges"} {
		if value := response.Header.Get(name); value != "" {
			w.Header().Set(name, value)
		}
	}
	w.Header().Set("Content-Security-Policy", "default-src 'none'; sandbox")
	w.Header().Set("X-Accel-Buffering", "no")
	w.WriteHeader(response.StatusCode)
	if strings.HasPrefix(response.Header.Get("Content-Type"), "text/event-stream") {
		flush := http.NewResponseController(w)
		_ = flush.Flush()
		buffer := make([]byte, 8192)
		for {
			n, err := response.Body.Read(buffer)
			if n > 0 {
				if _, writeErr := w.Write(buffer[:n]); writeErr != nil {
					return
				}
				_ = flush.Flush()
			}
			if err != nil {
				return
			}
		}
	}
	_, _ = io.Copy(w, response.Body)
}
