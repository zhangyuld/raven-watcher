package main

import (
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/wailsapp/wails/v2/pkg/runtime"
	"golang.org/x/sys/windows"
)

type SiteBackupResult struct {
	Message string `json:"message"`
}

// SiteBackupAccount exposes identity and data availability without login credentials.
type SiteBackupAccount struct {
	ID       string `json:"id"`
	Username string `json:"username"`
	Ready    bool   `json:"ready"`
}

// SiteBackupPreview describes one authenticated archive and the available local accounts.
type SiteBackupPreview struct {
	Token     string              `json:"token"`
	Version   string              `json:"version"`
	CreatedAt time.Time           `json:"createdAt"`
	Accounts  []SiteBackupAccount `json:"accounts"`
	Targets   []SiteBackupAccount `json:"targets"`
}

// SiteBackupSelection binds the confirmed scope to a one-time native preview.
type SiteBackupSelection struct {
	Token   string   `json:"token"`
	Mode    string   `json:"mode"`
	Source  string   `json:"source"`
	Target  string   `json:"target"`
	Modules []string `json:"modules"`
}

type pendingSitePreview struct {
	archive siteArchive
	preview SiteBackupPreview
	session string
	timer   *time.Timer
}

var backupModules = []string{"settings", "chat", "knowledge", "memory", "tools", "workspaces"}

var siteDialogFilters = []runtime.FileFilter{{DisplayName: "渡鸦整站备份", Pattern: "*.raven"}}

// requireSiteAdmin rechecks the signed-in identity before opening native backup dialogs.
func (host *Host) requireSiteAdmin() error {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return errors.New("仅管理员可备份或恢复整站数据")
	}
	return nil
}

// ExportSiteBackup creates one encrypted portable file outside the application data directory.
func (host *Host) ExportSiteBackup(password string) (*SiteBackupResult, error) {
	if err := host.requireSiteAdmin(); err != nil {
		return nil, err
	}
	if !validSitePassword(password) {
		return nil, errors.New("迁移密码需为 12–1024 个字符")
	}
	destination, err := runtime.SaveFileDialog(host.ctx, runtime.SaveDialogOptions{
		Title: "导出整站备份", DefaultFilename: "Raven-Watcher-" + time.Now().Format("200601021504") + ".raven",
		Filters: siteDialogFilters,
	})
	if err != nil || destination == "" {
		return nil, err
	}
	if !strings.EqualFold(filepath.Ext(destination), ".raven") {
		destination += ".raven"
	}
	parent, err := filepath.EvalSymlinks(filepath.Dir(destination))
	if err != nil {
		return nil, err
	}
	profile, err := filepath.EvalSymlinks(host.directory)
	if err != nil {
		return nil, err
	}
	relative, err := filepath.Rel(profile, parent)
	if err == nil && relative != ".." && !strings.HasPrefix(relative, ".."+string(filepath.Separator)) {
		return nil, errors.New("请选择渡鸦数据目录以外的位置")
	}
	err = host.withOfflineSite(func(python string) error {
		return host.withSiteTemp(func(directory string) error {
			data, err := host.buildSiteArchive(host.ctx, python, directory, password)
			if err != nil {
				return err
			}
			return writeSiteBackup(destination, data)
		})
	}, false)
	if err != nil {
		return nil, err
	}
	return &SiteBackupResult{Message: "整站备份已导出"}, nil
}

// writeSiteBackup publishes the encrypted file only after a complete write.
func writeSiteBackup(destination string, content []byte) error {
	file, err := os.CreateTemp(filepath.Dir(destination), ".raven-export-*.tmp")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	_, writeErr := file.Write(content)
	if err := errors.Join(writeErr, file.Sync(), file.Close()); err != nil {
		return err
	}
	from, err := windows.UTF16PtrFromString(file.Name())
	if err != nil {
		return err
	}
	to, err := windows.UTF16PtrFromString(destination)
	if err != nil {
		return err
	}
	if err := windows.MoveFile(from, to); errors.Is(err, windows.ERROR_ALREADY_EXISTS) || errors.Is(err, windows.ERROR_FILE_EXISTS) {
		return errors.New("同名备份已存在，请选择其他文件名")
	} else {
		return err
	}
}

// PreviewSiteBackup opens and authenticates a file before giving the user restore choices.
func (host *Host) PreviewSiteBackup(password string) (*SiteBackupPreview, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return nil, errors.New("仅管理员可备份或恢复整站数据")
	}
	host.sitePreviewMu.Lock()
	defer host.sitePreviewMu.Unlock()
	host.clearSitePreview()
	file, err := runtime.OpenFileDialog(host.ctx, runtime.OpenDialogOptions{Title: "选择整站备份", Filters: siteDialogFilters})
	if err != nil || file == "" {
		return nil, err
	}
	raw, err := readBoundedFile(file, siteArchiveLimit)
	if err != nil {
		return nil, err
	}
	archive, err := openSiteArchive(raw, password)
	if err != nil {
		return nil, err
	}
	current, _, err := host.authorizedRuntime()
	if err != nil || !current.account.Admin || current.token != session.token {
		return nil, errors.New("管理员会话已失效")
	}
	token, err := randomHex(32)
	if err != nil {
		return nil, err
	}
	preview := SiteBackupPreview{Token: token, Version: archive.Header.Version, CreatedAt: archive.Header.CreatedAt, Targets: []SiteBackupAccount{}}
	for _, account := range archive.Registry.Accounts {
		preview.Accounts = append(preview.Accounts, SiteBackupAccount{account.ID, account.Username, len(archive.Workspaces[account.ID].Zip) != 0})
	}
	registry, err := readAccounts(host.directory)
	if err != nil {
		return nil, err
	}
	root, err := os.OpenRoot(host.directory)
	if err != nil {
		return nil, err
	}
	defer root.Close()
	for _, account := range registry.Accounts {
		target, err := siteTarget(root, account.ID)
		if err != nil {
			continue
		}
		if info, err := root.Lstat(filepath.Join(target, siteDatabase)); err == nil && info.Mode().IsRegular() {
			preview.Targets = append(preview.Targets, SiteBackupAccount{account.ID, account.Username, true})
		}
	}
	pending := &pendingSitePreview{archive: archive, preview: preview, session: session.token}
	pending.timer = time.AfterFunc(5*time.Minute, func() {
		host.sitePreviewMu.Lock()
		defer host.sitePreviewMu.Unlock()
		if host.sitePreview == pending {
			host.sitePreview = nil
		}
	})
	host.sitePreview = pending
	return &preview, nil
}

