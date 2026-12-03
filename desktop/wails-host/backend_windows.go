package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"time"
)

type backendProcess struct {
	stdin io.WriteCloser
	exit  chan struct{}
	pid   int
	kill  func() error
	port  int
	token string
}

// stop closes the ownership pipe and gives Python a bounded graceful shutdown.
func (process *backendProcess) stop() {
	_ = process.stdin.Close()
	select {
	case <-process.exit:
	case <-time.After(8 * time.Second):
		taskkill := filepath.Join(os.Getenv("SystemRoot"), "System32", "taskkill.exe")
		if _, err := runPython(context.Background(), 3*time.Second, taskkill, "/PID", strconv.Itoa(process.pid), "/T", "/F"); err != nil {
			_ = process.kill()
		}
	}
}

// startBackend owns a single private Python process and waits for authenticated readiness.
func startBackend(ctx context.Context, resources, directory, registryRoot, accountID, python string, notices chan<- taskNotice) (*backendProcess, error) {
	random := make([]byte, 32)
	if _, err := rand.Read(random); err != nil {
		return nil, err
	}
	token := hex.EncodeToString(random)
	cmd := command(context.Background(), python, "-E", "-s", "-B", "-X", "utf8", "-u", "-m", "app.main",
		"--data-dir", directory, "--resources", resources, "--tool-python", python)
	cmd.Dir = filepath.Join(resources, "backend")
	events := "0"
	if notices != nil {
		events = "1"
	}
	cmd.Env = append(cmd.Env, "AGENT_SESSION_TOKEN="+token, "RAVEN_DEV_MANAGED=1",
		"RAVEN_ACCOUNT_REGISTRY="+filepath.Join(registryRoot, "accounts.json"), "RAVEN_ACCOUNT_ID="+accountID, "RAVEN_DIAGNOSTIC_ROOT="+registryRoot, "RAVEN_DESKTOP_EVENTS="+events)
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, err
	}
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, err
	}
	cmd.Stderr = io.Discard
	if err := cmd.Start(); err != nil {
		_ = stdin.Close()
		return nil, errors.New("无法启动 Python 后端")
	}
	process := &backendProcess{stdin: stdin, exit: make(chan struct{}), pid: cmd.Process.Pid, kill: cmd.Process.Kill, token: token}
	ports := make(chan int, 1)
	go func() {
		scanner := bufio.NewScanner(stdout)
		scanner.Buffer(make([]byte, 4096), 1024*1024)
		for scanner.Scan() {
			var event backendEvent
			if json.Unmarshal(scanner.Bytes(), &event) != nil {
				continue
			}
			if event.Type == "bound" && event.Port > 0 && event.Port <= 65535 {
				select {
				case ports <- event.Port:
				default:
				}
			}
			if event.Type == "task-notice" && notices != nil {
				event.account = accountID
				select {
				case notices <- event.taskNotice:
				default:
				}
			}
		}
		_, _ = io.Copy(io.Discard, stdout)
		_ = cmd.Wait()
		close(process.exit)
	}()
	timeout, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	var port int
	select {
	case port = <-ports:
	case <-process.exit:
		return nil, errors.New("Python 后端在就绪前退出，请检查数据目录中的日志")
	case <-timeout.Done():
		process.stop()
		return nil, errors.New("Python 后端启动超时")
	}
	if err := waitForBackend(timeout, port, token, process.exit); err != nil {
		process.stop()
		return nil, err
	}
	process.port = port
	return process, nil
}

// waitForBackend accepts only the health response carrying this launch's private token.
func waitForBackend(ctx context.Context, port int, token string, exit <-chan struct{}) error {
	client := &http.Client{
		Timeout:   time.Second,
		Transport: &http.Transport{Proxy: nil},
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	defer client.CloseIdleConnections()
	endpoint := fmt.Sprintf("http://127.0.0.1:%d/health", port)
	ticker := time.NewTicker(150 * time.Millisecond)
	defer ticker.Stop()
	for {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
		if err != nil {
			return err
		}
		req.Header.Set("Authorization", "Bearer "+token)
		if response, err := client.Do(req); err == nil {
			_ = response.Body.Close()
			if response.StatusCode == http.StatusOK {
				return nil
			}
		}
		select {
		case <-ctx.Done():
			return errors.New("Python 后端未通过就绪检查")
		case <-exit:
			return errors.New("Python 后端在就绪前退出")
		case <-ticker.C:
		}
	}
}
