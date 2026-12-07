package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

// TestRemoteAuth covers the existing browser contract and account-bound session lifecycle.
func TestRemoteAuth(t *testing.T) {
	host := &Host{directory: t.TempDir()}
	owner := persistedAccount{ID: "legacy", Username: ownerName, Name: "Owner", Admin: true}
	if err := owner.setPassword("fixture123"); err != nil {
		t.Fatal(err)
	}
	registry := accountRegistry{Version: 1, Binding: strings.Repeat("a", 64), Accounts: []persistedAccount{owner}}
	if err := saveAccounts(host.directory, registry); err != nil {
		t.Fatal(err)
	}
	auth := newRemoteAuth(host)
	now := time.Now().Truncate(time.Millisecond)
	auth.sessions.now = func() time.Time { return now }
	call := func(method, path, body, origin, csrf string, cookie *http.Cookie, want int) *httptest.ResponseRecorder {
		t.Helper()
		request := httptest.NewRequest(method, "http://example.test"+path, strings.NewReader(body))
		request.Header.Set("Origin", origin)
		request.Header.Set("X-Forwarded-Proto", "https")
		request.Header.Set("X-Raven-CSRF", csrf)
		if cookie != nil {
			request.AddCookie(cookie)
		}
		result := httptest.NewRecorder()
		auth.serve(result, request, func(w http.ResponseWriter, r *http.Request, identity remoteIdentity) {
			if identity.account.ID != owner.ID {
				t.Errorf("unexpected account passed to the gateway: %s", identity.account.ID)
			}
			w.WriteHeader(http.StatusNoContent)
		})
		if result.Code != want {
			t.Fatalf("%s %s returned %d, expected %d: %s", method, path, result.Code, want, result.Body)
		}
		return result
	}
	const loginPath = "/remote/login"
	const sessionPath = "/remote/session"
	const login = `{"username":"ravenAdmin","password":"fixture123"}`
	const origin = "https://example.test"
	call(http.MethodGet, sessionPath, "", origin, "", nil, http.StatusUnauthorized)
	call(http.MethodPost, loginPath, login, "https://other.test", "", nil, http.StatusForbidden)
	for range 8 {
		call(http.MethodPost, loginPath, `{"username":"ravenAdmin","password":"incorrect"}`, origin, "", nil, http.StatusUnauthorized)
	}
	call(http.MethodPost, loginPath, login, origin, "", nil, http.StatusTooManyRequests)
	now = now.Add(remoteRetryWindow)
	result := call(http.MethodPost, loginPath, login, origin, "", nil, http.StatusOK)
	cookies := result.Result().Cookies()
	if len(cookies) != 1 || cookies[0].Name != remoteCookie || !cookies[0].HttpOnly || !cookies[0].Secure ||
		cookies[0].SameSite != http.SameSiteStrictMode || cookies[0].MaxAge != 86400 {
		t.Fatalf("unexpected session cookies: %v", cookies)
	}
	cookie := cookies[0]
	raw, err := os.ReadFile(auth.sessions.path)
	if err != nil || strings.Contains(string(raw), cookie.Value) {
		t.Fatal("session file was unavailable or contained a usable cookie", err)
	}
	auth = newRemoteAuth(host)
	auth.sessions.now = func() time.Time { return now }
	record, ok := auth.sessions.lookup(registry, cookie.Value)
	if !ok {
		t.Fatal("cookie could not be restored after restart")
	}
	call(http.MethodGet, sessionPath, "", origin, "", cookie, http.StatusOK)
	call(http.MethodPost, "/api/conversations", "", origin, "invalid", cookie, http.StatusForbidden)
	call(http.MethodPost, "/api/conversations", "", origin, record.CSRF, cookie, http.StatusNoContent)
	call(http.MethodGet, "/api/session/credentials", "", origin, "", cookie, http.StatusForbidden)
	call(http.MethodGet, "/api/conversations/%2e%2e/messages", "", origin, "", cookie, http.StatusForbidden)
	result = call(http.MethodPost, "/remote/logout", "", origin, record.CSRF, cookie, http.StatusOK)
	if cleared := result.Result().Cookies(); len(cleared) != 1 || cleared[0].MaxAge >= 0 {
		t.Fatalf("logout did not clear its cookie: %v", cleared)
	}
	call(http.MethodGet, sessionPath, "", origin, "", cookie, http.StatusUnauthorized)

	cookie = call(http.MethodPost, loginPath, login, origin, "", nil, http.StatusOK).Result().Cookies()[0]
	now = now.Add(remoteSessionLifetime - time.Millisecond)
	call(http.MethodGet, sessionPath, "", origin, "", cookie, http.StatusOK)
	now = now.Add(time.Millisecond)
	call(http.MethodGet, sessionPath, "", origin, "", cookie, http.StatusUnauthorized)

	cookie = call(http.MethodPost, loginPath, login, origin, "", nil, http.StatusOK).Result().Cookies()[0]
	if err := owner.setPassword("fixture456"); err != nil {
		t.Fatal(err)
	}
	registry.Accounts[0] = owner
	if err := saveAccounts(host.directory, registry); err != nil {
		t.Fatal(err)
	}
	call(http.MethodGet, sessionPath, "", origin, "", cookie, http.StatusUnauthorized)
}

// TestRemoteRoutePermissions keeps direct credential routes private and admin approval narrow.
func TestRemoteRoutePermissions(t *testing.T) {
	for _, fixture := range []struct {
		method, path          string
		desktop, admin, allow bool
	}{
		{"GET", "/conversations/archived", false, false, true},
		{"GET", "/messages/reply/model-inputs", true, false, true},
		{"GET", "/messages/reply/model-inputs", false, false, false},
		{"POST", "/messages/reply/model-inputs", true, true, false},
		{"GET", "/knowledge/libraries/user/documents", false, true, false},
		{"GET", "/knowledge/libraries/user/documents", true, false, true},
		{"GET", "/cognition/graph", false, false, true},
		{"POST", "/runs/run/tool-confirmation/tool/skip", false, false, true},
		{"POST", "/runs/run/command-approval/request", true, false, false},
		{"POST", "/runs/run/command-approval/request", false, true, true},
		{"PUT", "/connections/default", true, true, false},
		{"GET", "/session/credentials", true, true, false},
		{"GET", "/conversations/%2f/messages", true, true, false},
	} {
		if got := remoteRouteAllowed(fixture.method, fixture.path, fixture.desktop, fixture.admin); got != fixture.allow {
			t.Errorf("%s %s: got %v, expected %v", fixture.method, fixture.path, got, fixture.allow)
		}
	}
}
