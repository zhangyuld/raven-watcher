package main

import (
	"cmp"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"time"
	"unicode/utf16"
)

type clientCatalog struct {
	Origin   string          `json:"origin"`
	Releases []clientRelease `json:"releases"`
}

type clientRelease struct {
	ID        string                `json:"id"`
	Draft     clientReleaseDraft    `json:"draft"`
	Published *publishedClientDraft `json:"published"`
}

type clientReleaseMetadata struct {
	Title      string `json:"title"`
	Platform   string `json:"platform"`
	Version    string `json:"version"`
	Notes      string `json:"notes"`
	Visibility string `json:"visibility"`
	SortOrder  *int   `json:"sortOrder,omitempty"`
}

type clientReleaseDraft struct {
	clientReleaseMetadata
	Artifact *clientArtifact `json:"artifact"`
}

type publishedClientDraft struct {
	clientReleaseDraft
	PublishedAt time.Time `json:"publishedAt"`
}

type clientArtifact struct {
	ID     string `json:"id"`
	Name   string `json:"name"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256"`
}

var clientExtensions = map[string]string{"windows-host": ".exe", "windows-remote": ".exe", "android": ".apk"}
var clientIDPattern = regexp.MustCompile(`^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$`)
var migrationPackage = regexp.MustCompile(`(?i)with[\s_-]*data|带数据|迁移`)

const maxClientSortOrder = 1<<53 - 1

// clientDownloadsDirectory keeps distribution files outside account workspaces.
func (host *Host) clientDownloadsDirectory() string {
	return filepath.Join(host.directory, "client-downloads")
}

// readClientCatalog supplies stable positional defaults for legacy drafts and published snapshots.
func (host *Host) readClientCatalog() (clientCatalog, error) {
	catalog := clientCatalog{Releases: []clientRelease{}}
	raw, err := os.ReadFile(filepath.Join(host.clientDownloadsDirectory(), "catalog.json"))
	if errors.Is(err, os.ErrNotExist) {
		return catalog, nil
	}
	if err != nil || json.Unmarshal(raw, &catalog) != nil || catalog.Releases == nil {
		return clientCatalog{}, errors.New("无法读取安装包发布记录")
	}
	for index := range catalog.Releases {
		release := &catalog.Releases[index]
		order := index + 1
		if release.Draft.SortOrder == nil {
			release.Draft.SortOrder = &order
		}
		if release.Published != nil && release.Published.SortOrder == nil {
			release.Published.SortOrder = &order
		}
	}
	return catalog, nil
}

// orderedDrafts sorts the management view while keeping the catalog order for ties.
func (catalog clientCatalog) orderedDrafts() clientCatalog {
	catalog.Releases = slices.Clone(catalog.Releases)
	slices.SortStableFunc(catalog.Releases, func(left, right clientRelease) int {
		return cmp.Compare(*left.Draft.SortOrder, *right.Draft.SortOrder)
	})
	return catalog
}

// commitClientCatalog publishes a catalog only after its artifacts are ready.
func (host *Host) commitClientCatalog(catalog clientCatalog) error {
	directory := host.clientDownloadsDirectory()
	if err := os.MkdirAll(directory, 0700); err != nil {
		return err
	}
	return writeStateFile(filepath.Join(directory, "catalog.json"), catalog)
}

// newClientID returns an opaque UUID compatible with existing download links.
func newClientID() (string, error) {
	id, err := randomHex(16)
	if err != nil {
		return "", err
	}
	return id[:8] + "-" + id[8:12] + "-4" + id[13:16] + "-8" + id[17:20] + "-" + id[20:], nil
}

