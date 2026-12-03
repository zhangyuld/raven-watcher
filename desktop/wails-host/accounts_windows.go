package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
	"unicode/utf16"

	"golang.org/x/crypto/scrypt"
)

type PublicAccount struct {
	ID                string `json:"id"`
	Username          string `json:"username"`
	Name              string `json:"name"`
	Admin             bool   `json:"admin"`
	ModerationEnabled bool   `json:"moderationEnabled"`
}

type persistedAccount struct {
	ID                string `json:"id"`
	Username          string `json:"username"`
	Name              string `json:"name"`
	Admin             bool   `json:"admin"`
	ModerationEnabled *bool  `json:"moderationEnabled,omitempty"`
	Salt              string `json:"salt"`
	Hash              string `json:"hash"`
	Revision          string `json:"revision"`
}

type accountRegistry struct {
	Version  int                `json:"version"`
	Binding  string             `json:"binding"`
	Accounts []persistedAccount `json:"accounts"`
}

type localSession struct {
	account  PublicAccount
	revision string
	token    string
}

type AccountState struct {
	Setup           bool           `json:"setup"`
	DefaultUsername string         `json:"defaultUsername"`
	WorkspaceURL    string         `json:"workspaceUrl"`
	Account         *PublicAccount `json:"account"`
}

type AccountLogin struct {
	Username string `json:"username"`
	Password string `json:"password"`
	Name     string `json:"name"`
}

type AccountLoginResult struct {
	Account      PublicAccount `json:"account"`
	WorkspaceURL string        `json:"workspaceUrl"`
}

var accountID = regexp.MustCompile(`^(legacy|[a-f0-9]{32})$`)
var accountName = regexp.MustCompile(`^[A-Za-z0-9_]{3,32}$`)
var shortHex = regexp.MustCompile(`^[a-f0-9]{32}$`)
var longHex = regexp.MustCompile(`^[a-f0-9]{64}$`)

const ownerName = "ravenAdmin"

// readAccounts validates the existing registry format before allowing an account to claim data.
func readAccounts(directory string) (accountRegistry, error) {
	raw, err := os.ReadFile(filepath.Join(directory, "accounts.json"))
	if os.IsNotExist(err) {
		return accountRegistry{Version: 1}, nil
	}
	var registry accountRegistry
	invalid := errors.New("账户文件损坏，请从备份恢复，不能重新认领数据")
	if err != nil || json.Unmarshal(raw, &registry) != nil || !validAccountRegistry(registry) {
		return registry, invalid
	}
	return registry, nil
}

// validAccountRegistry verifies the same identity and credential rules for live and backed-up accounts.
func validAccountRegistry(registry accountRegistry) bool {
	if registry.Version != 1 || !longHex.MatchString(registry.Binding) {
		return false
	}
	ids, names, owner := map[string]bool{}, map[string]bool{}, false
	for _, account := range registry.Accounts {
		name := strings.ToLower(account.Username)
		if ids[account.ID] || names[name] || !accountID.MatchString(account.ID) || !accountName.MatchString(account.Username) ||
			!shortHex.MatchString(account.Salt) || !shortHex.MatchString(account.Revision) || !longHex.MatchString(account.Hash) {
			return false
		}
		ids[account.ID], names[name] = true, true
		owner = owner || (account.ID == "legacy" && account.Admin)
	}
	return owner
}

// randomHex returns an unpredictable account ID, salt or session token.
func randomHex(size int) (string, error) {
	value := make([]byte, size)
	_, err := rand.Read(value)
	return hex.EncodeToString(value), err
}

// passwordKey uses the existing registry's scrypt parameters and UTF-8 salt representation.
func passwordKey(password, salt string) ([]byte, error) {
	return scrypt.Key([]byte(password), []byte(salt), 16384, 8, 1, 32)
}

// setPassword replaces an account's credential and invalidates its previous revisions.
func (account *persistedAccount) setPassword(password string) error {
	if size := len(utf16.Encode([]rune(password))); size < 6 || size > 12 {
		return errors.New("密码需为 6–12 个字符")
	}
	salt, err := randomHex(16)
	if err != nil {
		return err
	}
	revision, err := randomHex(16)
	if err != nil {
		return err
	}
	hash, err := passwordKey(password, salt)
	if err != nil {
		return err
	}
	account.Salt, account.Hash, account.Revision = salt, hex.EncodeToString(hash), revision
	return nil
}

