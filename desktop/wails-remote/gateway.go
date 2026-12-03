package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

const desktopAPI = 1
const sessionName = "raven_session"

var sessionToken = regexp.MustCompile(`^[a-f0-9]{64}$`)
var gatewayClient = &http.Client{
	Transport: &http.Transport{
		Proxy:                 http.ProxyFromEnvironment,
		DialContext:           (&net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		ForceAttemptHTTP2:     true,
		TLSHandshakeTimeout:   10 * time.Second,
		ResponseHeaderTimeout: 35 * time.Second,
		IdleConnTimeout:       90 * time.Second,
	},
	CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
		return http.ErrUseLastResponse
	},
}

// parseOrigin accepts the same bare host or HTTPS root address as the legacy app.
func parseOrigin(value string) (*url.URL, error) {
	value = strings.TrimSpace(value)
	if value == "" || len(value) > 2048 {
		return nil, errors.New("请输入 HTTPS 服务地址")
	}
	if !strings.Contains(value, "://") {
		value = "https://" + value
	}
	target, err := url.Parse(value)
	if err != nil || target.Scheme != "https" || target.Hostname() == "" || target.User != nil ||
		(target.EscapedPath() != "/" && target.EscapedPath() != "") || target.ForceQuery ||
		target.RawQuery != "" || strings.Contains(value, "#") || target.Opaque != "" {
		return nil, errors.New("请输入 HTTPS 服务根地址")
	}
	return &url.URL{Scheme: "https", Host: strings.ToLower(target.Host)}, nil
}

// probeGateway verifies the selected host before any credentials are sent.
func probeGateway(ctx context.Context, origin *url.URL) error {
	ctx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, "GET", origin.String()+"/remote/health", nil)
	if err != nil {
		return err
	}
	resp, err := gatewayClient.Do(req)
	if err != nil {
		return errors.New("无法连接渡鸦主机，请检查服务地址和主机状态")
	}
	defer resp.Body.Close()
	var health struct {
		Service    string `json:"service"`
		DesktopAPI int    `json:"desktopApi"`
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&health) != nil ||
		health.Service != "raven-watcher" {
		return errors.New("此地址未提供渡鸦远程服务")
	}
	if health.DesktopAPI != desktopAPI {
		return errors.New("主机与本地界面版本不兼容，请升级主机或使用浏览器访问")
	}
	return nil
}

// scopedSessionName keeps the WebView's persistent HttpOnly sessions isolated by host.
func scopedSessionName(origin *url.URL) string {
	return fmt.Sprintf("%s_%x", sessionName, sha256.Sum256([]byte(origin.String())))
}

// isGatewayPath limits forwarding to Raven's existing remote API namespaces.
func isGatewayPath(path string) bool {
	return strings.HasPrefix(path, "/api/") || strings.HasPrefix(path, "/remote/")
}

// forwardRequest copies only the headers used by Raven's gateway and never follows redirects.
func forwardRequest(ctx context.Context, origin *url.URL, incoming *http.Request) (*http.Response, error) {
	path := incoming.URL.Path
	if !isGatewayPath(path) {
		return nil, errors.New("请求路径不受支持")
	}
	target := *origin
	target.Path, target.RawPath, target.RawQuery = path, incoming.URL.RawPath, incoming.URL.RawQuery
	request, err := http.NewRequestWithContext(ctx, incoming.Method, target.String(), incoming.Body)
	if err != nil {
		return nil, err
	}
	request.ContentLength = incoming.ContentLength
	request.Header.Set("X-Raven-Client", "remote-desktop")
	for _, name := range []string{"Accept", "Content-Type", "Range", "X-Raven-CSRF", "X-Raven-Revision"} {
		if value := incoming.Header.Get(name); value != "" {
			request.Header.Set(name, value)
		}
	}
	if incoming.Method != "GET" && incoming.Method != "HEAD" {
		request.Header.Set("Origin", origin.String())
	}
	if cookie, err := incoming.Cookie(scopedSessionName(origin)); err == nil && sessionToken.MatchString(cookie.Value) {
		request.AddCookie(&http.Cookie{Name: sessionName, Value: cookie.Value})
	}
	return gatewayClient.Do(request)
}

// proxyGateway serves authenticated JSON, downloads and streaming responses inside the local WebView.
func proxyGateway(w http.ResponseWriter, r *http.Request, origin *url.URL) {
	if origin == nil {
		writeError(w, http.StatusServiceUnavailable, "请先配置服务地址")
		return
	}
	if r.Header.Get("Sec-Fetch-Site") == "cross-site" || r.Header.Get("Sec-Fetch-Mode") == "navigate" {
		writeError(w, http.StatusForbidden, "访问来源无效")
		return
	}
	response, err := forwardRequest(r.Context(), origin, r)
	if err != nil {
		writeError(w, http.StatusServiceUnavailable, "无法连接渡鸦主机，请重连后重试")
		return
	}
	defer response.Body.Close()
	if response.StatusCode >= 300 && response.StatusCode <= 399 {
		writeError(w, http.StatusBadGateway, "远程服务返回了意外的重定向")
		return
	}
	for _, name := range []string{"Content-Type", "Content-Disposition", "Content-Range", "Accept-Ranges",
		"Cache-Control", "X-Raven-Revision", "X-Raven-Revisions"} {
		if value := response.Header.Get(name); value != "" {
			w.Header().Set(name, value)
		}
	}
	w.Header().Set("Content-Security-Policy", "default-src 'none'; sandbox")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if r.Method == http.MethodPost && (r.URL.Path == "/remote/login" || r.URL.Path == "/remote/logout") {
		for _, cookie := range response.Cookies() {
			if cookie.Name == sessionName && (sessionToken.MatchString(cookie.Value) || cookie.MaxAge < 0) {
				cookie.Name = scopedSessionName(origin)
				cookie.Domain, cookie.Path, cookie.HttpOnly = "", "/", true
				cookie.Secure, cookie.SameSite = true, http.SameSiteStrictMode
				http.SetCookie(w, cookie)
			}
		}
	}
	w.WriteHeader(response.StatusCode)
	if strings.HasPrefix(response.Header.Get("Content-Type"), "text/event-stream") {
		controller := http.NewResponseController(w)
		buffer := make([]byte, 8192)
		for {
			count, err := response.Body.Read(buffer)
			if count > 0 {
				if _, writeErr := w.Write(buffer[:count]); writeErr != nil {
					return
				}
				_ = controller.Flush()
			}
			if err != nil {
				return
			}
		}
	}
	_, _ = io.Copy(w, response.Body)
}

// writeError preserves the response shape consumed by the Vue gateway client.
func writeError(w http.ResponseWriter, status int, detail string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{"detail": detail})
}
