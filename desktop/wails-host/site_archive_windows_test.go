package main

import (
	"bytes"
	"encoding/json"
	"os"
	"reflect"
	"strings"
	"testing"
)

// TestSiteArchiveElectronCompatibility opens a synthetic archive from the legacy encoder.
func TestSiteArchiveElectronCompatibility(t *testing.T) {
	const password = "fixture-site-迁移"
	account := persistedAccount{ID: "legacy", Username: ownerName, Name: "管理员", Admin: true,
		Salt: strings.Repeat("b", 32), Hash: strings.Repeat("c", 64), Revision: strings.Repeat("d", 32)}
	member := account
	member.ID, member.Username, member.Name, member.Admin = strings.Repeat("e", 32), "member", "成员", false
	registry := accountRegistry{Version: 1, Binding: strings.Repeat("a", 64), Accounts: []persistedAccount{account, member}}
	workspaces := map[string]siteArchiveWorkspace{
		account.ID: {Zip: []byte("archive bytes"), Credentials: map[string]string{"default": "fixture-model-key"}},
		member.ID:  {Credentials: map[string]string{}},
	}
	legacy, err := os.ReadFile("testdata/legacy-site.raven")
	if err != nil {
		t.Fatal(err)
	}
	decoded, err := openSiteArchive(legacy, password)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(registry, decoded.Registry) {
		t.Fatal("account registry differs from the legacy fixture")
	}
	for id, expected := range workspaces {
		actual := decoded.Workspaces[id]
		if !bytes.Equal(expected.Zip, actual.Zip) || !reflect.DeepEqual(expected.Credentials, actual.Credentials) {
			t.Fatalf("workspace %s differs from the legacy fixture", id)
		}
	}
	if _, err := openSiteArchive(legacy, "wrong-test-password"); err == nil {
		t.Fatal("wrong password accepted")
	}
	legacy[len(legacy)-1] ^= 1
	if _, err := openSiteArchive(legacy, password); err == nil {
		t.Fatal("altered archive accepted")
	}
	encoded, err := sealSiteArchive(registry, workspaces, password)
	if err != nil {
		t.Fatal(err)
	}
	roundTrip, err := openSiteArchive(encoded, password)
	if err != nil || !reflect.DeepEqual(decoded.Registry, roundTrip.Registry) || !reflect.DeepEqual(decoded.Workspaces, roundTrip.Workspaces) {
		t.Fatal("Go archive round trip changed the backup", err)
	}
}

// TestSiteArchiveRejectsUnregisteredWorkspace covers archive identity validation.
func TestSiteArchiveRejectsUnregisteredWorkspace(t *testing.T) {
	var manifest siteArchiveManifest
	if err := json.Unmarshal([]byte(`{"entries":[{"id":"unexpected","size":0,"keys":[]}]}`), &manifest); err != nil {
		t.Fatal(err)
	}
	if _, err := decodeSiteWorkspaces(manifest, nil, nil); err == nil {
		t.Fatal("unregistered workspace accepted")
	}
}
