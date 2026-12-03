package main

import (
	"errors"
	"net/url"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/wailsapp/wails/v2/pkg/runtime"
)

type clientFileSelection struct {
	token, source, session string
	expires                time.Time
}

type ClientInstallerSelection struct {
	Token string `json:"token"`
	Name  string `json:"name"`
}

// clientDownloadAdmin resolves the current native administrator for each management call.
func (host *Host) clientDownloadAdmin() (*localSession, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return nil, errors.New("仅本机管理员可发布安装包")
	}
	return session, nil
}

// ReadClientDownloads returns the local management catalog, including drafts.
func (host *Host) ReadClientDownloads() (clientCatalog, error) {
	if _, err := host.clientDownloadAdmin(); err != nil {
		return clientCatalog{}, err
	}
	host.clientDownloadsMu.Lock()
	defer host.clientDownloadsMu.Unlock()
	catalog, err := host.readClientCatalog()
	return catalog.orderedDrafts(), err
}

// ChooseClientInstaller binds a native file selection to the active local administrator session.
func (host *Host) ChooseClientInstaller() (*ClientInstallerSelection, error) {
	session, err := host.clientDownloadAdmin()
	if err != nil {
		return nil, err
	}
	source, err := runtime.OpenFileDialog(host.ctx, runtime.OpenDialogOptions{
		Title: "选择普通安装包", Filters: []runtime.FileFilter{{DisplayName: "安装包", Pattern: "*.exe;*.apk"}},
	})
	if err != nil || source == "" {
		return nil, err
	}
	token, err := randomHex(24)
	if err != nil {
		return nil, err
	}
	host.clientDownloadsMu.Lock()
	defer host.clientDownloadsMu.Unlock()
	if current, err := host.clientDownloadAdmin(); err != nil || current.token != session.token {
		return nil, errors.New("管理员会话已失效")
	}
	host.clientFile = &clientFileSelection{token: token, source: source, session: session.token, expires: time.Now().Add(30 * time.Minute)}
	return &ClientInstallerSelection{Token: token, Name: filepath.Base(source)}, nil
}

// ClientReleaseInput carries metadata and an optional token returned by the native dialog.
type ClientReleaseInput struct {
	clientReleaseMetadata
	ID        string `json:"id"`
	FileToken string `json:"fileToken"`
}

// SaveClientRelease commits a draft without altering an existing public snapshot.
func (host *Host) SaveClientRelease(input ClientReleaseInput) (clientCatalog, error) {
	host.clientDownloadsMu.Lock()
	defer host.clientDownloadsMu.Unlock()
	session, err := host.clientDownloadAdmin()
	if err != nil {
		return clientCatalog{}, err
	}
	var selection *clientFileSelection
	if input.FileToken != "" {
		selection = host.clientFile
		if selection == nil || input.FileToken != selection.token || session.token != selection.session || !time.Now().Before(selection.expires) {
			return clientCatalog{}, errors.New("文件选择已失效，请重新选择")
		}
	}
	metadata, err := normalizeClientMetadata(input.clientReleaseMetadata)
	if err != nil {
		return clientCatalog{}, err
	}
	catalog, err := host.readClientCatalog()
	if err != nil {
		return clientCatalog{}, err
	}
	index := len(catalog.Releases)
	if input.ID == "" {
		id, err := newClientID()
		if err != nil {
			return clientCatalog{}, err
		}
		catalog.Releases = append(catalog.Releases, clientRelease{ID: id})
	} else {
		index = slices.IndexFunc(catalog.Releases, func(release clientRelease) bool { return release.ID == input.ID })
		if index < 0 {
			return clientCatalog{}, errors.New("安装包已移除，请刷新列表")
		}
	}
	release := &catalog.Releases[index]
	if metadata.SortOrder == nil {
		metadata.SortOrder = release.Draft.SortOrder
		if metadata.SortOrder == nil {
			order := len(catalog.Releases)
			metadata.SortOrder = &order
		}
	}
	previous := release.Draft.Artifact
	artifact := previous
	if selection != nil {
		artifact, err = host.stageClientArtifact(selection.source, metadata.Platform)
		if err != nil {
			return clientCatalog{}, err
		}
	}
	if metadata.Visibility == "download" && (artifact == nil || !strings.EqualFold(filepath.Ext(artifact.Name), clientExtensions[metadata.Platform])) {
		return clientCatalog{}, errors.New("请为该平台选择安装包")
	}
	release.Draft = clientReleaseDraft{clientReleaseMetadata: metadata, Artifact: artifact}
	if err := host.commitClientCatalog(catalog); err != nil {
		if selection != nil {
			host.discardClientArtifacts(clientCatalog{}, artifact)
		}
		return clientCatalog{}, err
	}
	if selection != nil {
		host.clientFile = nil
	}
	host.discardClientArtifacts(catalog, previous)
	return catalog.orderedDrafts(), nil
}

