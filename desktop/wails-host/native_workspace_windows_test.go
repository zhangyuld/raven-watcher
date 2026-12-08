package main

import (
	"bytes"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"unicode/utf16"
)

func TestDecodeNativeClipboardFiles(t *testing.T) {
	want := []string{`D:\文件\材料.txt`, `D:\文件\图片.png`}
	drop := make([]byte, 20)
	binary.LittleEndian.PutUint32(drop, 20)
	binary.LittleEndian.PutUint32(drop[16:], 1)
	var filename []byte
	for _, value := range utf16.Encode([]rune(want[0] + "\x00")) {
		filename = binary.LittleEndian.AppendUint16(filename, value)
	}
	drop = append(drop, filename...)
	for _, value := range utf16.Encode([]rune(want[1] + "\x00\x00")) {
		drop = binary.LittleEndian.AppendUint16(drop, value)
	}
	for _, test := range []struct {
		data  []byte
		drop  bool
		limit int
		want  []string
	}{
		{drop, true, 10, want},
		{drop, true, 1, want[:1]},
		{filename, false, 10, want[:1]},
	} {
		got, err := decodeClipboardFiles(test.data, test.drop, test.limit)
		if err != nil || !reflect.DeepEqual(got, test.want) {
			t.Fatalf("invalid clipboard result: %v, %v", got, err)
		}
	}
	if _, err := decodeClipboardFiles(drop[:21], true, 10); err == nil {
		t.Fatal("accepted truncated clipboard file list")
	}
}

func TestNativeWorkspaceWithPackagedBackend(t *testing.T) {
	python, resources := testHostRuntime(t)
	account, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	ctx := t.Context()
	process, err := startBackend(ctx, resources, account, account, "legacy", python, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer process.stop()

	raw, err := backendJSON(ctx, process, http.MethodPost, "/knowledge/libraries", map[string]any{"name": "项目资料"})
	if err != nil {
		t.Fatal(err)
	}
	var custom knowledgeLibraryDirectory
	if err := json.Unmarshal(raw, &custom); err != nil || custom.ID == "" {
		t.Fatalf("invalid custom library: %s", raw)
	}
	for id, expected := range map[string]string{"system": "system", "user": "user", custom.ID: filepath.Join("user", custom.ID)} {
		found, err := knowledgeFolder(ctx, process, account, id)
		relative, relErr := filepath.Rel(filepath.Join(account, "knowledge"), found)
		if err != nil || relErr != nil || relative != expected {
			t.Fatalf("could not resolve library %s: %q, %v, %v", id, found, err, relErr)
		}
	}
	for _, id := range []string{"../system", "no-such-library"} {
		if _, err := knowledgeFolder(ctx, process, account, id); err == nil {
			t.Fatalf("accepted invalid library ID %s", id)
		}
	}
	if _, err := checkedKnowledgeFolder(account, t.TempDir()); err == nil {
		t.Fatal("accepted a folder outside the account's knowledge root")
	}
	if _, err := checkedKnowledgeFolder(account, filepath.Join(account, "knowledge", "deleted")); err == nil {
		t.Fatal("accepted a missing library folder")
	}

	png, err := base64.StdEncoding.DecodeString("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZkAAAAASUVORK5CYII=")
	if err != nil {
		t.Fatal(err)
	}
	for _, file := range []struct {
		name string
		data []byte
	}{{"会议.txt", []byte("附件内容")}, {"图片.png", png}} {
		path := filepath.Join(t.TempDir(), file.name)
		if err := os.WriteFile(path, file.data, 0600); err != nil {
			t.Fatal(err)
		}
		attachment, err := uploadNativeAttachment(ctx, process, path)
		if err != nil {
			t.Fatal(err)
		}
		var record struct {
			ID, Name string
			Size     int
		}
		if err := json.Unmarshal(attachment, &record); err != nil || record.ID == "" || record.Name != file.name || record.Size != len(file.data) {
			t.Fatalf("invalid attachment response %s", attachment)
		}
		endpoint := fmt.Sprintf("http://127.0.0.1:%d/chat-attachments/%s/content", process.port, record.ID)
		request, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
		if err != nil {
			t.Fatal(err)
		}
		request.Header.Set("Authorization", "Bearer "+process.token)
		response, err := localBackendClient.Do(request)
		if err != nil {
			t.Fatal(err)
		}
		download, err := io.ReadAll(response.Body)
		response.Body.Close()
		if err != nil || response.StatusCode != http.StatusOK || !bytes.Equal(download, file.data) {
			t.Fatalf("downloaded %s differs from input, status %d: %v", file.name, response.StatusCode, err)
		}
	}
	if _, err := uploadNativeAttachment(ctx, process, filepath.Join(account, "missing.txt")); err == nil {
		t.Fatal("accepted a missing attachment")
	}
}
