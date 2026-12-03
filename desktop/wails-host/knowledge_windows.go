package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"golang.org/x/sys/windows"
)

var knowledgeLibraryID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,80}$`)

type knowledgeLibraryDirectory struct {
	ID        string `json:"id"`
	Directory string `json:"directory"`
}

// OpenKnowledgeFolder opens a registered directory for the signed-in account.
func (host *Host) OpenKnowledgeFolder(identity string) error {
	session, process, err := host.authorizedRuntime()
	if err != nil {
		return err
	}
	account := host.directory
	if session.account.ID != "legacy" {
		account, err = host.accountDirectory(session.account.ID)
		if err != nil {
			return err
		}
	}
	target, err := knowledgeFolder(host.ctx, process, account, identity)
	if err != nil {
		return err
	}
	if current, _, err := host.authorizedRuntime(); err != nil || current.token != session.token {
		return errors.New("账户已切换，请重新打开知识库目录")
	}
	path, err := windows.UTF16PtrFromString(target)
	if err != nil {
		return errors.New("知识库目录无效")
	}
	if err := windows.ShellExecute(0, nil, path, nil, nil, windows.SW_SHOWNORMAL); err != nil {
		return errors.New("无法打开知识库目录，请检查目录权限")
	}
	return nil
}

// knowledgeFolder resolves a backend-registered library inside the account's knowledge root.
func knowledgeFolder(ctx context.Context, process *backendProcess, account, identity string) (string, error) {
	if !knowledgeLibraryID.MatchString(identity) {
		return "", errors.New("知识库标识无效")
	}
	raw, err := backendJSON(ctx, process, http.MethodGet, "/knowledge/libraries", nil)
	if err != nil {
		return "", err
	}
	var libraries []knowledgeLibraryDirectory
	if err := json.Unmarshal(raw, &libraries); err != nil {
		return "", errors.New("知识库目录列表无效")
	}
	for _, library := range libraries {
		if library.ID == identity && library.Directory != "" {
			return checkedKnowledgeFolder(account, library.Directory)
		}
	}
	return "", errors.New("知识库目录不存在")
}

// checkedKnowledgeFolder rejects missing, linked and out-of-account directories.
func checkedKnowledgeFolder(account, directory string) (string, error) {
	accountRoot, err := filepath.Abs(account)
	if err != nil || !filepath.IsAbs(directory) {
		return "", errors.New("知识库目录无效")
	}
	info, err := os.Lstat(accountRoot)
	if err != nil || !info.IsDir() {
		return "", errors.New("账户数据目录无效或越界")
	}
	resolvedAccount, err := filepath.EvalSymlinks(accountRoot)
	if err != nil {
		return "", errors.New("账户数据目录无效或越界")
	}
	root := filepath.Join(resolvedAccount, "knowledge")
	target := filepath.Clean(directory)
	relative, err := filepath.Rel(root, target)
	if err != nil || relative == "." || relative == ".." || strings.HasPrefix(relative, ".."+string(filepath.Separator)) {
		return "", errors.New("目录超出当前账户的知识库范围")
	}
	real, err := filepath.EvalSymlinks(target)
	if os.IsNotExist(err) {
		return "", errors.New("知识库目录已删除")
	}
	if err != nil {
		return "", errors.New("无法访问知识库目录，请检查目录权限")
	}
	if !strings.EqualFold(real, target) {
		return "", errors.New("知识库目录不能指向链接或联接点")
	}
	info, err = os.Stat(real)
	if err != nil || !info.IsDir() {
		return "", errors.New("知识库目录不可用")
	}
	return real, nil
}