// ClientReleaseChange selects a publish, unpublish or remove operation for one release.
type ClientReleaseChange struct {
	ID        string `json:"id"`
	Operation string `json:"operation"`
}

// ChangeClientRelease applies an explicit publication, withdrawal or deletion.
func (host *Host) ChangeClientRelease(input ClientReleaseChange) (clientCatalog, error) {
	host.clientDownloadsMu.Lock()
	defer host.clientDownloadsMu.Unlock()
	if _, err := host.clientDownloadAdmin(); err != nil {
		return clientCatalog{}, err
	}
	catalog, err := host.readClientCatalog()
	if err != nil {
		return clientCatalog{}, err
	}
	index := slices.IndexFunc(catalog.Releases, func(release clientRelease) bool { return release.ID == input.ID })
	if index < 0 {
		return clientCatalog{}, errors.New("安装包已移除，请刷新列表")
	}
	release := catalog.Releases[index]
	var previous *clientArtifact
	if release.Published != nil {
		previous = release.Published.Artifact
	}
	switch input.Operation {
	case "remove":
		catalog.Releases = slices.Delete(catalog.Releases, index, index+1)
	case "unpublish":
		catalog.Releases[index].Published = nil
	case "publish":
		if release.Draft.Visibility != "showcase" {
			file, err := host.openClientArtifact(release.Draft.Artifact)
			if err != nil {
				return clientCatalog{}, errors.New("安装包文件缺失，请重新选择")
			}
			_ = file.Close()
		}
		catalog.Releases[index].Published = &publishedClientDraft{clientReleaseDraft: release.Draft, PublishedAt: time.Now().UTC()}
	default:
		return clientCatalog{}, errors.New("安装包操作无效")
	}
	if err := host.commitClientCatalog(catalog); err != nil {
		return clientCatalog{}, err
	}
	host.discardClientArtifacts(catalog, previous, release.Draft.Artifact)
	return catalog.orderedDrafts(), nil
}

// SaveClientDownloadOrigin stores the HTTPS origin used to build shareable links.
func (host *Host) SaveClientDownloadOrigin(raw string) (clientCatalog, error) {
	host.clientDownloadsMu.Lock()
	defer host.clientDownloadsMu.Unlock()
	if _, err := host.clientDownloadAdmin(); err != nil {
		return clientCatalog{}, err
	}
	origin := strings.TrimSpace(raw)
	if origin != "" {
		address, err := url.Parse(origin)
		if err != nil || address.Scheme != "https" || address.Hostname() == "" || address.User != nil ||
			(address.EscapedPath() != "" && address.EscapedPath() != "/") || address.ForceQuery ||
			address.RawQuery != "" || strings.Contains(origin, "#") {
			return clientCatalog{}, errors.New("请输入有效的 HTTPS 站点地址，地址无需包含路径")
		}
		origin = "https://" + strings.ToLower(address.Host)
	}
	catalog, err := host.readClientCatalog()
	if err != nil {
		return clientCatalog{}, err
	}
	catalog.Origin = origin
	return catalog.orderedDrafts(), host.commitClientCatalog(catalog)
}
