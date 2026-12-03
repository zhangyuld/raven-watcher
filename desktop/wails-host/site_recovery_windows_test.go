package main

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// TestInstallSiteRollback checks that a failed verification restores the prior tree.
func TestInstallSiteRollback(t *testing.T) {
	root := t.TempDir()
	id := strings.Repeat("a", 32)
	stage := filepath.Join(root, ".migration-stage-"+id)
	if err := os.Mkdir(stage, 0700); err != nil {
		t.Fatal(err)
	}
	for path, content := range map[string]string{
		filepath.Join(root, siteDatabase):     "prior database",
		filepath.Join(root, "accounts.json"):  "prior registry",
		filepath.Join(stage, siteDatabase):    "restored database",
		filepath.Join(stage, "accounts.json"): "restored registry",
	} {
		if err := os.WriteFile(path, []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.Mkdir(filepath.Join(stage, "attachments"), 0700); err != nil {
		t.Fatal(err)
	}
	failure := errors.New("fixture verification failure")
	_, err := installSite(root, id, func() error { return failure })
	if !errors.Is(err, failure) {
		t.Fatal("replacement did not report verification failure", err)
	}
	for name, expected := range map[string]string{siteDatabase: "prior database", "accounts.json": "prior registry"} {
		content, err := os.ReadFile(filepath.Join(root, name))
		if err != nil || string(content) != expected {
			t.Fatalf("%s was not rolled back: %v", name, err)
		}
	}
	for _, name := range []string{"attachments", siteJournalName} {
		if _, err := os.Stat(filepath.Join(root, name)); !os.IsNotExist(err) {
			t.Fatalf("rollback did not remove %s: %v", name, err)
		}
	}
}

// TestWriteSiteBackupPreservesExisting guards against collisions after adding the archive suffix.
func TestWriteSiteBackupPreservesExisting(t *testing.T) {
	destination := filepath.Join(t.TempDir(), "example.raven")
	if err := writeSiteBackup(destination, []byte("original")); err != nil {
		t.Fatal(err)
	}
	if err := writeSiteBackup(destination, []byte("new")); err == nil {
		t.Fatal("an existing backup was overwritten")
	}
	raw, err := os.ReadFile(destination)
	if err != nil || string(raw) != "original" {
		t.Fatal("the existing archive changed", err)
	}
}

// TestInstallSiteModulesKeepsOtherAccounts verifies selective replacement and rollback.
func TestInstallSiteModulesKeepsOtherAccounts(t *testing.T) {
	root := t.TempDir()
	account := strings.Repeat("b", 32)
	target := filepath.Join(root, "accounts", account)
	for _, name := range []string{"memory", "knowledge"} {
		if err := os.MkdirAll(filepath.Join(target, name), 0700); err != nil {
			t.Fatal(err)
		}
	}
	for name, content := range map[string]string{
		filepath.Join(root, siteDatabase): "root", filepath.Join(root, "accounts.json"): "registry",
		filepath.Join(target, siteDatabase): "old", filepath.Join(target, "memory", "local"): "preserved",
		filepath.Join(target, "knowledge", "local"): "replaced",
	} {
		if err := os.WriteFile(name, []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
	}
	for _, verify := range []func() error{func() error { return errors.New("injected") }, func() error { return nil }} {
		id, err := randomHex(16)
		if err != nil {
			t.Fatal(err)
		}
		stage := filepath.Join(root, ".migration-stage-"+id)
		if err := os.Mkdir(stage, 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(stage, siteDatabase), []byte("new"), 0600); err != nil {
			t.Fatal(err)
		}
		_, err = installSiteSelection(root, id, account, []string{"knowledge"}, false, verify)
		if (err != nil) != (verify() != nil) {
			t.Fatalf("unexpected replacement result: %v", err)
		}
		expected := "new"
		if err != nil {
			expected = "old"
		}
		for name, content := range map[string]string{
			filepath.Join(root, siteDatabase): "root", filepath.Join(root, "accounts.json"): "registry",
			filepath.Join(target, siteDatabase): expected, filepath.Join(target, "memory", "local"): "preserved",
		} {
			actual, err := os.ReadFile(name)
			if err != nil || string(actual) != content {
				t.Fatalf("unexpected data at %s: %v", name, err)
			}
		}
		if _, statErr := os.Stat(filepath.Join(target, "knowledge", "local")); (statErr == nil) != (err != nil) {
			t.Fatalf("unexpected selected directory state: %v", statErr)
		}
	}
}
