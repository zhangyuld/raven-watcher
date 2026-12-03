package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

// TestProbeGateway requires the Raven service marker and the current desktop API.
func TestProbeGateway(t *testing.T) {
	for _, fixture := range []struct {
		name string
		body string
		ok   bool
	}{
		{"compatible", `{"service":"raven-watcher","desktopApi":1}`, true},
		{"legacy", `{"service":"raven-watcher"}`, false},
		{"other service", `{"service":"other","desktopApi":1}`, false},
	} {
		t.Run(fixture.name, func(t *testing.T) {
			server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Path != "/remote/health" || r.Header.Get("Cookie") != "" {
					t.Error("invalid gateway probe")
				}
				_, _ = io.WriteString(w, fixture.body)
			}))
			defer server.Close()
			previousClient := gatewayClient
			gatewayClient = server.Client()
			t.Cleanup(func() { gatewayClient = previousClient })
			origin, _ := url.Parse(server.URL)
			if err := probeGateway(context.Background(), origin); (err == nil) != fixture.ok {
				t.Errorf("probe returned %v, success expected: %v", err, fixture.ok)
			}
		})
	}
}

// TestParseOrigin covers accepted server addresses and rejects non-root origins.
func TestParseOrigin(t *testing.T) {
	for _, input := range []string{"example.test", " https://EXAMPLE.test/ "} {
		origin, err := parseOrigin(input)
		if err != nil || origin.String() != "https://example.test" {
			t.Fatalf("parseOrigin(%q) = %v, %v", input, origin, err)
		}
	}
	for _, input := range []string{"http://example.test", "https://alice@example.test", "https://example.test/chat", "https://example.test/?x=1", "https://example.test/#"} {
		if _, err := parseOrigin(input); err == nil {
			t.Fatalf("accepted invalid origin: %q", input)
		}
	}
}

// TestProxyGateway checks cookie isolation, upload headers and redirect rejection.
func TestProxyGateway(t *testing.T) {
	token := strings.Repeat("a", 64)
	staleToken := strings.Repeat("b", 64)
	var upstream *httptest.Server
	upstream = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/remote/login":
			if r.Header.Get("Origin") != upstream.URL || r.Header.Get("X-Raven-Client") != "remote-desktop" {
				t.Error("missing gateway request identity")
			}
			http.SetCookie(w, &http.Cookie{Name: sessionName, Value: token, Path: "/", MaxAge: 86400})
			http.SetCookie(w, &http.Cookie{Name: "unrelated", Value: "session", Path: "/"})
			_, _ = io.WriteString(w, `{"authenticated":true}`)
		case "/api/upload":
			cookie, err := r.Cookie(sessionName)
			if err != nil || cookie.Value != token || len(r.Cookies()) != 1 {
				t.Error("wrong session forwarded")
			}
			body, _ := io.ReadAll(r.Body)
			if string(body) != "file bytes" || r.Header.Get("Content-Type") != "multipart/form-data; boundary=local" || r.Header.Get("X-Raven-CSRF") != "expected" {
				t.Error("request body or upload headers changed")
			}
			w.WriteHeader(http.StatusAccepted)
		case "/api/redirect":
			http.Redirect(w, r, "/unexpected", http.StatusTemporaryRedirect)
		default:
			t.Error("followed an upstream redirect")
		}
	}))
	defer upstream.Close()
	previousClient := gatewayClient
	gatewayClient = upstream.Client()
	gatewayClient.CheckRedirect = previousClient.CheckRedirect
	t.Cleanup(func() { gatewayClient = previousClient })
	origin, _ := url.Parse(upstream.URL)
	login := httptest.NewRequest(http.MethodPost, "/remote/login", strings.NewReader("{}"))
	w := httptest.NewRecorder()
	proxyGateway(w, login, origin)
	cookies := w.Result().Cookies()
	if len(cookies) != 1 || cookies[0].Name != scopedSessionName(origin) || cookies[0].Value != token ||
		!cookies[0].HttpOnly || !cookies[0].Secure || cookies[0].SameSite != http.SameSiteStrictMode {
		t.Fatalf("unexpected local session cookie: %v", cookies)
	}
	other, _ := url.Parse("https://other.example.test")
	upload := httptest.NewRequest(http.MethodPost, "/api/upload", strings.NewReader("file bytes"))
	upload.Header.Set("X-Raven-CSRF", "expected")
	upload.Header.Set("Content-Type", "multipart/form-data; boundary=local")
	upload.AddCookie(&http.Cookie{Name: sessionName, Value: staleToken})
	upload.AddCookie(&http.Cookie{Name: scopedSessionName(other), Value: staleToken})
	upload.AddCookie(cookies[0])
	w = httptest.NewRecorder()
	proxyGateway(w, upload, origin)
	if w.Code != http.StatusAccepted {
		t.Errorf("upload status = %d", w.Code)
	}
	w = httptest.NewRecorder()
	proxyGateway(w, httptest.NewRequest(http.MethodGet, "/api/redirect", nil), origin)
	if w.Code != http.StatusBadGateway {
		t.Errorf("redirect status = %d", w.Code)
	}
}
