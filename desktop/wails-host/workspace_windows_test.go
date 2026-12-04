package main

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestLocalWorkspaceChat(t *testing.T) {
	python, resources := testHostRuntime(t)
	ctx, cancel := context.WithTimeout(context.Background(), 70*time.Second)
	defer cancel()
	directory := t.TempDir()
	notices := make(chan taskNotice, 8)
	backend, err := startBackend(ctx, resources, directory, directory, "legacy", python, notices)
	if err != nil {
		t.Fatal(err)
	}
	defer backend.stop()
	host := &Host{ctx: ctx, directory: directory, resources: resources, python: python, process: backend}
	defer host.stopSecondary()
	call := func(method, path, body, token string, code int) []byte {
		t.Helper()
		request := httptest.NewRequest(method, "/api"+path, strings.NewReader(body))
		if body != "" {
			request.Header.Set("Content-Type", "application/json")
		}
		if token != "" {
			request.Header.Set("Authorization", "Bearer "+token)
		}
		result := httptest.NewRecorder()
		host.proxyWorkspace(result, request)
		if result.Code != code {
			t.Fatalf("%s %s returned %d: %s", method, path, result.Code, result.Body.String())
		}
		return result.Body.Bytes()
	}
	call(http.MethodGet, "/settings", "", "", http.StatusUnauthorized)
	state, err := host.AccountState()
	if err != nil || !state.Setup || state.Account != nil {
		t.Fatalf("unexpected initial account state: %+v, %v", state, err)
	}
	login, err := host.AccountLogin(AccountLogin{Username: ownerName, Password: "test-only"})
	if err != nil || !login.Account.Admin {
		t.Fatalf("owner enrollment: %+v, %v", login, err)
	}
	runtime, err := host.GetRuntime()
	if err != nil || runtime.Token == "" || runtime.Token == backend.token {
		t.Fatalf("renderer token was missing or not isolated: %v", err)
	}
	call(http.MethodGet, "/settings", "", backend.token, http.StatusUnauthorized)
	call(http.MethodGet, "/session/credentials", "", runtime.Token, http.StatusForbidden)
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer wails-fixture" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		var input struct {
			Model  string `json:"model"`
			Stream bool   `json:"stream"`
		}
		if json.NewDecoder(r.Body).Decode(&input) != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if r.URL.Path == "/v1/responses" {
			if input.Model != "responses-fixture" {
				w.WriteHeader(http.StatusNotFound)
				return
			}
			w.Header().Set("Content-Type", "text/event-stream")
			_, _ = io.WriteString(w, "data: {\"type\":\"response.completed\",\"response\":{\"output\":[{\"type\":\"message\",\"content\":[{\"type\":\"output_text\",\"text\":\"OK\"}]}]}}\n\n")
			return
		}
		if !input.Stream {
			_, _ = io.WriteString(w, `{"choices":[{"message":{"content":"OK"}}]}`)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = io.WriteString(w, "data: {\"choices\":[{\"delta\":{\"content\":\"Wails host reply\"},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n\n")
	}))
	defer fake.Close()
	if _, err := host.SaveConnection(ConnectionInput{
		Connection: map[string]any{"id": "default", "name": "Wails fixture", "base_url": fake.URL + "/v1", "model": "fixture", "timeout": 20},
		APIKey:     "wails-fixture",
	}); err != nil {
		t.Fatal(err)
	}
	status, err := host.CredentialStatus("default")
	if err != nil || !status.HasKey {
		t.Fatalf("key not available: %+v, %v", status, err)
	}
	call(http.MethodPost, "/connections/default/activate", "", runtime.Token, http.StatusOK)
	var conversation, run struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(call(http.MethodPost, "/conversations", `{"title":"Wails fixture"}`, runtime.Token, http.StatusOK), &conversation); err != nil || conversation.ID == "" {
		t.Fatal("conversation not created")
	}
	payload, _ := json.Marshal(map[string]any{"conversation_id": conversation.ID, "text": "Reply once", "skill_ids": []string{}, "tool_names": []string{}})
	if err := json.Unmarshal(call(http.MethodPost, "/runs", string(payload), runtime.Token, http.StatusOK), &run); err != nil || run.ID == "" {
		t.Fatal("run not created")
	}
	result := call(http.MethodGet, "/runs/"+run.ID+"/events", "", runtime.Token, http.StatusOK)
	if !strings.Contains(string(result), "Wails host reply") {
		t.Fatalf("missing model reply: %s", result)
	}
	select {
	case notice := <-notices:
		if notice.account != "legacy" || notice.Conversation != conversation.ID || notice.Status != "completed" || notice.message() == "" {
			t.Fatalf("unexpected desktop task notice: %+v", notice)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("Python did not publish its completed task notification")
	}
	member, err := host.AccountCreate(AccountCreateInput{Username: "fixture_user", Password: "member1", Name: "Fixture"})
	if err != nil || member.Admin || !member.ModerationEnabled {
		t.Fatalf("could not create a separate account: %+v, %v", member, err)
	}
	host.remote = newRemoteListener(host)
	defer host.remote.close()
	socket, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := socket.Addr().(*net.TCPAddr).Port
	_ = socket.Close()
	listener, err := host.ConfigureRemote(RemoteAccessInput{Enabled: true, Port: port})
	if err != nil || !listener.Running {
		t.Fatalf("could not enable the loopback listener: %+v, %v", listener, err)
	}
	client := &http.Client{Timeout: 3 * time.Second}
	probe, err := client.Get(listener.URL + "/remote/health")
	if err != nil {
		t.Fatal(err)
	}
	_ = probe.Body.Close()
	if probe.StatusCode != http.StatusOK {
		t.Fatalf("loopback health probe returned %d", probe.StatusCode)
	}
	gateway := host.remote.gateway
	remote := func(method, route, body, csrf, revision string, cookie *http.Cookie, expected int) *httptest.ResponseRecorder {
		t.Helper()
		request := httptest.NewRequest(method, route, strings.NewReader(body))
		request.Header.Set("Content-Type", "application/json")
		request.Header.Set("X-Raven-CSRF", csrf)
		request.Header.Set("X-Raven-Revision", revision)
		request.Header.Set("X-Raven-Client", "remote-desktop")
		if cookie != nil {
			request.AddCookie(cookie)
		}
		result := httptest.NewRecorder()
		gateway.ServeHTTP(result, request)
		if result.Code != expected {
			t.Fatalf("remote %s %s returned %d: %s", method, route, result.Code, result.Body)
		}
		return result
	}
	const noticePath = "/remote/task-notices?wait=0"
	remote(http.MethodGet, noticePath, "", "", "", nil, http.StatusUnauthorized)
	const ownerLogin = `{"username":"ravenAdmin","password":"test-only"}`
	desktopCookie := remote(http.MethodPost, "/remote/login", ownerLogin, "", "", nil, http.StatusOK).Result().Cookies()[0]
	const artifactID = "011899f1c6b441b3a4376e054bb2e653"
	artifactDir := filepath.Join(directory, "tools", "artifacts")
	if err := os.MkdirAll(artifactDir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(artifactDir, artifactID), []byte("12345"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(artifactDir, artifactID+".json"), []byte(`{"name":"fixture.png"}`), 0600); err != nil {
		t.Fatal(err)
	}
	for _, proxy := range []struct {
		name  string
		serve http.HandlerFunc
	}{
		{"desktop", host.proxyWorkspace},
		{"remote", gateway.ServeHTTP},
	} {
		for _, sample := range []struct {
			rangeHeader string
			status      int
			body        string
		}{
			{"", http.StatusOK, "12345"},
			{"bytes=0-1", http.StatusPartialContent, "12"},
		} {
			request := httptest.NewRequest(http.MethodGet, "/api/tool-artifacts/"+artifactID, nil)
			request.Header.Set("Authorization", "Bearer "+runtime.Token)
			request.AddCookie(desktopCookie)
			if sample.rangeHeader != "" {
				request.Header.Set("Range", sample.rangeHeader)
			}
			result := httptest.NewRecorder()
			proxy.serve(result, request)
			if result.Code != sample.status || result.Body.String() != sample.body {
				t.Fatalf("%s artifact Range %q returned %d: %s", proxy.name, sample.rangeHeader, result.Code, result.Body)
			}
		}
	}
	otherDesktop := remote(http.MethodPost, "/remote/login", ownerLogin, "", "", nil, http.StatusOK).Result().Cookies()[0]
	var desktopRuntime struct {
		CSRF string `json:"csrf"`
	}
	if err := json.Unmarshal(remote(http.MethodGet, "/remote/session", "", "", "", desktopCookie, http.StatusOK).Body.Bytes(), &desktopRuntime); err != nil {
		t.Fatal(err)
	}
	t.Run("RemoteModelVerification", func(t *testing.T) {
		for _, sample := range []struct {
			model, mode, key, detail string
			status                   int
		}{
			{"responses-fixture", "responses", "", "验证成功", http.StatusOK},
			{"fixture", "responses", "", "Responses 不受支持（HTTP 404）", http.StatusBadRequest},
			{"fixture", "chat_completions", "", "Chat Completions 验证成功", http.StatusOK},
			{"fixture", "responses", "invalid", "密钥无效或已失效", http.StatusBadRequest},
		} {
			body, err := json.Marshal(map[string]any{"command": "testConnection", "params": map[string]any{
				"connection": map[string]any{"id": "default", "name": "Wails fixture", "base_url": fake.URL + "/v1",
					"model": sample.model, "model_mode": sample.mode, "timeout": 20},
				"apiKey": sample.key,
			}})
			if err != nil {
				t.Fatal(err)
			}
			response := remote(http.MethodPost, "/remote/rpc", string(body), desktopRuntime.CSRF, "", desktopCookie, sample.status)
			if !strings.Contains(response.Body.String(), sample.detail) {
				t.Fatalf("%s %s returned %s", sample.model, sample.mode, response.Body)
			}
		}
	})
	var desktopRun struct {
		ID string `json:"id"`
	}
	remoteRun := remote(http.MethodPost, "/api/runs", string(payload), desktopRuntime.CSRF, "", desktopCookie, http.StatusOK)
	if err := json.Unmarshal(remoteRun.Body.Bytes(), &desktopRun); err != nil || desktopRun.ID == "" {
		t.Fatal("could not start remote fixture run", err)
	}
	remote(http.MethodGet, "/api/runs/"+desktopRun.ID+"/observe", "", "", "", desktopCookie, http.StatusOK)
	select {
	case notice := <-notices:
		if notice.Run != desktopRun.ID || notice.Recipient == "host" || notice.Status != "completed" {
			t.Fatalf("unexpected remote completion event: %+v", notice)
		}
		gateway.notices.publish(notice)
		gateway.notices.publish(notice)
	case <-time.After(5 * time.Second):
		t.Fatal("Python did not publish its remote completion event")
	}
	readNotices := func(path string, cookie *http.Cookie) remoteNoticePage {
		t.Helper()
		response := remote(http.MethodGet, path, "", "", "", cookie, http.StatusOK)
		var page remoteNoticePage
		if err := json.Unmarshal(response.Body.Bytes(), &page); err != nil || page.Events == nil {
			t.Fatalf("unexpected notice response: %s", response.Body.String())
		}
		return page
	}
	page := readNotices(noticePath, desktopCookie)
	if len(page.Events) != 1 || page.Events[0].Run != desktopRun.ID || page.Events[0].Conversation != conversation.ID ||
		page.Recipient == remoteSessionHash(desktopCookie.Value) {
		t.Fatalf("remote notice was lost, duplicated, or not scoped: %+v", page)
	}
	if other := readNotices(noticePath, otherDesktop); len(other.Events) != 0 || other.Recipient == page.Recipient {
		t.Fatal("another session could read the remote notice")
	}
	if next := readNotices(noticePath+"&after="+page.Events[0].Cursor, desktopCookie); len(next.Events) != 0 {
		t.Fatal("the cursor replayed an already delivered notice")
	}
	remote(http.MethodPost, "/remote/logout", "{}", desktopRuntime.CSRF, "", desktopCookie, http.StatusOK)
	remote(http.MethodGet, noticePath, "", "", "", desktopCookie, http.StatusUnauthorized)
	remote(http.MethodGet, "/remote/health", "", "", "", nil, http.StatusOK)
	response := remote(http.MethodPost, "/remote/login", `{"username":"fixture_user","password":"member1"}`, "", "", nil, http.StatusOK)
	cookie := response.Result().Cookies()[0]
	remoteSession := remote(http.MethodGet, "/remote/session", "", "", "", cookie, http.StatusOK)
	var remoteState struct {
		Account PublicAccount `json:"account"`
		CSRF    string        `json:"csrf"`
	}
	if err := json.Unmarshal(remoteSession.Body.Bytes(), &remoteState); err != nil || remoteState.Account.ID != member.ID || remoteState.CSRF == "" {
		t.Fatalf("unexpected remote session: %+v, %v", remoteState.Account, err)
	}
	remoteChats := remote(http.MethodGet, "/api/conversations", "", "", "", cookie, http.StatusOK)
	if strings.Contains(remoteChats.Body.String(), conversation.ID) || host.secondary[member.ID] == nil {
		t.Fatal("remote did not use an isolated member service")
	}
	remoteSettings := remote(http.MethodGet, "/api/settings", "", "", "", cookie, http.StatusOK)
	var revisions map[string]string
	if err := json.Unmarshal([]byte(remoteSettings.Header().Get("X-Raven-Revisions")), &revisions); err != nil || revisions["theme"] == "" {
		t.Fatal("remote settings response omitted revision headers", err)
	}
	remote(http.MethodPut, "/api/settings/theme", `{"theme":"dark"}`, remoteState.CSRF, "stale", cookie, http.StatusConflict)
	updatedTheme := remote(http.MethodPut, "/api/settings/theme", `{"theme":"dark"}`, remoteState.CSRF, revisions["theme"], cookie, http.StatusOK)
	if revision := updatedTheme.Header().Get("X-Raven-Revision"); revision == "" || revision == revisions["theme"] {
		t.Fatal("successful settings write did not publish its new revision")
	}
	remoteMemory := remote(http.MethodPut, "/api/settings", `{"normalize_input":true,"tools_enabled":false,"cross_session_memory_enabled":false}`, remoteState.CSRF, revisions["general"], cookie, http.StatusOK)
	if revision := remoteMemory.Header().Get("X-Raven-Revision"); revision == "" || revision == revisions["general"] {
		t.Fatal("changing account memory did not advance the general settings revision")
	}
	if ownerSettings := call(http.MethodGet, "/settings", "", runtime.Token, http.StatusOK); !strings.Contains(string(ownerSettings), `"cross_session_memory_enabled":null`) {
		t.Fatal("remote account changed another account's memory setting")
	}
	if session, _, err := host.authorizedRuntime(); err != nil || !session.account.Admin {
		t.Fatal("remote login changed the local account", err)
	}
	credential := remote(http.MethodPost, "/remote/rpc", `{"command":"credentialStatus","params":{"connectionId":"default"}}`, remoteState.CSRF, "", cookie, http.StatusOK)
	if !strings.Contains(credential.Body.String(), `"has_key":false`) {
		t.Fatal("remote member could see another account's credential status")
	}
	remote(http.MethodPost, "/remote/rpc", `{"command":"getCredentials","params":{}}`, remoteState.CSRF, "", cookie, http.StatusForbidden)
	enabled := false
	if updated, err := host.AccountModeration(AccountModerationInput{ID: member.ID, Enabled: &enabled}); err != nil || updated.ModerationEnabled {
		t.Fatalf("could not change moderation: %+v, %v", updated, err)
	}
	other, err := host.AccountLogin(AccountLogin{Username: member.Username, Password: "member1"})
	if err != nil || other.Account.ID != member.ID || other.Account.ModerationEnabled {
		t.Fatalf("could not switch account: %+v, %v", other, err)
	}
	second, err := host.GetRuntime()
	if err != nil || second.Token == runtime.Token || host.secondary[member.ID].port == backend.port {
		t.Fatalf("the second account did not get an isolated service: %v", err)
	}
	call(http.MethodGet, "/settings", "", runtime.Token, http.StatusUnauthorized)
	if nativeSettings := call(http.MethodGet, "/settings", "", second.Token, http.StatusOK); !strings.Contains(string(nativeSettings), `"cross_session_memory_enabled":false`) {
		t.Fatal("native client did not read the same account's remote memory setting")
	}
	call(http.MethodPut, "/settings", `{"normalize_input":true,"tools_enabled":false,"cross_session_memory_enabled":true}`, second.Token, http.StatusOK)
	if remoteSettings := remote(http.MethodGet, "/api/settings", "", "", "", cookie, http.StatusOK); !strings.Contains(remoteSettings.Body.String(), `"cross_session_memory_enabled":true`) {
		t.Fatal("remote client did not read the memory setting saved by the native client")
	}
	call(http.MethodGet, "/conversations/"+conversation.ID, "", second.Token, http.StatusNotFound)
	status, err = host.CredentialStatus("default")
	if err != nil || status.HasKey {
		t.Fatalf("a model key leaked across accounts: %+v, %v", status, err)
	}
	if _, err := host.SaveConnection(ConnectionInput{
		Connection: map[string]any{"id": "default", "name": "Separate member", "base_url": fake.URL + "/v1", "model": "fixture", "timeout": 20},
		APIKey:     "member-model-key",
	}); err != nil {
		t.Fatal("could not save the member's independent key", err)
	}
	if _, err := host.AccountCreate(AccountCreateInput{Username: "unauthorized", Password: "member2"}); err == nil {
		t.Fatal("a member could create an account")
	}
	if _, err := host.AccountUpdate(AccountUpdateInput{Name: "Updated fixture", CurrentPassword: "member1", Password: "member2"}); err != nil {
		t.Fatal("could not update member password:", err)
	}
	remote(http.MethodGet, "/remote/session", "", "", "", cookie, http.StatusUnauthorized)
	call(http.MethodGet, "/settings", "", second.Token, http.StatusUnauthorized)
	host.AccountLogout()
	call(http.MethodGet, "/settings", "", runtime.Token, http.StatusUnauthorized)
	if _, err := host.AccountLogin(AccountLogin{Username: ownerName, Password: "incorrect"}); err == nil {
		t.Fatal("incorrect password was accepted")
	}
	if _, err := host.AccountLogin(AccountLogin{Username: ownerName, Password: "test-only"}); err != nil {
		t.Fatal("owner could not log back in:", err)
	}
	ownersRuntime, err := host.GetRuntime()
	if err != nil {
		t.Fatal(err)
	}
	workers := []*backendProcess{backend, host.secondary[member.ID]}
	if err := reserveSiteWorkers(ctx, workers); err != nil {
		t.Fatal("could not pause the idle account workers", err)
	}
	call(http.MethodPost, "/conversations", `{"title":"blocked during migration"}`, ownersRuntime.Token, http.StatusServiceUnavailable)
	for _, worker := range workers {
		if _, err := backendJSON(ctx, worker, http.MethodDelete, "/diagnostics/restart", nil); err != nil {
			t.Fatal("could not release the account worker reservation", err)
		}
	}
	t.Run("restoreSite", func(t *testing.T) {
		const password = "migration-fixture-only"
		encoded, err := host.buildSiteArchive(ctx, python, t.TempDir(), password)
		if err != nil {
			t.Fatal(err)
		}
		archive, err := openSiteArchive(encoded, password)
		if err != nil || len(archive.Registry.Accounts) != 2 || archive.Workspaces["legacy"].Credentials["default"] != "wails-fixture" ||
			len(archive.Workspaces[member.ID].Zip) == 0 || archive.Workspaces[member.ID].Credentials["default"] != "member-model-key" {
			t.Fatal("site archive did not preserve the two distinct workspaces", err)
		}
		target := &Host{ctx: ctx, resources: resources, directory: t.TempDir()}
		id, err := randomHex(16)
		if err != nil {
			t.Fatal(err)
		}
		if err := target.stageWholeSite(ctx, python, t.TempDir(), id, archive); err != nil {
			t.Fatal(err)
		}
		if _, err := installSite(target.directory, id, func() error {
			restored, err := readAccounts(target.directory)
			if err != nil {
				return err
			}
			if restored.Binding == archive.Registry.Binding || len(restored.Accounts) != 2 {
				t.Error("restore did not rotate the binding and retain both accounts")
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
		restored, err := startBackend(ctx, resources, target.directory, target.directory, "legacy", python, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer restored.stop()
		restoreConnectionKeys(ctx, restored)
		status, err := credentialStatusFor(ctx, restored, "default")
		if err != nil || !status.HasKey {
			t.Fatal("target worker could not unlock the imported model key", err)
		}
		if _, err := os.Stat(filepath.Join(target.directory, "accounts", member.ID, siteDatabase)); err != nil {
			t.Fatal("secondary account database missing", err)
		}
	})
	erased := false
	archived, err := host.AccountDelete(AccountDeleteInput{ID: member.ID, EraseData: &erased})
	if err != nil || archived.Archive == nil || archived.CleanupFailed {
		t.Fatalf("could not archive the member's workspace: %+v, %v", archived, err)
	}
	if _, err := os.Stat(*archived.Archive); err != nil {
		t.Fatal("account files were not archived:", err)
	}
	if _, err := host.AccountLogin(AccountLogin{Username: member.Username, Password: "member2"}); err == nil {
		t.Fatal("a removed identity could still log in")
	}
	if status, err := host.ConfigureRemote(RemoteAccessInput{Enabled: false, Port: port}); err != nil || status.Running {
		t.Fatalf("could not disable the loopback listener: %+v, %v", status, err)
	}
}