// clearSitePreview frees an unused archive while holding the preview lock.
func (host *Host) clearSitePreview() {
	if host.sitePreview != nil {
		host.sitePreview.timer.Stop()
		host.sitePreview = nil
	}
}

// CancelSiteBackup releases a preview created by the current administrator.
func (host *Host) CancelSiteBackup(token string) {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return
	}
	host.sitePreviewMu.Lock()
	defer host.sitePreviewMu.Unlock()
	if pending := host.sitePreview; pending != nil && pending.session == session.token && pending.preview.Token == token {
		host.clearSitePreview()
	}
}

// consumeSitePreview validates the administrator and consumes the preview exactly once.
func (host *Host) consumeSitePreview(selection SiteBackupSelection) (*pendingSitePreview, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return nil, errors.New("仅管理员可备份或恢复整站数据")
	}
	host.sitePreviewMu.Lock()
	defer host.sitePreviewMu.Unlock()
	pending := host.sitePreview
	if pending == nil || pending.session != session.token || pending.preview.Token != selection.Token {
		return nil, errors.New("备份预览已失效，请重新选择文件")
	}
	host.clearSitePreview()
	return pending, nil
}

// ImportSiteBackup applies the confirmed scope while all account workers are offline.
func (host *Host) ImportSiteBackup(selection SiteBackupSelection) (*SiteBackupResult, error) {
	pending, err := host.consumeSitePreview(selection)
	if err != nil {
		return nil, err
	}
	archive := pending.archive
	whole := selection.Mode == "whole"
	if !whole && (selection.Mode != "modules" || len(archive.Workspaces[selection.Source].Zip) == 0 ||
		!slices.ContainsFunc(pending.preview.Targets, func(account SiteBackupAccount) bool { return account.ID == selection.Target }) ||
		len(selection.Modules) == 0 || !validSiteNames(selection.Modules, backupModules)) {
		return nil, errors.New("请选择有效的来源账号、目标账号和恢复模块")
	}
	if !whole && slices.Contains(selection.Modules, "chat") != slices.Contains(selection.Modules, "memory") {
		return nil, errors.New("对话与记忆、认知图谱必须一并恢复")
	}
	var backup string
	err = host.withOfflineSite(func(python string) error {
		return host.withSiteTemp(func(directory string) error {
			id, err := randomHex(16)
			if err != nil {
				return err
			}
			defer host.removeUncommittedSiteStage(id)
			if !whole {
				registry, err := readAccounts(host.directory)
				if err != nil || !slices.ContainsFunc(registry.Accounts, func(account persistedAccount) bool { return account.ID == selection.Target }) {
					return errors.New("目标账号已不存在")
				}
				directories, err := host.stageSelectedSite(host.ctx, python, directory, id, archive.Workspaces[selection.Source], selection)
				if err != nil {
					return err
				}
				backup, err = installSiteSelection(host.directory, id, selection.Target, directories, slices.Contains(selection.Modules, "settings"), func() error { return nil })
				return err
			}
			if err := host.stageWholeSite(host.ctx, python, directory, id, archive); err != nil {
				return err
			}
			backup, err = installSite(host.directory, id, func() error {
				_, err := readAccounts(host.directory)
				return err
			})
			return err
		})
	}, whole)
	if err != nil {
		return nil, err
	}
	message := "所选模块已恢复"
	if whole {
		message = "整站数据已恢复，请使用备份中的账号重新登录"
	}
	_, _ = runtime.MessageDialog(host.ctx, runtime.MessageDialogOptions{
		Type: runtime.InfoDialog, Title: message, Message: "原资料的回滚副本：" + backup,
	})
	return &SiteBackupResult{Message: message}, nil
}

// withSiteTemp isolates transient snapshots within the application's own data root.
func (host *Host) withSiteTemp(work func(string) error) error {
	directory, err := os.MkdirTemp(host.directory, ".site-work-")
	if err != nil {
		return err
	}
	defer func() {
		if root, err := os.OpenRoot(host.directory); err == nil {
			defer root.Close()
			_ = root.RemoveAll(filepath.Base(directory))
		}
	}()
	return work(directory)
}

// removeUncommittedSiteStage keeps any stage still needed by a recovery journal.
func (host *Host) removeUncommittedSiteStage(id string) {
	if root, err := os.OpenRoot(host.directory); err == nil {
		defer root.Close()
		if _, err := root.Lstat(siteJournalName); os.IsNotExist(err) {
			_ = root.RemoveAll(".migration-stage-" + id)
		}
	}
}
