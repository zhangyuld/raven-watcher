package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

const siteDatabase = "raven-watcher.sqlite3"

type siteSnapshotResult struct {
	OK          bool              `json:"ok"`
	Credentials map[string]string `json:"credentials"`
	Directories []string          `json:"directories"`
}

// stageSelectedSite overlays selected data on a snapshot of the initialized target account.
func (host *Host) stageSelectedSite(ctx context.Context, python, temporary, id string, source siteArchiveWorkspace, selection SiteBackupSelection) ([]string, error) {
	root, err := os.OpenRoot(host.directory)
	if err != nil {
		return nil, err
	}
	defer root.Close()
	target, err := siteTarget(root, selection.Target)
	if err != nil {
		return nil, err
	}
	finalRoot := filepath.Join(host.directory, target)
	stagedSource := filepath.Join(temporary, "source")
	if !slices.Contains(selection.Modules, "settings") {
		source.Credentials = nil
	}
	if err := stageSiteWorkspace(ctx, python, host.resources, stagedSource, finalRoot, filepath.Join(temporary, "source.zip"), source); err != nil {
		return nil, err
	}
	result, err := runSiteData(ctx, python, host.resources, map[string]any{
		"action": "select", "source": stagedSource, "final_root": finalRoot,
		"destination": filepath.Join(host.directory, ".migration-stage-"+id), "modules": selection.Modules,
	})
	return result.Directories, err
}

// runSiteData reuses Python's SQLite-aware snapshot and archive validation helper.
func runSiteData(ctx context.Context, python, resources string, request any) (siteSnapshotResult, error) {
	var result siteSnapshotResult
	input, err := json.Marshal(request)
	if err != nil {
		return result, err
	}
	defer clear(input)
	ctx, cancel := context.WithTimeout(ctx, 5*time.Minute)
	defer cancel()
	helper := filepath.Join(resources, "backend", "app", "infrastructure", "portable_data.py")
	cmd := command(ctx, python, "-I", "-B", "-X", "utf8", helper)
	cmd.Stdin = bytes.NewReader(input)
	output, err := cmd.Output()
	if err != nil || json.Unmarshal(output, &result) != nil || !result.OK {
		return result, errors.New("迁移资料检查失败，请检查数据库版本、文件和大小限制")
	}
	return result, nil
}

// readBoundedFile rejects oversized input before and during reads.
func readBoundedFile(path string, limit int64) ([]byte, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Size() > limit {
		return nil, errors.New("文件无效或超过大小限制")
	}
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if err != nil || int64(len(data)) > limit {
		return nil, errors.New("文件读取失败或超过大小限制")
	}
	return data, nil
}

// readSiteWorkspace collects one account's files and decrypts only this app's Wails credentials.
func readSiteWorkspace(ctx context.Context, python, resources, source, archive string, limit int64) (siteArchiveWorkspace, error) {
	var workspace siteArchiveWorkspace
	result, err := runSiteData(ctx, python, resources, map[string]string{"action": "snapshot", "source": source, "output": archive})
	if err != nil {
		return workspace, err
	}
	workspace.Zip, err = readBoundedFile(archive, limit)
	if err != nil {
		return workspace, err
	}
	workspace.Credentials = make(map[string]string, len(result.Credentials))
	for id, encrypted := range result.Credentials {
		if !connectionID.MatchString(id) || !strings.HasPrefix(encrypted, credentialFormat) {
			return workspace, errors.New("存在旧版或无效模型密钥，请先在原应用导出整站备份")
		}
		value, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(encrypted, credentialFormat))
		if err != nil {
			return workspace, errors.New("模型密钥资料无效")
		}
		cleartext, err := credentialBytes(value, false)
		if err != nil {
			return workspace, errors.New("存在本机无法解锁的模型密钥")
		}
		workspace.Credentials[id] = string(cleartext)
		clear(cleartext)
	}
	return workspace, nil
}

// buildSiteArchive snapshots every registered workspace, including accounts that have never logged in.
func (host *Host) buildSiteArchive(ctx context.Context, python, temporary, password string) ([]byte, error) {
	registry, err := readAccounts(host.directory)
	if err != nil {
		return nil, err
	}
	if !validAccountRegistry(registry) {
		return nil, errors.New("请先完成管理员账户设置")
	}
	workspaces := make(map[string]siteArchiveWorkspace, len(registry.Accounts))
	remaining := int64(siteArchivePayloadLimit)
	for _, account := range registry.Accounts {
		source := host.directory
		if account.ID != "legacy" {
			source, err = host.accountDirectory(account.ID)
			if err != nil {
				return nil, err
			}
			if err := host.restoreStagedAccount(account.ID, source); err != nil {
				return nil, err
			}
			owned, err := checkedDirectory(source)
			if err != nil {
				return nil, err
			}
			if !owned {
				workspaces[account.ID] = siteArchiveWorkspace{}
				continue
			}
		}
		file := filepath.Join(temporary, account.ID+".zip")
		workspace, err := readSiteWorkspace(ctx, python, host.resources, source, file, remaining)
		if err != nil {
			return nil, fmt.Errorf("账户 %s 的资料导出失败：%w", account.Username, err)
		}
		remaining -= int64(len(workspace.Zip))
		workspaces[account.ID] = workspace
	}
	return sealSiteArchive(registry, workspaces, password)
}

// stageSiteWorkspace imports one authenticated account archive and re-encrypts its model keys.
func stageSiteWorkspace(ctx context.Context, python, resources, destination, finalRoot, zipPath string, workspace siteArchiveWorkspace) error {
	credentials := make(map[string]string, len(workspace.Credentials))
	for id, key := range workspace.Credentials {
		protected, err := credentialBytes([]byte(key), true)
		if err != nil {
			return err
		}
		credentials[id] = credentialFormat + base64.StdEncoding.EncodeToString(protected)
	}
	if err := os.WriteFile(zipPath, workspace.Zip, 0600); err != nil {
		return err
	}
	defer os.Remove(zipPath)
	_, err := runSiteData(ctx, python, resources, struct {
		Action      string            `json:"action"`
		Archive     string            `json:"archive"`
		Destination string            `json:"destination"`
		FinalRoot   string            `json:"final_root"`
		Credentials map[string]string `json:"credentials"`
	}{"stage", zipPath, destination, finalRoot, credentials})
	return err
}

// stageWholeSite builds the full replacement tree before any live data is moved.
func (host *Host) stageWholeSite(ctx context.Context, python, temporary, id string, archive siteArchive) error {
	if !shortHex.MatchString(id) || !validAccountRegistry(archive.Registry) {
		return siteArchiveInvalid
	}
	stage := filepath.Join(host.directory, ".migration-stage-"+id)
	if err := stageSiteWorkspace(ctx, python, host.resources, stage, host.directory, filepath.Join(temporary, "legacy.zip"), archive.Workspaces["legacy"]); err != nil {
		return err
	}
	for _, account := range archive.Registry.Accounts {
		workspace := archive.Workspaces[account.ID]
		if account.ID == "legacy" || len(workspace.Zip) == 0 {
			continue
		}
		destination, err := host.accountDirectory(account.ID)
		if err != nil {
			return err
		}
		if err := stageSiteWorkspace(ctx, python, host.resources, filepath.Join(stage, "accounts", account.ID),
			destination, filepath.Join(temporary, account.ID+".zip"), workspace); err != nil {
			return fmt.Errorf("账户 %s 的资料校验失败：%w", account.Username, err)
		}
	}
	registry := archive.Registry
	binding, err := randomHex(32)
	if err != nil {
		return err
	}
	registry.Binding = binding
	return saveAccounts(stage, registry)
}
