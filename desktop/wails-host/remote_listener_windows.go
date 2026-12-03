package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"time"
)

type RemoteAccessInput struct {
	Enabled bool `json:"enabled"`
	Port    int  `json:"port"`
}

type RemoteAccessStatus struct {
	RemoteAccessInput
	Running     bool   `json:"running"`
	HasPassword bool   `json:"has_password"`
	Error       string `json:"error"`
	URL         string `json:"url"`
}

type remoteListener struct {
	mu        sync.Mutex
	config    RemoteAccessInput
	lastError string
	server    *http.Server
	path      string
	gateway   *remoteGateway
}

// newRemoteListener prepares the isolated Wails gateway; the desktop enables it explicitly.
func newRemoteListener(host *Host) *remoteListener {
	listener := &remoteListener{
		config:  RemoteAccessInput{Port: 8765},
		path:    filepath.Join(host.directory, "remote-access.json"),
		gateway: newRemoteGateway(host),
	}
	var config RemoteAccessInput
	if raw, err := os.ReadFile(listener.path); err == nil && json.Unmarshal(raw, &config) == nil &&
		config.Port >= 1024 && config.Port <= 65535 {
		listener.config = config
	}
	return listener
}

// start restores an enabled listener after the primary backend becomes ready.
func (listener *remoteListener) start(ctx context.Context) {
	listener.mu.Lock()
	defer listener.mu.Unlock()
	if ctx.Err() == nil && listener.server == nil {
		listener.startLocked()
	}
}

// startLocked starts the gateway only on the loopback interface.
func (listener *remoteListener) startLocked() {
	listener.lastError = ""
	if !listener.config.Enabled {
		return
	}
	address := fmt.Sprintf("127.0.0.1:%d", listener.config.Port)
	socket, err := net.Listen("tcp4", address)
	if err != nil {
		listener.lastError = "远程访问端口不可用，请更换端口后重试"
		return
	}
	server := &http.Server{Addr: address, Handler: listener.gateway, ReadHeaderTimeout: 5 * time.Second,
		IdleTimeout: 90 * time.Second, MaxHeaderBytes: 64 * 1024}
	listener.server = server
	go func() {
		_ = server.Serve(socket)
		listener.mu.Lock()
		defer listener.mu.Unlock()
		if listener.server == server {
			listener.server = nil
			listener.lastError = "远程访问已停止"
		}
	}()
}

// close interrupts active HTTP requests without stopping the account workers.
func (listener *remoteListener) close() {
	listener.mu.Lock()
	defer listener.mu.Unlock()
	listener.closeLocked()
}

// closeLocked clears the server reference before closing its sockets.
func (listener *remoteListener) closeLocked() {
	if listener.server != nil {
		server := listener.server
		listener.server = nil
		_ = server.Close()
	}
}

// statusLocked exposes the configured loopback endpoint without authenticators.
func (listener *remoteListener) statusLocked() RemoteAccessStatus {
	return RemoteAccessStatus{RemoteAccessInput: listener.config, Running: listener.server != nil, Error: listener.lastError,
		URL: fmt.Sprintf("http://127.0.0.1:%d", listener.config.Port)}
}

// RemoteStatus reports the preview gateway status to the signed-in administrator.
func (host *Host) RemoteStatus() (RemoteAccessStatus, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return RemoteAccessStatus{}, errors.New("仅管理员可管理远程入口")
	}
	host.remote.mu.Lock()
	defer host.remote.mu.Unlock()
	return host.remote.statusLocked(), nil
}

// ConfigureRemote changes the optional loopback port and revokes sessions when disabling access.
func (host *Host) ConfigureRemote(input RemoteAccessInput) (RemoteAccessStatus, error) {
	session, _, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return RemoteAccessStatus{}, errors.New("仅管理员可管理远程入口")
	}
	if input.Port < 1024 || input.Port > 65535 {
		return RemoteAccessStatus{}, errors.New("端口需为 1024–65535")
	}
	listener := host.remote
	listener.mu.Lock()
	defer listener.mu.Unlock()
	if host.ctx.Err() != nil {
		return RemoteAccessStatus{}, errors.New("主机正在退出")
	}
	if err := writeStateFile(listener.path, input); err != nil {
		return RemoteAccessStatus{}, err
	}
	listener.closeLocked()
	listener.config = input
	listener.lastError = ""
	if !input.Enabled {
		host.accountMu.Lock()
		registry, err := readAccounts(host.directory)
		if err == nil {
			err = writeStateFile(listener.gateway.auth.sessions.path, remoteSessionState{Version: 1, Binding: registry.Binding, Records: []remoteSessionRecord{}})
		}
		host.accountMu.Unlock()
		if err != nil {
			return listener.statusLocked(), err
		}
	}
	listener.startLocked()
	return listener.statusLocked(), nil
}
