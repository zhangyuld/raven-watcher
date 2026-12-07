package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"regexp"
	goruntime "runtime"
	"strings"
	"unsafe"

	"github.com/wailsapp/wails/v2/pkg/runtime"
	"golang.org/x/sys/windows"
)

const credentialFormat = "raven-dpapi-v1:"

var connectionID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,80}$`)

type ConnectionInput struct {
	Connection map[string]any `json:"connection"`
	APIKey     string         `json:"apiKey"`
}

type WebInput struct {
	Settings map[string]any `json:"settings"`
}

type CredentialStatus struct {
	HasKey  bool   `json:"has_key"`
	Warning string `json:"warning"`
}

// credentialBytes encrypts or decrypts one value for the current Windows user using DPAPI.
func credentialBytes(input []byte, protect bool) ([]byte, error) {
	if len(input) == 0 || len(input) > 16384 {
		return nil, errors.New("模型密钥无效")
	}
	source := windows.DataBlob{Size: uint32(len(input)), Data: &input[0]}
	var output windows.DataBlob
	var err error
	if protect {
		err = windows.CryptProtectData(&source, nil, nil, 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &output)
	} else {
		err = windows.CryptUnprotectData(&source, nil, nil, 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &output)
	}
	goruntime.KeepAlive(input)
	if err != nil || output.Data == nil {
		return nil, errors.New("Windows 密钥存储不可用")
	}
	defer windows.LocalFree(windows.Handle(uintptr(unsafe.Pointer(output.Data))))
	return append([]byte(nil), unsafe.Slice(output.Data, output.Size)...), nil
}

// restoreConnectionKeys unlocks credentials written by Wails for this account's Python process.
func restoreConnectionKeys(ctx context.Context, process *backendProcess) {
	raw, err := backendJSON(ctx, process, http.MethodGet, "/session/credentials", nil)
	var keys map[string]string
	if err != nil || json.Unmarshal(raw, &keys) != nil {
		return
	}
	for id, ciphertext := range keys {
		if !connectionID.MatchString(id) || !strings.HasPrefix(ciphertext, credentialFormat) {
			continue
		}
		value, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(ciphertext, credentialFormat))
		if err != nil {
			continue
		}
		key, err := credentialBytes(value, false)
		if err != nil {
			continue
		}
		_, _ = backendJSON(ctx, process, http.MethodPut, "/session/credential", map[string]string{"connection_id": id, "api_key": string(key)})
	}
}

// checkedConnection creates a backend payload and keeps omitted credentials out of the update.
func checkedConnection(input ConnectionInput) (string, map[string]any, error) {
	id, _ := input.Connection["id"].(string)
	if !connectionID.MatchString(id) {
		return "", nil, errors.New("连接方案标识无效")
	}
	if len(input.APIKey) > 4096 || (input.APIKey != "" && strings.TrimSpace(input.APIKey) == "") {
		return "", nil, errors.New("模型密钥为空或过长")
	}
	payload := map[string]any{"connection": input.Connection}
	if input.APIKey != "" {
		payload["api_key"] = strings.TrimSpace(input.APIKey)
	}
	return id, payload, nil
}

// SaveConnection atomically updates the model profile and its optional DPAPI-encrypted credential.
func (host *Host) SaveConnection(input ConnectionInput) (json.RawMessage, error) {
	_, process, err := host.authorizedRuntime()
	if err != nil {
		return nil, err
	}
	return saveConnectionFor(host.ctx, process, input)
}

// saveConnectionFor shares encrypted credential writes across local and remote sessions.
func saveConnectionFor(ctx context.Context, process *backendProcess, input ConnectionInput) (json.RawMessage, error) {
	id, payload, err := checkedConnection(input)
	if err != nil {
		return nil, err
	}
	if key, ok := payload["api_key"].(string); ok {
		ciphertext, err := credentialBytes([]byte(key), true)
		if err != nil {
			return nil, err
		}
		payload["encrypted_api_key"] = credentialFormat + base64.StdEncoding.EncodeToString(ciphertext)
	}
	return backendJSON(ctx, process, http.MethodPut, "/connections/"+id, payload)
}

// connectionCommand tests a draft or lists live models without persisting the key.
func (host *Host) connectionCommand(input ConnectionInput, route string) (json.RawMessage, error) {
	_, process, err := host.authorizedRuntime()
	if err != nil {
		return nil, err
	}
	return runConnectionCommand(host.ctx, process, input, route)
}

// runConnectionCommand checks a model configuration without saving it.
func runConnectionCommand(ctx context.Context, process *backendProcess, input ConnectionInput, route string) (json.RawMessage, error) {
	_, payload, err := checkedConnection(input)
	if err != nil {
		return nil, err
	}
	return backendJSON(ctx, process, http.MethodPost, route, payload)
}

// TestConnection verifies the requested model profile.
func (host *Host) TestConnection(input ConnectionInput) (json.RawMessage, error) {
	return host.connectionCommand(input, "/connections/test")
}

// ListModels reads the upstream catalog for a draft profile.
func (host *Host) ListModels(input ConnectionInput) (json.RawMessage, error) {
	return host.connectionCommand(input, "/connections/models")
}

// CredentialStatus exposes availability and a recovery hint without exposing secrets.
func (host *Host) CredentialStatus(id string) (CredentialStatus, error) {
	_, process, err := host.authorizedRuntime()
	if err != nil {
		return CredentialStatus{}, err
	}
	return credentialStatusFor(host.ctx, process, id)
}

// credentialStatusFor reports key availability for the selected worker.
func credentialStatusFor(ctx context.Context, process *backendProcess, id string) (CredentialStatus, error) {
	var status CredentialStatus
	if !connectionID.MatchString(id) {
		return status, errors.New("连接方案标识无效")
	}
	raw, err := backendJSON(ctx, process, http.MethodGet, "/session/credentials/"+id+"/status", nil)
	if err != nil {
		return status, err
	}
	if err := json.Unmarshal(raw, &status); err != nil {
		return status, err
	}
	if !status.HasKey {
		raw, err := backendJSON(ctx, process, http.MethodGet, "/session/credentials", nil)
		var keys map[string]string
		if err == nil && json.Unmarshal(raw, &keys) == nil && keys[id] != "" {
			status.Warning = "已有模型密钥无法在 Wails 中解锁，请重新填写后保存。"
		}
	}
	return status, nil
}

// WebSettings saves or tests the existing backend search settings contract.
func (host *Host) webSettings(input WebInput, method, path string) (json.RawMessage, error) {
	_, process, err := host.authorizedRuntime()
	if err != nil {
		return nil, err
	}
	return backendJSON(host.ctx, process, method, path, input)
}

// SaveWebSettings applies the desktop search settings.
func (host *Host) SaveWebSettings(input WebInput) (json.RawMessage, error) {
	return host.webSettings(input, http.MethodPut, "/web/settings")
}

// TestWebSettings probes an unsaved search configuration.
func (host *Host) TestWebSettings(input WebInput) (json.RawMessage, error) {
	return host.webSettings(input, http.MethodPost, "/web/test")
}

// ChooseWorkspace opens the native directory picker for the authenticated owner.
func (host *Host) ChooseWorkspace() (string, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil {
		return "", err
	}
	if !session.account.Admin {
		return "", errors.New("仅管理员可选择工作区")
	}
	return runtime.OpenDirectoryDialog(host.ctx, runtime.OpenDialogOptions{Title: "选择工作区"})
}

// OpenSource sends a qualified HTTP(S) address to the system browser.
func (host *Host) OpenSource(value string) error {
	if _, _, err := host.authorizedRuntime(); err != nil {
		return err
	}
	address, err := url.Parse(value)
	if err != nil || len(value) > 4000 || address.Hostname() == "" || address.User != nil || (address.Scheme != "https" && address.Scheme != "http") {
		return errors.New("来源链接无效")
	}
	runtime.BrowserOpenURL(host.ctx, address.String())
	return nil
}

// OpenDataFolder opens this isolated workspace in Explorer.
func (host *Host) OpenDataFolder() error {
	session, _, err := host.authorizedRuntime()
	if err != nil {
		return err
	}
	directory := host.directory
	if session.account.ID != "legacy" {
		directory, err = host.accountDirectory(session.account.ID)
		if err != nil {
			return err
		}
	}
	info, err := os.Stat(directory)
	if errors.Is(err, os.ErrNotExist) {
		return errors.New("数据目录不存在")
	}
	if err != nil {
		return fmt.Errorf("无法访问数据目录：%w", err)
	}
	if !info.IsDir() {
		return errors.New("数据路径不是目录")
	}
	path, err := windows.UTF16PtrFromString(directory)
	if err != nil {
		return fmt.Errorf("数据目录路径无效：%w", err)
	}
	if current, _, err := host.authorizedRuntime(); err != nil || current.token != session.token {
		return errors.New("账户已切换，请重新打开数据目录")
	}
	if err := windows.ShellExecute(0, nil, path, nil, nil, windows.SW_SHOWNORMAL); err != nil {
		return fmt.Errorf("Windows 无法打开数据目录：%w", err)
	}
	return nil
}

// AccountList returns public account metadata only to the owner.
func (host *Host) AccountList() ([]PublicAccount, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil {
		return nil, err
	}
	if !session.account.Admin {
		return nil, errors.New("仅管理员可管理账户")
	}
	registry, err := readAccounts(host.directory)
	if err != nil {
		return nil, err
	}
	result := make([]PublicAccount, 0, len(registry.Accounts))
	for _, account := range registry.Accounts {
		result = append(result, accountPublic(account))
	}
	return result, nil
}