// matchesPassword compares a derived key against the account's stored credential.
func (account persistedAccount) matchesPassword(password string) bool {
	key, err := passwordKey(password, account.Salt)
	expected, _ := hex.DecodeString(account.Hash)
	return err == nil && subtle.ConstantTimeCompare(key, expected) == 1
}

// displayName normalizes optional nicknames using the registry's length limit.
func displayName(name, username string) string {
	name = strings.TrimSpace(name)
	if name == "" {
		return username
	}
	length := 0
	for index, char := range name {
		length++
		if char > 0xffff {
			length++
		}
		if length > 80 {
			return name[:index]
		}
	}
	return name
}

// saveAccounts publishes a complete replacement in the same filesystem.
func saveAccounts(directory string, registry accountRegistry) error {
	return writeStateFile(filepath.Join(directory, "accounts.json"), registry)
}

// writeStateFile publishes a complete JSON replacement in the same filesystem.
func writeStateFile(path string, value any) error {
	raw, err := json.Marshal(value)
	if err != nil {
		return err
	}
	temp, err := os.CreateTemp(filepath.Dir(path), filepath.Base(path)+"-*.tmp")
	if err != nil {
		return err
	}
	defer os.Remove(temp.Name())
	_, writeErr := temp.Write(raw)
	if err := errors.Join(writeErr, temp.Sync(), temp.Close()); err != nil {
		return err
	}
	return os.Rename(temp.Name(), path)
}

// accountPublic drops all secret material before exposing an identity to Vue.
func accountPublic(account persistedAccount) PublicAccount {
	moderation := !account.Admin
	if account.ModerationEnabled != nil {
		moderation = *account.ModerationEnabled
	}
	return PublicAccount{account.ID, account.Username, account.Name, account.Admin, moderation}
}

// makeOwner enrolls the first account after committing a consistent copy of the database.
func (host *Host) makeOwner(input AccountLogin, python string) (accountRegistry, error) {
	if input.Username != ownerName {
		return accountRegistry{}, errors.New("首次账户必须为 ravenAdmin")
	}
	owner := persistedAccount{ID: "legacy", Username: ownerName, Name: displayName(input.Name, ownerName), Admin: true}
	if err := owner.setPassword(input.Password); err != nil {
		return accountRegistry{}, err
	}
	binding, err := randomHex(32)
	if err != nil {
		return accountRegistry{}, err
	}
	database := filepath.Join(host.directory, "raven-watcher.sqlite3")
	backupDir := filepath.Join(host.directory, "account-backups", owner.Revision)
	if err := os.MkdirAll(backupDir, 0700); err != nil {
		return accountRegistry{}, err
	}
	const backupCode = `import sqlite3,sys; from pathlib import Path; a=sqlite3.connect(Path(sys.argv[1]).as_uri()+"?mode=ro",uri=True); b=sqlite3.connect(sys.argv[2]); a.backup(b); assert b.execute("PRAGMA integrity_check").fetchone()[0]=="ok"; b.close(); a.close()`
	if _, err := runPython(context.Background(), 45*time.Second, python, "-I", "-c", backupCode, database, filepath.Join(backupDir, "raven-watcher.sqlite3")); err != nil {
		return accountRegistry{}, errors.New("本地数据备份失败，尚未创建账户")
	}
	for _, name := range []string{"attachments", "knowledge", "memory", "tools", "skills", "workspaces"} {
		source := filepath.Join(host.directory, name)
		info, err := os.Lstat(source)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil || !info.IsDir() || os.CopyFS(filepath.Join(backupDir, name), os.DirFS(source)) != nil {
			return accountRegistry{}, errors.New("本地资料备份失败，尚未创建账户")
		}
	}
	registry := accountRegistry{Version: 1, Binding: binding, Accounts: []persistedAccount{owner}}
	return registry, saveAccounts(host.directory, registry)
}

// AccountState exposes enrollment status and the current local session to Wails.
func (host *Host) AccountState() (AccountState, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	registry, err := readAccounts(host.directory)
	if err != nil {
		return AccountState{}, err
	}
	state := AccountState{Setup: len(registry.Accounts) == 0, DefaultUsername: ownerName, WorkspaceURL: "/workspace"}
	if session := host.validSession(registry); session != nil {
		account := session.account
		state.Account = &account
	}
	return state, nil
}

