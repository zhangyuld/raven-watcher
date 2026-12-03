package main

import (
	"cmp"
	"mime"
	"net/http"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

type publicClientRelease struct {
	clientReleaseMetadata
	ID           string    `json:"id"`
	PublishedAt  time.Time `json:"publishedAt"`
	Name         string    `json:"name,omitempty"`
	Size         int64     `json:"size,omitempty"`
	SHA256       string    `json:"sha256,omitempty"`
	DownloadPath string    `json:"downloadPath,omitempty"`
}

// serveClientDownloads exposes only published snapshots and exact published artifact identifiers.
func (host *Host) serveClientDownloads(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	catalog, err := host.readClientCatalog()
	if err != nil {
		writeWorkspaceError(w, http.StatusInternalServerError, "无法读取安装包发布记录")
		return
	}
	if r.URL.Path == "/downloads/index.json" {
		list := make([]publicClientRelease, 0, len(catalog.Releases))
		for _, release := range catalog.Releases {
			published := release.Published
			if published == nil {
				continue
			}
			item := publicClientRelease{clientReleaseMetadata: published.clientReleaseMetadata, ID: release.ID, PublishedAt: published.PublishedAt}
			if item.Visibility == "" {
				item.Visibility = "download"
			}
			if artifact := published.Artifact; artifact != nil && item.Visibility == "download" {
				item.Name, item.Size, item.SHA256 = artifact.Name, artifact.Size, artifact.SHA256
				item.DownloadPath = "/downloads/files/" + release.ID + "/" + artifact.ID
			}
			list = append(list, item)
		}
		slices.SortStableFunc(list, func(left, right publicClientRelease) int {
			return cmp.Compare(*left.SortOrder, *right.SortOrder)
		})
		if r.Method == http.MethodHead {
			w.Header().Set("Content-Type", "application/json; charset=utf-8")
			return
		}
		writeRemoteJSON(w, list)
		return
	}
	releaseID, artifactID, ok := strings.Cut(strings.TrimPrefix(r.URL.Path, "/downloads/files/"), "/")
	if ok && r.URL.EscapedPath() == r.URL.Path && clientIDPattern.MatchString(releaseID) && clientIDPattern.MatchString(artifactID) {
		for _, release := range catalog.Releases {
			published := release.Published
			if release.ID != releaseID || published == nil || published.Visibility == "showcase" ||
				published.Artifact == nil || published.Artifact.ID != artifactID {
				continue
			}
			artifact := published.Artifact
			file, err := host.openClientArtifact(artifact)
			if err != nil {
				break
			}
			defer file.Close()
			disposition := mime.FormatMediaType("attachment", map[string]string{"filename": filepath.Base(artifact.Name)})
			w.Header().Set("Content-Type", "application/octet-stream")
			w.Header().Set("Content-Disposition", disposition)
			w.Header().Set("ETag", `"`+artifact.SHA256+`"`)
			http.ServeContent(w, r, artifact.Name, time.Time{}, file)
			return
		}
	}
	writeWorkspaceError(w, http.StatusNotFound, "安装包已下架或不存在")
}
