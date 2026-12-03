package main

import (
	"crypto/subtle"
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"
)

const remoteCookie = "raven_session"
const remoteLoginLimit = 8192
const remoteRetryWindow = 10 * time.Minute

type remoteAuth struct {
	host     *Host
	sessions *remoteSessions
	loginMu  sync.Mutex
	failures int
	retryAt  time.Time
}

type remoteIdentity struct {
	account persistedAccount
	session remoteSessionRecord
	token   string
}

// newRemoteAuth binds the gateway's browser authentication to the host's account registry.
func newRemoteAuth(host *Host) *remoteAuth {
	return &remoteAuth{host: host, sessions: newRemoteSessions(host.directory)}
}

// acceptsRemoteOrigin checks the original host supplied by the loopback gateway or HTTPS tunnel.
func acceptsRemoteOrigin(r *http.Request) bool {
	if r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		return false
	}
	origin := r.Header.Get("Origin")
	if origin == "" {
		return true
	}
	parsed, err := url.Parse(origin)
	return err == nil && strings.EqualFold(parsed.Host, r.Host) &&
		(parsed.Scheme == "http" || parsed.Scheme == "https") && parsed.User == nil &&
		parsed.Path == "" && parsed.RawQuery == "" && !parsed.ForceQuery && parsed.Fragment == ""
}

// remoteSessionCookie keeps sessions inaccessible to renderer scripts and preserves HTTPS-only delivery.
func remoteSessionCookie(r *http.Request, value string, lifetime int) *http.Cookie {
	return &http.Cookie{Name: remoteCookie, Value: value, Path: "/", MaxAge: lifetime, HttpOnly: true,
		SameSite: http.SameSiteStrictMode, Secure: r.TLS != nil || r.Header.Get("X-Forwarded-Proto") == "https"}
}

// login validates one bounded login request and commits its browser session.
func (auth *remoteAuth) login(w http.ResponseWriter, r *http.Request) {
	var input AccountLogin
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, remoteLoginLimit))
	if decoder.Decode(&input) != nil || decoder.Decode(new(any)) != io.EOF {
		writeWorkspaceError(w, http.StatusBadRequest, "登录请求格式无效")
		return
	}
	auth.loginMu.Lock()
	defer auth.loginMu.Unlock()
	now := auth.sessions.now()
	if !now.Before(auth.retryAt) {
		auth.failures = 0
	}
	if auth.failures >= 8 {
		writeWorkspaceError(w, http.StatusTooManyRequests, "尝试过于频繁，请十分钟后重试")
		return
	}
	auth.host.accountMu.Lock()
	defer auth.host.accountMu.Unlock()
	if auth.host.siteMaintenance() {
		writeWorkspaceError(w, http.StatusServiceUnavailable, "主机正在备份或恢复数据")
		return
	}
	registry, err := readAccounts(auth.host.directory)
	if err != nil || len(registry.Accounts) == 0 {
		writeWorkspaceError(w, http.StatusServiceUnavailable, "请先在桌面完成管理员账户设置")
		return
	}
	account, ok := registry.authenticate(input)
	if !ok {
		auth.failures++
		auth.retryAt = now.Add(remoteRetryWindow)
		writeWorkspaceError(w, http.StatusUnauthorized, "用户名或密码错误")
		return
	}
	if r.Context().Err() != nil {
		return
	}
	token, _, err := auth.sessions.issue(registry, account)
	if err != nil {
		writeWorkspaceError(w, http.StatusServiceUnavailable, "无法保存远程登录会话")
		return
	}
	auth.failures = 0
	http.SetCookie(w, remoteSessionCookie(r, token, int(remoteSessionLifetime/time.Second)))
	writeRemoteJSON(w, map[string]bool{"authenticated": true})
}

// identity authenticates an individual request and requires CSRF protection for mutations.
func (auth *remoteAuth) identity(w http.ResponseWriter, r *http.Request) (remoteIdentity, bool) {
	auth.host.accountMu.Lock()
	defer auth.host.accountMu.Unlock()
	cookie, err := r.Cookie(remoteCookie)
	if err == nil {
		registry, err := readAccounts(auth.host.directory)
		if err == nil {
			record, valid := auth.sessions.lookup(registry, cookie.Value)
			if valid {
				if r.Method != http.MethodGet && r.Method != http.MethodHead &&
					subtle.ConstantTimeCompare([]byte(r.Header.Get("X-Raven-CSRF")), []byte(record.CSRF)) != 1 {
					writeWorkspaceError(w, http.StatusForbidden, "会话校验失败，请刷新页面")
					return remoteIdentity{}, false
				}
				for _, account := range registry.Accounts {
					if account.ID == record.AccountID {
						return remoteIdentity{account, record, cookie.Value}, true
					}
				}
			}
		}
	}
	writeWorkspaceError(w, http.StatusUnauthorized, "登录已过期，请重新登录")
	return remoteIdentity{}, false
}

// serve handles the existing browser login contract and hands verified requests to the gateway.
func (auth *remoteAuth) serve(w http.ResponseWriter, r *http.Request, forward func(http.ResponseWriter, *http.Request, remoteIdentity)) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Header().Set("Referrer-Policy", "no-referrer")
	if auth.host.siteMaintenance() {
		writeWorkspaceError(w, http.StatusServiceUnavailable, "主机正在备份或恢复数据")
		return
	}
	if !acceptsRemoteOrigin(r) {
		writeWorkspaceError(w, http.StatusForbidden, "访问来源无效")
		return
	}
	if r.Method == http.MethodPost && r.URL.Path == "/remote/login" {
		auth.login(w, r)
		return
	}
	identity, ok := auth.identity(w, r)
	if !ok {
		return
	}
	switch {
	case r.Method == http.MethodGet && r.URL.Path == "/remote/session":
		writeRemoteJSON(w, map[string]any{"baseUrl": "/api", "token": "", "csrf": identity.session.CSRF,
			"web": true, "version": applicationVersion, "account": accountPublic(identity.account)})
	case r.Method == http.MethodPost && r.URL.Path == "/remote/logout":
		if err := auth.logout(identity.token); err != nil {
			writeWorkspaceError(w, http.StatusServiceUnavailable, "无法注销远程会话")
			return
		}
		http.SetCookie(w, remoteSessionCookie(r, "", -1))
		writeRemoteJSON(w, map[string]bool{"saved": true})
	default:
		if strings.HasPrefix(r.URL.Path, "/api/") && !remoteRouteAllowed(r.Method,
			strings.TrimPrefix(r.URL.EscapedPath(), "/api"), r.Header.Get("X-Raven-Client") == "remote-desktop", identity.account.Admin) {
			writeWorkspaceError(w, http.StatusForbidden, "此模块仅可在桌面端管理")
			return
		}
		forward(w, r, identity)
	}
}

// logout uses the current registry so a concurrent password change cannot discard a newer session.
func (auth *remoteAuth) logout(token string) error {
	auth.host.accountMu.Lock()
	defer auth.host.accountMu.Unlock()
	registry, err := readAccounts(auth.host.directory)
	if err != nil {
		return err
	}
	return auth.sessions.revoke(registry, token)
}

// writeRemoteJSON writes a successful browser gateway response.
func writeRemoteJSON(w http.ResponseWriter, value any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	_ = json.NewEncoder(w).Encode(value)
}