// validSession rejects stale revisions, including an account removed or modified on disk.
func (host *Host) validSession(registry accountRegistry) *localSession {
	if host.session != nil {
		for _, account := range registry.Accounts {
			if account.ID == host.session.account.ID && account.Revision == host.session.revision {
				current := *host.session
				current.account = accountPublic(account)
				return &current
			}
		}
		host.session = nil
	}
	return nil
}

// AccountLogin authenticates a local account and creates a renderer-only token.
func (host *Host) AccountLogin(input AccountLogin) (AccountLoginResult, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	host.mu.Lock()
	python, process, maintenance := host.python, host.process, host.maintenance
	host.mu.Unlock()
	if maintenance || process == nil || !processRunning(process) || host.ctx.Err() != nil {
		return AccountLoginResult{}, errors.New("主机后端尚未就绪")
	}
	if len(input.Password) > 1024 {
		return AccountLoginResult{}, errors.New("用户名或密码错误")
	}
	registry, err := readAccounts(host.directory)
	if err != nil {
		return AccountLoginResult{}, err
	}
	if len(registry.Accounts) == 0 {
		registry, err = host.makeOwner(input, python)
		if err != nil {
			return AccountLoginResult{}, err
		}
	}
	account, ok := registry.authenticate(input)
	if !ok {
		return AccountLoginResult{}, errors.New("用户名或密码错误")
	}
	if account.ID != "legacy" {
		if err := host.startSecondary(account.ID, python); err != nil {
			return AccountLoginResult{}, err
		}
	}
	token, err := randomHex(32)
	if err != nil {
		return AccountLoginResult{}, err
	}
	public := accountPublic(account)
	host.session = &localSession{account: public, revision: account.Revision, token: token}
	return AccountLoginResult{Account: public, WorkspaceURL: "/workspace"}, nil
}

// authenticate verifies stored credentials without distinguishing missing users from invalid passwords.
func (registry accountRegistry) authenticate(input AccountLogin) (persistedAccount, bool) {
	account := persistedAccount{Salt: "unregistered-account"}
	if len(input.Password) > 1024 {
		return account, false
	}
	for _, entry := range registry.Accounts {
		if strings.EqualFold(entry.Username, strings.TrimSpace(input.Username)) {
			account = entry
			break
		}
	}
	return account, account.matchesPassword(input.Password)
}

// startSecondary lazily launches one isolated worker per account. The caller holds accountMu.
func (host *Host) startSecondary(id, python string) error {
	if existing := host.secondary[id]; existing != nil && processRunning(existing) {
		return nil
	}
	directory, err := host.accountDirectory(id)
	if err != nil {
		return err
	}
	if err := host.restoreStagedAccount(id, directory); err != nil {
		return err
	}
	if err := os.MkdirAll(directory, 0700); err != nil {
		return err
	}
	owned, err := checkedDirectory(directory)
	if err != nil || !owned {
		return errors.New("账户数据目录不可用或越界")
	}
	process, err := startBackend(host.ctx, host.resources, directory, host.directory, id, python, host.notices)
	if err != nil {
		return err
	}
	restoreConnectionKeys(host.ctx, process)
	if host.secondary == nil {
		host.secondary = make(map[string]*backendProcess)
	}
	host.secondary[id] = process
	return nil
}

// stopSecondary drains account workers without holding the registry lock.
func (host *Host) stopSecondary() {
	host.accountMu.Lock()
	processes := host.secondary
	host.secondary, host.session = nil, nil
	host.accountMu.Unlock()
	var done sync.WaitGroup
	for _, process := range processes {
		done.Go(process.stop)
	}
	done.Wait()
}

// accountDirectory derives a workspace path from the validated registry ID.
func (host *Host) accountDirectory(id string) (string, error) {
	if !shortHex.MatchString(id) {
		return "", errors.New("账户标识无效")
	}
	root, err := filepath.EvalSymlinks(host.directory)
	if err != nil {
		return "", err
	}
	parent := filepath.Join(root, "accounts")
	if _, err := os.Lstat(parent); err == nil {
		real, err := filepath.EvalSymlinks(parent)
		if err != nil || !strings.EqualFold(real, parent) {
			return "", errors.New("账户父目录越界")
		}
	} else if !os.IsNotExist(err) {
		return "", err
	}
	return filepath.Join(parent, id), nil
}

