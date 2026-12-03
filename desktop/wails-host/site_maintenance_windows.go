package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"time"
)

// siteMaintenance reports whether this host has stopped admitting work for migration.
func (host *Host) siteMaintenance() bool {
	host.mu.Lock()
	defer host.mu.Unlock()
	return host.maintenance
}

// withOfflineSite pauses all idle workers, performs one migration, and restarts the host.
func (host *Host) withOfflineSite(operation func(python string) error, invalidateSession bool) error {
	host.siteMu.Lock()
	defer host.siteMu.Unlock()
	session, primary, err := host.authorizedRuntime()
	if err != nil || !session.account.Admin {
		return errors.New("仅管理员可备份或恢复整站数据")
	}
	host.accountMu.Lock()
	registry, err := readAccounts(host.directory)
	current := host.validSession(registry)
	if err != nil || current == nil || current.token != session.token || !current.account.Admin {
		host.accountMu.Unlock()
		return errors.New("管理员会话已失效")
	}
	host.mu.Lock()
	if host.finished == nil || host.stopRun == nil || host.process != primary {
		host.mu.Unlock()
		host.accountMu.Unlock()
		return errors.New("主机服务尚未就绪")
	}
	host.maintenance = true
	python, stop, done := host.python, host.stopRun, host.finished
	host.mu.Unlock()
	workers := []*backendProcess{primary}
	for _, process := range host.secondary {
		if processRunning(process) {
			workers = append(workers, process)
		}
	}
	host.accountMu.Unlock()
	var stopped bool
	defer func() {
		host.mu.Lock()
		host.maintenance = false
		host.mu.Unlock()
		if stopped {
			host.Retry()
		}
	}()
	if err := reserveSiteWorkers(host.ctx, workers); err != nil {
		return err
	}
	if host.remote != nil {
		host.remote.close()
	}
	stop()
	// The owning run stops every worker before closing done.
	<-done
	stopped = true
	err = operation(python)
	if err != nil || !invalidateSession {
		host.accountMu.Lock()
		host.session = session
		host.accountMu.Unlock()
	}
	return err
}

// reserveSiteWorkers releases any idle reservations if another account is still running tasks.
func reserveSiteWorkers(ctx context.Context, workers []*backendProcess) error {
	reserved := make([]*backendProcess, 0, len(workers))
	for _, process := range workers {
		request, cancel := context.WithTimeout(ctx, 3*time.Second)
		raw, err := backendJSON(request, process, http.MethodPost, "/diagnostics/restart", nil)
		cancel()
		var result struct {
			Busy *bool `json:"busy"`
		}
		reserved = append(reserved, process)
		if err != nil || json.Unmarshal(raw, &result) != nil || result.Busy == nil || *result.Busy {
			for _, previous := range reserved {
				request, cancel := context.WithTimeout(ctx, 3*time.Second)
				_, _ = backendJSON(request, previous, http.MethodDelete, "/diagnostics/restart", nil)
				cancel()
			}
			return errors.New("仍有账户任务运行或后端不可用，请稍后重试")
		}
	}
	return nil
}
