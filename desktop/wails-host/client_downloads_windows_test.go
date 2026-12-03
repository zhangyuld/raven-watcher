package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
)

// TestClientDownloadPublication checks the native authority boundary and the public snapshot lifecycle.
func TestClientDownloadPublication(t *testing.T) {
	host := &Host{directory: t.TempDir(), process: &backendProcess{exit: make(chan struct{})}}
	owner := persistedAccount{ID: "legacy", Username: ownerName, Name: "Owner", Admin: true}
	if err := owner.setPassword("fixture123"); err != nil {
		t.Fatal(err)
	}
	if err := saveAccounts(host.directory, accountRegistry{Version: 1, Binding: strings.Repeat("a", 64), Accounts: []persistedAccount{owner}}); err != nil {
		t.Fatal(err)
	}
	if _, err := host.ReadClientDownloads(); err == nil {
		t.Fatal("anonymous native management accepted")
	}
	host.session = &localSession{account: accountPublic(owner), revision: owner.Revision, token: "native-test"}
	gateway := newRemoteGateway(host)
	request := func(method, route, byteRange string, want int) *httptest.ResponseRecorder {
		t.Helper()
		input := httptest.NewRequest(method, route, nil)
		input.Header.Set("Range", byteRange)
		result := httptest.NewRecorder()
		gateway.ServeHTTP(result, input)
		if result.Code != want {
			t.Fatalf("%s %s returned %d, expected %d: %s", method, route, result.Code, want, result.Body)
		}
		return result
	}
	save := func(id, name, content, visibility string) clientRelease {
		t.Helper()
		source := filepath.Join(host.directory, name)
		if err := os.WriteFile(source, []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
		host.clientFile = &clientFileSelection{token: "selected", source: source, session: host.session.token, expires: time.Now().Add(time.Minute)}
		var input ClientReleaseInput
		if err := json.Unmarshal([]byte(`{"title":"Go 主机","platform":"windows-host","version":"1.0.0","fileToken":"selected"}`), &input); err != nil {
			t.Fatal(err)
		}
		input.ID, input.Visibility = id, visibility
		data, err := host.SaveClientRelease(input)
		if err != nil {
			t.Fatal(err)
		}
		for _, release := range data.Releases {
			if release.Draft.Artifact != nil && release.Draft.Artifact.Name == name {
				return release
			}
		}
		t.Fatal("saved artifact was missing")
		return clientRelease{}
	}
	change := func(id, operation string) {
		t.Helper()
		if _, err := host.ChangeClientRelease(ClientReleaseChange{ID: id, Operation: operation}); err != nil {
			t.Fatal(err)
		}
	}
	const index = "/downloads/index.json"
	first := save("", "渡鸦安装包.exe", "MZfirst", "download")
	oldLink := "/downloads/files/" + first.ID + "/" + first.Draft.Artifact.ID
	if body := strings.TrimSpace(request(http.MethodGet, index, "", 200).Body.String()); body != "[]" {
		t.Fatal("draft leaked publicly", body)
	}
	request(http.MethodGet, oldLink, "", 404)
	change(first.ID, "publish")
	if partial := request(http.MethodGet, oldLink, "bytes=2-4", 206); partial.Body.String() != "fir" || partial.Header().Get("Content-Range") != "bytes 2-4/7" {
		t.Fatal("wrong range response", partial)
	}
	if head := request(http.MethodHead, oldLink, "", 200); head.Body.Len() != 0 || head.Header().Get("Content-Length") != "7" ||
		!strings.Contains(head.Header().Get("Content-Disposition"), "filename*=") {
		t.Fatal("wrong download metadata", head)
	}
	second := save(first.ID, "Raven-Setup.exe", "MZsecond", "download")
	newLink := "/downloads/files/" + second.ID + "/" + second.Draft.Artifact.ID
	request(http.MethodGet, oldLink, "", 200)
	request(http.MethodGet, newLink, "", 404)
	change(first.ID, "publish")
	request(http.MethodGet, oldLink, "", 404)
	request(http.MethodGet, newLink, "", 200)
	change(first.ID, "unpublish")
	request(http.MethodGet, newLink, "", 404)
	showcase := save("", "Showcase.exe", "MZprivate", "showcase")
	change(showcase.ID, "publish")
	if body := request(http.MethodGet, index, "", 200).Body.String(); strings.Contains(body, "downloadPath") || strings.Contains(body, "sha256") || !strings.Contains(body, "showcase") {
		t.Fatal("showcase exposed a private installer", body)
	}
	request(http.MethodGet, "/downloads/files/"+showcase.ID+"/"+showcase.Draft.Artifact.ID, "", 404)
	request(http.MethodPost, index, "", 405)

	legacyDraft := second.Draft
	legacyDraft.SortOrder = nil
	legacyShowcase := showcase.Draft
	legacyShowcase.SortOrder = nil
	legacy := clientCatalog{Releases: []clientRelease{
		{ID: first.ID, Draft: legacyDraft, Published: &publishedClientDraft{clientReleaseDraft: legacyDraft}},
		{ID: showcase.ID, Draft: legacyShowcase, Published: &publishedClientDraft{clientReleaseDraft: legacyShowcase}},
		{ID: "unpublished", Draft: legacyShowcase},
	}}
	if err := host.commitClientCatalog(legacy); err != nil {
		t.Fatal(err)
	}
	assertPublicOrder := func(want ...string) {
		t.Helper()
		var published []publicClientRelease
		if err := json.Unmarshal(request(http.MethodGet, index, "", 200).Body.Bytes(), &published); err != nil {
			t.Fatal(err)
		}
		var ids []string
		for _, entry := range published {
			ids = append(ids, entry.ID)
		}
		if !slices.Equal(ids, want) {
			t.Fatalf("public order = %v, want %v", ids, want)
		}
	}
	assertPublicOrder(first.ID, showcase.ID)
	metadata := legacyShowcase.clientReleaseMetadata
	added, err := host.SaveClientRelease(ClientReleaseInput{clientReleaseMetadata: metadata})
	if err != nil || len(added.Releases) != 4 || *added.Releases[3].Draft.SortOrder != 4 {
		t.Fatalf("new item did not default to count + 1: %+v, %v", added, err)
	}
	order := 0
	metadata.SortOrder = &order
	edited, err := host.SaveClientRelease(ClientReleaseInput{ID: showcase.ID, clientReleaseMetadata: metadata})
	if err != nil || edited.Releases[0].ID != showcase.ID {
		t.Fatalf("draft order was not applied: %+v, %v", edited, err)
	}
	assertPublicOrder(first.ID, showcase.ID)
	change(showcase.ID, "publish")
	assertPublicOrder(showcase.ID, first.ID)
	order = 1
	if _, err := host.SaveClientRelease(ClientReleaseInput{ID: showcase.ID, clientReleaseMetadata: metadata}); err != nil {
		t.Fatal(err)
	}
	change(showcase.ID, "publish")
	assertPublicOrder(first.ID, showcase.ID)
	order = -1
	if _, err := host.SaveClientRelease(ClientReleaseInput{ID: showcase.ID, clientReleaseMetadata: metadata}); err == nil {
		t.Fatal("negative sort order accepted")
	}
}
