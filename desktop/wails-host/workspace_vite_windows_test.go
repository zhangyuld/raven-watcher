package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

// TestWorkspaceViteAssets verifies the dev asset path without weakening native API handling.
func TestWorkspaceViteAssets(t *testing.T) {
	frontend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, request *http.Request) {
		switch request.URL.Path {
		case "/":
			_, _ = io.WriteString(w, `<!doctype html><head><script type="module" src="/@vite/client"></script><title>Test</title></head>`)
		case "/src/main.ts":
			_, _ = io.WriteString(w, "live source")
		default:
			t.Errorf("unexpected request forwarded to Vite: %s", request.URL.Path)
			http.NotFound(w, request)
		}
	}))
	defer frontend.Close()
	target, err := url.Parse(frontend.URL)
	if err != nil {
		t.Fatal(err)
	}
	saved := workspaceVitePort
	defer func() { workspaceVitePort = saved }()
	workspaceVitePort = target.Port()
	t.Setenv("RAVEN_WAILS_VITE_PORT", workspaceVitePort)
	host := &Host{directory: t.TempDir(), resources: t.TempDir()}
	handler := host.serve(http.HandlerFunc(func(w http.ResponseWriter, request *http.Request) {
		_, _ = io.WriteString(w, "Wails "+request.URL.Path)
	}))
	get := func(route string) *httptest.ResponseRecorder {
		t.Helper()
		result := httptest.NewRecorder()
		handler.ServeHTTP(result, httptest.NewRequest(http.MethodGet, route, nil))
		return result
	}
	workspace := get("/workspace")
	if document := workspace.Body.String(); workspace.Code != http.StatusOK ||
		!strings.Contains(document, `/workspace.js`) ||
		!strings.Contains(document, `/@vite/client`) || workspace.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("dev document did not include Vite and the Wails bridge: %s", document)
	}
	if source := get("/src/main.ts"); source.Body.String() != "live source" {
		t.Fatalf("dev source was not proxied to Vite: %s", source.Body.String())
	}
	if startup := get("/"); startup.Body.String() != "Wails /" {
		t.Fatalf("initialization page did not stay on Wails: %s", startup.Body.String())
	}
	if result := get("/api/settings"); result.Code != http.StatusUnauthorized {
		t.Fatalf("native API authorization changed: %d", result.Code)
	}
	t.Setenv("RAVEN_WAILS_VITE_PORT", "")
	if workspaceVite() != nil {
		t.Fatal("the built executable enabled Vite without its development launcher")
	}
}