// normalizeClientMetadata applies the existing editor's platform and length constraints.
func normalizeClientMetadata(metadata clientReleaseMetadata) (clientReleaseMetadata, error) {
	metadata.Title = strings.TrimSpace(metadata.Title)
	metadata.Version = strings.TrimSpace(metadata.Version)
	metadata.Notes = strings.TrimSpace(metadata.Notes)
	if metadata.Visibility == "" {
		metadata.Visibility = "download"
	}
	if metadata.SortOrder != nil && (*metadata.SortOrder < 0 || *metadata.SortOrder > maxClientSortOrder) {
		return metadata, errors.New("排序必须是非负整数")
	}
	if metadata.Title == "" || len(utf16.Encode([]rune(metadata.Title))) > 80 ||
		len(utf16.Encode([]rune(metadata.Version))) > 32 || len(utf16.Encode([]rune(metadata.Notes))) > 2000 ||
		clientExtensions[metadata.Platform] == "" || (metadata.Visibility != "download" && metadata.Visibility != "showcase") {
		return metadata, errors.New("请填写有效的名称并选择平台和展示方式")
	}
	return metadata, nil
}

// stageClientArtifact streams an immutable copy and computes its public checksum.
func (host *Host) stageClientArtifact(source, platform string) (*clientArtifact, error) {
	extension := strings.ToLower(filepath.Ext(source))
	if extension != clientExtensions[platform] || migrationPackage.MatchString(source) {
		return nil, errors.New("请选择对应平台的普通安装包。带数据迁移包不可发布。")
	}
	input, err := os.Open(source)
	if err != nil {
		return nil, errors.New("无法读取安装包，请重新选择")
	}
	defer input.Close()
	stat, err := input.Stat()
	var header [4]byte
	if err != nil || !stat.Mode().IsRegular() || stat.Size() < 4 {
		return nil, errors.New("安装包文件格式无效")
	}
	if _, err := input.ReadAt(header[:], 0); err != nil ||
		(extension == ".exe" && string(header[:2]) != "MZ") ||
		(extension == ".apk" && string(header[:]) != "PK\x03\x04") {
		return nil, errors.New("安装包文件格式无效")
	}
	id, err := newClientID()
	if err != nil {
		return nil, err
	}
	directory := host.clientDownloadsDirectory()
	if err := os.MkdirAll(directory, 0700); err != nil {
		return nil, err
	}
	target := filepath.Join(directory, id+".bin")
	output, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return nil, err
	}
	digest := sha256.New()
	size, copyErr := io.Copy(io.MultiWriter(output, digest), input)
	if err := errors.Join(copyErr, output.Sync(), output.Close()); err != nil {
		_ = os.Remove(target)
		return nil, err
	}
	after, err := input.Stat()
	if err != nil || size != stat.Size() || after.Size() != stat.Size() || !after.ModTime().Equal(stat.ModTime()) {
		_ = os.Remove(target)
		return nil, errors.New("安装包在复制过程中发生变化，请重新选择")
	}
	return &clientArtifact{ID: id, Name: filepath.Base(source), Size: size, SHA256: hex.EncodeToString(digest.Sum(nil))}, nil
}

// openClientArtifact opens a regular blob by its catalog identifier and checks its size.
func (host *Host) openClientArtifact(artifact *clientArtifact) (*os.File, error) {
	if artifact == nil || !clientIDPattern.MatchString(artifact.ID) {
		return nil, os.ErrNotExist
	}
	path := filepath.Join(host.clientDownloadsDirectory(), artifact.ID+".bin")
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() != artifact.Size {
		return nil, os.ErrNotExist
	}
	return os.Open(path)
}

// discardClientArtifacts removes blobs once neither a draft nor a public snapshot uses them.
func (host *Host) discardClientArtifacts(catalog clientCatalog, artifacts ...*clientArtifact) {
	retained := make(map[string]bool)
	for _, release := range catalog.Releases {
		if release.Draft.Artifact != nil {
			retained[release.Draft.Artifact.ID] = true
		}
		if release.Published != nil && release.Published.Artifact != nil {
			retained[release.Published.Artifact.ID] = true
		}
	}
	for _, artifact := range artifacts {
		if artifact != nil && clientIDPattern.MatchString(artifact.ID) && !retained[artifact.ID] {
			_ = os.Remove(filepath.Join(host.clientDownloadsDirectory(), artifact.ID+".bin"))
		}
	}
}
