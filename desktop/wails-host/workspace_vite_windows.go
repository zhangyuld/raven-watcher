package main

import (
	"bytes"
	"io"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strconv"
	"strings"
)

// workspaceVitePort is set at link time by the local host development command only.
var workspaceVitePort string

// workspaceViteRoute keeps IPC, the initialization page and business APIs on Wails.
func workspaceViteRoute(request *http.Request) bool {
	if request.Method != http.MethodGet && request.Method != http.MethodHead {
		return false
	}
	route := request.URL.Path
	return route == "/workspace" || strings.HasPrefix(route, "/@vite/") ||
		strings.HasPrefix(route, "/@id/") || strings.HasPrefix(route, "/@fs/") ||
		strings.HasPrefix(route, "/src/") || strings.HasPrefix(route, "/node_modules/") ||
		strings.HasPrefix(route, "/assets/") || route == "/__vite_ping"
}

// workspaceVite proxies development assets on the window's existing origin.
func workspaceVite() http.Handler {
	if workspaceVitePort == "" || os.Getenv("RAVEN_WAILS_VITE_PORT") != workspaceVitePort {
		return nil
	}
	target := &url.URL{Scheme: "http", Host: net.JoinHostPort("127.0.0.1", workspaceVitePort)}
	proxy := &httputil.ReverseProxy{
		Transport: localBackendClient.Transport,
		Rewrite: func(request *httputil.ProxyRequest) {
			request.SetURL(target)
			if request.In.URL.Path == "/workspace" {
				request.Out.URL.Path, request.Out.URL.RawPath = "/", ""
				request.Out.Header.Del("Accept-Encoding")
				request.Out.Header.Del("If-None-Match")
				request.Out.Header.Del("If-Modified-Since")
			}
		},
		ModifyResponse: func(response *http.Response) error {
			if response.Request.URL.Path != "/" || response.Request.Method != http.MethodGet || response.StatusCode != http.StatusOK {
				return nil
			}
			raw, err := io.ReadAll(response.Body)
			response.Body.Close()
			if err != nil {
				return err
			}
			index := injectWorkspaceBridge(raw)
			response.Body = io.NopCloser(bytes.NewReader(index))
			response.ContentLength = int64(len(index))
			response.Header.Set("Content-Length", strconv.Itoa(len(index)))
			response.Header.Set("Cache-Control", "no-store")
			response.Header.Del("ETag")
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) {
			http.Error(w, "Vite 开发服务不可用，请重新启动 npm run dev", http.StatusBadGateway)
		},
	}
	return proxy
}
