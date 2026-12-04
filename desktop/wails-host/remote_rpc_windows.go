package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
)

type remoteRPC struct {
	Command string          `json:"command"`
	Params  json.RawMessage `json:"params"`
}

// rpc handles the browser's fixed model and search commands for its own account.
func (gateway *remoteGateway) rpc(w http.ResponseWriter, r *http.Request, identity remoteIdentity) {
	var input remoteRPC
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024*1024))
	if decoder.Decode(&input) != nil || decoder.Decode(new(any)) != io.EOF {
		writeWorkspaceError(w, http.StatusBadRequest, "远程操作参数无效")
		return
	}
	domain := ""
	switch input.Command {
	case "saveConnection":
		domain = "models"
	case "saveWebSettings":
		domain = "web"
	case "testConnection", "listModels", "credentialStatus", "testWebSettings":
	default:
		writeWorkspaceError(w, http.StatusForbidden, "远程访问不支持此操作")
		return
	}
	process, err := gateway.auth.host.remoteProcess(identity)
	if err != nil {
		writeWorkspaceError(w, http.StatusServiceUnavailable, "账户后端暂不可用")
		return
	}
	if domain != "" {
		gateway.settings.Lock()
		defer gateway.settings.Unlock()
		revisions, err := currentRemoteRevisions(r.Context(), process)
		if err != nil {
			writeWorkspaceError(w, http.StatusBadGateway, "无法读取本地设置")
			return
		}
		if r.Header.Get("X-Raven-Revision") != revisions[domain] {
			writeWorkspaceError(w, http.StatusConflict, "设置已在其他设备修改，请保留草稿并重新加载后再保存")
			return
		}
	}
	value, err := input.run(r.Context(), process)
	if err != nil {
		var failure *backendJSONError
		if input.Command == "testConnection" && errors.As(err, &failure) &&
			(failure.status == http.StatusBadRequest || failure.status == http.StatusBadGateway) {
			writeWorkspaceError(w, failure.status, failure.detail)
			return
		}
		writeWorkspaceError(w, http.StatusBadRequest, "远程操作失败，请检查配置后重试")
		return
	}
	if domain != "" {
		if revisions, err := currentRemoteRevisions(r.Context(), process); err == nil {
			w.Header().Set("X-Raven-Revision", revisions[domain])
		}
	}
	writeRemoteJSON(w, value)
}

// run dispatches only validated fixed routes and never returns credential contents.
func (input remoteRPC) run(ctx context.Context, process *backendProcess) (any, error) {
	invalid := errors.New("远程操作参数无效")
	switch input.Command {
	case "saveConnection", "testConnection", "listModels":
		var params ConnectionInput
		if json.Unmarshal(input.Params, &params) != nil {
			return nil, invalid
		}
		switch input.Command {
		case "saveConnection":
			return saveConnectionFor(ctx, process, params)
		case "testConnection":
			return runConnectionCommand(ctx, process, params, "/connections/test")
		default:
			return runConnectionCommand(ctx, process, params, "/connections/models")
		}
	case "credentialStatus":
		var params struct {
			ConnectionID string `json:"connectionId"`
		}
		if json.Unmarshal(input.Params, &params) != nil {
			return nil, invalid
		}
		return credentialStatusFor(ctx, process, params.ConnectionID)
	case "saveWebSettings", "testWebSettings":
		var params WebInput
		if json.Unmarshal(input.Params, &params) != nil || params.Settings == nil {
			return nil, invalid
		}
		if input.Command == "saveWebSettings" {
			return backendJSON(ctx, process, http.MethodPut, "/web/settings", params)
		}
		return backendJSON(ctx, process, http.MethodPost, "/web/test", params)
	}
	return nil, invalid
}