// AccountLogout revokes the renderer token immediately without interrupting the local service.
func (host *Host) AccountLogout() string {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	host.session = nil
	return "/workspace"
}

type AccountCreateInput struct {
	Username          string `json:"username"`
	Password          string `json:"password"`
	Name              string `json:"name"`
	ModerationEnabled *bool  `json:"moderationEnabled"`
}

// AccountCreate adds a non-admin identity whose backend starts on its first login.
func (host *Host) AccountCreate(input AccountCreateInput) (PublicAccount, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	registry, _, err := host.accountForChange(true)
	if err != nil {
		return PublicAccount{}, err
	}
	username := strings.TrimSpace(input.Username)
	if !accountName.MatchString(username) {
		return PublicAccount{}, errors.New("用户名为 3–32 位字母、数字或下划线")
	}
	for _, account := range registry.Accounts {
		if strings.EqualFold(account.Username, username) {
			return PublicAccount{}, errors.New("用户名已存在")
		}
	}
	id, err := randomHex(16)
	if err != nil {
		return PublicAccount{}, err
	}
	account := persistedAccount{ID: id, Username: username, Name: displayName(input.Name, username), ModerationEnabled: input.ModerationEnabled}
	if err := account.setPassword(input.Password); err != nil {
		return PublicAccount{}, err
	}
	registry.Accounts = append(registry.Accounts, account)
	return accountPublic(account), saveAccounts(host.directory, registry)
}

type AccountUpdateInput struct {
	Name            string `json:"name"`
	CurrentPassword string `json:"currentPassword"`
	Password        string `json:"password"`
}

// AccountUpdate changes the signed-in account's profile and verifies its current password before rotation.
func (host *Host) AccountUpdate(input AccountUpdateInput) (PublicAccount, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	registry, session, err := host.accountForChange(false)
	if err != nil {
		return PublicAccount{}, err
	}
	return host.editAccount(registry, session.account.ID, func(account *persistedAccount) error {
		account.Name = displayName(input.Name, account.Username)
		if input.Password == "" {
			return nil
		}
		if len(input.CurrentPassword) > 1024 || !account.matchesPassword(input.CurrentPassword) {
			return errors.New("当前密码错误")
		}
		return account.setPassword(input.Password)
	})
}

type AccountRenameInput struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

// AccountRename lets a local administrator edit an account's display name.
func (host *Host) AccountRename(input AccountRenameInput) (PublicAccount, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	registry, _, err := host.accountForChange(true)
	if err != nil {
		return PublicAccount{}, err
	}
	name := strings.TrimSpace(input.Name)
	if size := len(utf16.Encode([]rune(name))); size < 1 || size > 80 {
		return PublicAccount{}, errors.New("昵称须为 1–80 个字符")
	}
	return host.editAccount(registry, input.ID, func(account *persistedAccount) error {
		account.Name = name
		return nil
	})
}

type AccountModerationInput struct {
	ID      string `json:"id"`
	Enabled *bool  `json:"enabled"`
}

// AccountModeration persists the policy read by Python for the selected account.
func (host *Host) AccountModeration(input AccountModerationInput) (PublicAccount, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	registry, _, err := host.accountForChange(true)
	if err != nil {
		return PublicAccount{}, err
	}
	if input.Enabled == nil {
		return PublicAccount{}, errors.New("内容校验开关无效")
	}
	return host.editAccount(registry, input.ID, func(account *persistedAccount) error {
		account.ModerationEnabled = input.Enabled
		return nil
	})
}

type AccountDeleteInput struct {
	ID        string `json:"id"`
	EraseData *bool  `json:"eraseData"`
}

type AccountDeleteResult struct {
	DataRemoved   bool    `json:"dataRemoved"`
	Archive       *string `json:"archive"`
	CleanupFailed bool    `json:"cleanupFailed"`
}

