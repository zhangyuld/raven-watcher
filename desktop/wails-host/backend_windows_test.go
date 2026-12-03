package main

import (
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

var prepareTestRuntime struct {
	sync.Once
	python string
	err    error
}

// testHostRuntime prepares an isolated environment through the actual host bootstrap.
func testHostRuntime(t *testing.T) (string, string) {
	t.Helper()
	resources := os.Getenv("RAVEN_WAILS_TEST_RESOURCES")
	if resources == "" {
		t.Skip("run the Wails host test command to stage the packaged resources")
	}
	if python := os.Getenv("RAVEN_WAILS_TEST_PYTHON"); python != "" {
		return python, resources
	}
	prepareTestRuntime.Do(func() {
		raw, err := assets.ReadFile("build/python-portable-release.json")
		if err != nil {
			prepareTestRuntime.err = err
			return
		}
		var release portableRelease
		if err := json.Unmarshal(raw, &release); err != nil {
			prepareTestRuntime.err = err
			return
		}
		prepareTestRuntime.python, prepareTestRuntime.err = preparePython(t.Context(), resources, filepath.Dir(resources), release,
			func(message string) { t.Log(message) })
	})
	if prepareTestRuntime.err != nil {
		t.Fatal(prepareTestRuntime.err)
	}
	return prepareTestRuntime.python, resources
}

func TestOwnedBackendLifecycle(t *testing.T) {
	python, resources := testHostRuntime(t)
	ctx, cancel := context.WithTimeout(context.Background(), 35*time.Second)
	defer cancel()
	directory := t.TempDir()
	process, err := startBackend(ctx, resources, directory, directory, "legacy", python, nil)
	if err != nil {
		t.Fatal(err)
	}
	process.stop()
	select {
	case <-process.exit:
	case <-time.After(2 * time.Second):
		t.Fatal("owned Python process did not exit")
	}
}

func TestBackendReadinessRequiresPrivateToken(t *testing.T) {
	service := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/health" || r.Header.Get("Authorization") != "Bearer private-test-token" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.WriteHeader(http.StatusOK)
	}))
	defer service.Close()
	port := service.Listener.Addr().(*net.TCPAddr).Port
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	if err := waitForBackend(ctx, port, "private-test-token", make(chan struct{})); err != nil {
		t.Fatal(err)
	}
}

func TestBackendReadinessRejectsRedirects(t *testing.T) {
	var redirected atomic.Bool
	service := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/redirected" {
			redirected.Store(true)
			w.WriteHeader(http.StatusOK)
			return
		}
		http.Redirect(w, r, "/redirected", http.StatusFound)
	}))
	defer service.Close()
	port := service.Listener.Addr().(*net.TCPAddr).Port
	ctx, cancel := context.WithTimeout(context.Background(), 250*time.Millisecond)
	defer cancel()
	if err := waitForBackend(ctx, port, "private-test-token", make(chan struct{})); err == nil || redirected.Load() {
		t.Fatal("readiness accepted or followed a redirect")
	}
}
