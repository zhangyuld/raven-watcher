package main

import (
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"slices"
)

const siteJournalName = ".migration-journal.json"

var siteIncomingNames = []string{
	siteDatabase, "attachments", "knowledge", "memory", "tools", "skills", "workspaces", "accounts.json", "accounts",
}

var siteExistingNames = append(slices.Clone(siteIncomingNames),
	siteDatabase+"-wal", siteDatabase+"-shm", "credential.bin", "migration.json")

type siteJournal struct {
	ID        string   `json:"id"`
	Stage     string   `json:"stage"`
	Originals []string `json:"originals"`
	Incoming  []string `json:"incoming"`
	Phase     string   `json:"phase"`
	Site      bool     `json:"site"`
	Target    string   `json:"target,omitempty"`
}

// siteTarget keeps recovery paths within an initialized, owned account workspace.
func siteTarget(root *os.Root, id string) (string, error) {
	if id == "" || id == "legacy" {
		return "", nil
	}
	if !shortHex.MatchString(id) {
		return "", errors.New("目标账号无效")
	}
	directory, err := filepath.EvalSymlinks(root.Name())
	if err != nil {
		return "", err
	}
	target := filepath.Join("accounts", id)
	for _, name := range []string{"accounts", target} {
		path := filepath.Join(directory, name)
		if exists, err := checkedDirectory(path); err != nil || !exists {
			return "", errors.New("目标账号数据目录无效")
		}
	}
	return target, nil
}

// validSiteNames rejects duplicate entries and any path outside the migration allowlist.
func validSiteNames(names, allowed []string) bool {
	seen := make(map[string]bool, len(names))
	for _, name := range names {
		if seen[name] || !slices.Contains(allowed, name) {
			return false
		}
		seen[name] = true
	}
	return true
}

// siteEntry checks an owned path without following symlinks.
func siteEntry(root *os.Root, name string) (bool, error) {
	info, err := root.Lstat(name)
	if os.IsNotExist(err) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if !info.IsDir() && !info.Mode().IsRegular() {
		return false, errors.New("迁移路径包含链接或特殊文件")
	}
	return true, nil
}

// recoverSite rolls back an interrupted replacement before the database may be opened again.
func recoverSite(directory string) error {
	root, err := os.OpenRoot(directory)
	if err != nil {
		return err
	}
	defer root.Close()
	file, err := root.Open(siteJournalName)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	raw, err := io.ReadAll(io.LimitReader(file, 8193))
	_ = file.Close()
	var journal siteJournal
	if err != nil || len(raw) > 8192 || json.Unmarshal(raw, &journal) != nil || journal.Site == (journal.Target != "") ||
		!shortHex.MatchString(journal.ID) || journal.Stage != ".migration-stage-"+journal.ID ||
		(journal.Phase != "replacing" && journal.Phase != "committed") ||
		!validSiteNames(journal.Originals, siteExistingNames) || !validSiteNames(journal.Incoming, siteIncomingNames) {
		return errors.New("整站迁移恢复日志无效")
	}
	target, err := siteTarget(root, journal.Target)
	if err != nil || (journal.Target != "" && (slices.Contains(journal.Originals, "accounts") || slices.Contains(journal.Originals, "accounts.json") || slices.Contains(journal.Incoming, "accounts") || slices.Contains(journal.Incoming, "accounts.json"))) {
		return errors.New("迁移恢复目标无效")
	}
	backup := ".migration-backup-" + journal.ID
	for _, name := range []string{journal.Stage, backup} {
		if _, err := siteEntry(root, name); err != nil {
			return err
		}
	}
	if journal.Phase == "replacing" {
		for _, name := range journal.Incoming {
			saved, err := siteEntry(root, filepath.Join(backup, name))
			if err != nil {
				return err
			}
			if saved || !slices.Contains(journal.Originals, name) {
				if err := root.RemoveAll(filepath.Join(target, name)); err != nil {
					return err
				}
			}
		}
		for _, name := range journal.Originals {
			source := filepath.Join(backup, name)
			saved, err := siteEntry(root, source)
			if err != nil {
				return err
			}
			if saved {
				if err := root.Rename(source, filepath.Join(target, name)); err != nil {
					return err
				}
			}
		}
	}
	if err := root.RemoveAll(journal.Stage); err != nil {
		return err
	}
	return root.Remove(siteJournalName)
}

// installSite swaps validated data while the workers are offline and keeps the original recovery copy.
func installSite(directory, id string, verify func() error) (string, error) {
	return installSiteSelection(directory, id, "", nil, false, verify)
}

// installSiteSelection replaces either the full site or the selected workspace entries.
func installSiteSelection(directory, id, account string, directories []string, settings bool, verify func() error) (string, error) {
	if !shortHex.MatchString(id) {
		return "", errors.New("整站迁移事务标识无效")
	}
	root, err := os.OpenRoot(directory)
	if err != nil {
		return "", err
	}
	defer root.Close()
	target, err := siteTarget(root, account)
	if err != nil {
		return "", err
	}
	journalPath := filepath.Join(directory, siteJournalName)
	if exists, err := siteEntry(root, siteJournalName); err != nil || exists {
		return "", errors.New("已有迁移事务待恢复")
	}
	journal := siteJournal{ID: id, Stage: ".migration-stage-" + id, Phase: "replacing", Site: account == "", Target: account}
	existing, incoming := siteExistingNames, siteIncomingNames
	if account != "" {
		if !validSiteNames(directories, siteIncomingNames[1:7]) {
			return "", errors.New("模块迁移范围无效")
		}
		incoming = append([]string{siteDatabase}, directories...)
		existing = append(slices.Clone(incoming), siteDatabase+"-wal", siteDatabase+"-shm")
		if settings {
			existing = append(existing, "credential.bin")
		}
	}
	backup := ".migration-backup-" + id
	if exists, err := siteEntry(root, journal.Stage); err != nil || !exists {
		return "", errors.New("缺少已验证的迁移暂存目录")
	}
	for _, name := range existing {
		exists, err := siteEntry(root, filepath.Join(target, name))
		if err != nil {
			return "", err
		}
		if exists {
			journal.Originals = append(journal.Originals, name)
		}
	}
	for _, name := range incoming {
		exists, err := siteEntry(root, filepath.Join(journal.Stage, name))
		if err != nil {
			return "", err
		}
		if exists {
			journal.Incoming = append(journal.Incoming, name)
		}
	}
	if !slices.Contains(journal.Incoming, siteDatabase) || (journal.Site && !slices.Contains(journal.Incoming, "accounts.json")) {
		return "", siteArchiveInvalid
	}
	if err := root.Mkdir(backup, 0700); err != nil {
		return "", err
	}
	if err := writeStateFile(journalPath, journal); err != nil {
		return "", err
	}
	recoverFailure := func(err error) (string, error) {
		return "", errors.Join(err, recoverSite(directory))
	}
	for _, name := range journal.Originals {
		if err := root.Rename(filepath.Join(target, name), filepath.Join(backup, name)); err != nil {
			return recoverFailure(err)
		}
	}
	for _, name := range journal.Incoming {
		if err := root.Rename(filepath.Join(journal.Stage, name), filepath.Join(target, name)); err != nil {
			return recoverFailure(err)
		}
	}
	if err := verify(); err != nil {
		return recoverFailure(err)
	}
	journal.Phase = "committed"
	if err := writeStateFile(journalPath, journal); err != nil {
		return recoverFailure(err)
	}
	return filepath.Join(directory, backup), recoverSite(directory)
}