// AccountDelete revokes a secondary account, then retains or erases its isolated files.
func (host *Host) AccountDelete(input AccountDeleteInput) (AccountDeleteResult, error) {
	host.accountMu.Lock()
	defer host.accountMu.Unlock()
	var result AccountDeleteResult
	registry, _, err := host.accountForChange(true)
	if err != nil {
		return result, err
	}
	if !shortHex.MatchString(input.ID) || input.EraseData == nil {
		return result, errors.New("无权删除此账户或未选择数据处理方式")
	}
	index := -1
	for i, account := range registry.Accounts {
		if account.ID == input.ID {
			index = i
			break
		}
	}
	if index < 0 {
		return result, errors.New("账户不存在")
	}
	source, err := host.accountDirectory(input.ID)
	if err != nil {
		return result, err
	}
	if err := host.restoreStagedAccount(input.ID, source); err != nil {
		return result, err
	}
	if process := host.secondary[input.ID]; process != nil {
		process.stop()
		if processRunning(process) {
			return result, errors.New("账户后端未退出，无法归档")
		}
		delete(host.secondary, input.ID)
	}
	archive := accountArchive(source, input.ID)
	moved, err := checkedDirectory(source)
	if err != nil {
		return result, err
	}
	if moved {
		if err := os.Rename(source, archive); err != nil {
			return result, err
		}
	}
	registry.Accounts = append(registry.Accounts[:index], registry.Accounts[index+1:]...)
	if err := saveAccounts(host.directory, registry); err != nil {
		if moved {
			err = errors.Join(err, os.Rename(archive, source))
		}
		return result, err
	}
	if !moved {
		result.DataRemoved = *input.EraseData
		return result, nil
	}
	result.Archive = &archive
	if *input.EraseData {
		owned, err := checkedDirectory(archive)
		if err != nil || !owned || os.RemoveAll(archive) != nil {
			result.CleanupFailed = true
			return result, nil
		}
		result.Archive, result.DataRemoved = nil, true
	}
	return result, nil
}

// accountArchive computes the staging directory beside the account folders.
func accountArchive(source, id string) string {
	return filepath.Join(filepath.Dir(filepath.Dir(source)), ".account-archive-"+id)
}

// restoreStagedAccount repairs an interrupted removal while the account is still registered.
func (host *Host) restoreStagedAccount(id, source string) error {
	archive := accountArchive(source, id)
	exists, err := checkedDirectory(archive)
	if err != nil || !exists {
		return err
	}
	exists, err = checkedDirectory(source)
	if err != nil || exists {
		return errors.New("账户数据归档冲突，请先检查账户目录")
	}
	if err := os.MkdirAll(filepath.Dir(source), 0700); err != nil {
		return err
	}
	return os.Rename(archive, source)
}

// checkedDirectory rejects reparse points and paths resolving outside the expected directory.
func checkedDirectory(directory string) (bool, error) {
	info, err := os.Lstat(directory)
	if os.IsNotExist(err) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	real, err := filepath.EvalSymlinks(directory)
	if err != nil || !info.IsDir() || !strings.EqualFold(real, directory) {
		return false, errors.New("账户数据目录无效或越界")
	}
	return true, nil
}

// accountForChange resolves the current account under accountMu before reading or modifying the registry.
func (host *Host) accountForChange(admin bool) (accountRegistry, *localSession, error) {
	if host.siteMaintenance() {
		return accountRegistry{}, nil, errors.New("主机正在备份或恢复数据")
	}
	registry, err := readAccounts(host.directory)
	if err != nil {
		return registry, nil, err
	}
	session := host.validSession(registry)
	if session == nil {
		return registry, nil, errors.New("请先登录渡鸦")
	}
	if admin && !session.account.Admin {
		return registry, nil, errors.New("仅管理员可管理账户")
	}
	return registry, session, nil
}

// editAccount applies one validated edit and commits the registry before reporting success.
func (host *Host) editAccount(registry accountRegistry, id string, edit func(*persistedAccount) error) (PublicAccount, error) {
	for index := range registry.Accounts {
		account := &registry.Accounts[index]
		if account.ID != id {
			continue
		}
		if err := edit(account); err != nil {
			return PublicAccount{}, err
		}
		if err := saveAccounts(host.directory, registry); err != nil {
			return PublicAccount{}, err
		}
		return accountPublic(*account), nil
	}
	return PublicAccount{}, errors.New("账户不存在")
}
