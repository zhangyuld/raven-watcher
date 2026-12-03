package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
)

const versionProbe = `import sys, struct, sqlite3, ssl, venv, ensurepip; print(sys.executable); raise SystemExit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12) and struct.calcsize("P") == 8 else 1)`
const importProbe = `import ddgs, fastapi, jieba, langgraph.graph, openpyxl, uvicorn, xlrd, xlwt, olefile, pypdf, sqlite_vec; jieba.get_dict_file().close()`
const maxPortableBytes = 64 * 1024 * 1024

var freezeOnly = regexp.MustCompile(`(?i)^(altgraph|pefile|pyinstaller(-hooks-contrib)?|pywin32-ctypes)==`)
var runtimeFolder = regexp.MustCompile(`^(env|download)-[A-Za-z0-9_-]+$`)

type portableRelease struct {
	Version string   `json:"version"`
	SHA256  string   `json:"sha256"`
	Sources []string `json:"sources"`
	Folder  string   `json:"folder"`
}

type environmentMarker struct {
	Folder string `json:"folder"`
}

// command runs a Windows child without a console and ignores ambient Python module overrides.
func command(ctx context.Context, executable string, args ...string) *exec.Cmd {
	cmd := exec.CommandContext(ctx, executable, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	for _, entry := range os.Environ() {
		name, _, _ := strings.Cut(entry, "=")
		if !strings.EqualFold(name, "PYTHONHOME") && !strings.EqualFold(name, "PYTHONPATH") {
			cmd.Env = append(cmd.Env, entry)
		}
	}
	return cmd
}

// runPython bounds one initialization stage and retains diagnostics locally to its caller.
func runPython(ctx context.Context, limit time.Duration, executable string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, limit)
	defer cancel()
	return command(ctx, executable, args...).Output()
}

// probePython resolves only a runnable 64-bit CPython 3.12 with environment bootstrap support.
func probePython(ctx context.Context, executable string, prefix ...string) string {
	out, err := runPython(ctx, 8*time.Second, executable, append(prefix, "-I", "-B", "-c", versionProbe)...)
	value := strings.TrimSpace(string(out))
	if err != nil || !filepath.IsAbs(value) {
		return ""
	}
	return value
}

// localPython resolves installed Python via the Windows launcher, PATH or an existing uv installation.
func localPython(ctx context.Context) string {
	if selected := os.Getenv("RAVEN_PYTHON_EXE"); selected != "" {
		if filepath.IsAbs(selected) {
			return probePython(ctx, selected)
		}
		return ""
	}
	for _, candidate := range [][]string{{"py.exe", "-3.12"}, {"python.exe"}, {"python3.exe"}} {
		if python := probePython(ctx, candidate[0], candidate[1:]...); python != "" {
			return python
		}
	}
	value, err := runPython(ctx, 8*time.Second, "uv.exe", "--no-cache", "python", "find", "--system", "3.12")
	if err != nil {
		return ""
	}
	return probePython(ctx, strings.TrimSpace(string(value)))
}

// readEnvironment returns a published child directory without accepting arbitrary paths in the marker.
func readEnvironment(root, prefix string) string {
	raw, err := os.ReadFile(filepath.Join(root, "ready.json"))
	var marker environmentMarker
	if err != nil || json.Unmarshal(raw, &marker) != nil || !runtimeFolder.MatchString(marker.Folder) || !strings.HasPrefix(marker.Folder, prefix) {
		return ""
	}
	return filepath.Join(root, marker.Folder)
}

// publishEnvironment marks a tested directory as ready without moving the virtual environment.
func publishEnvironment(root, directory string) error {
	data, err := json.Marshal(environmentMarker{Folder: filepath.Base(directory)})
	if err != nil {
		return err
	}
	pending := filepath.Join(directory, "ready.json")
	if err := os.WriteFile(pending, data, 0600); err != nil {
		return err
	}
	return os.Rename(pending, filepath.Join(root, "ready.json"))
}

// downloadArchive limits the download and checks its pinned digest before Windows tar can open it.
func downloadArchive(ctx context.Context, release portableRelease, destination string) error {
	client := &http.Client{Timeout: 90 * time.Second}
	for _, source := range release.Sources {
		request, err := http.NewRequestWithContext(ctx, http.MethodGet, source, nil)
		if err != nil {
			continue
		}
		response, err := client.Do(request)
		if err != nil {
			continue
		}
		if response.StatusCode != http.StatusOK {
			response.Body.Close()
			continue
		}
		file, err := os.OpenFile(destination, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil {
			response.Body.Close()
			return err
		}
		hash := sha256.New()
		count, copyErr := io.Copy(io.MultiWriter(file, hash), io.LimitReader(response.Body, maxPortableBytes+1))
		closeErr := file.Close()
		response.Body.Close()
		if copyErr == nil && closeErr == nil && count <= maxPortableBytes && hex.EncodeToString(hash.Sum(nil)) == release.SHA256 {
			return nil
		}
		if err = os.Remove(destination); err != nil {
			return err
		}
	}
	return errors.New("无法下载或校验便携 Python，请检查网络后重试")
}

// portablePython downloads only a new fallback interpreter when the validated copy is missing.
func portablePython(ctx context.Context, directory string, release portableRelease) (string, error) {
	root := filepath.Join(directory, release.Folder)
	if current := readEnvironment(root, "download-"); current != "" {
		if python := probePython(ctx, filepath.Join(current, "python", "python.exe")); python != "" {
			return python, nil
		}
	}
	if err := os.MkdirAll(root, 0700); err != nil {
		return "", err
	}
	folder, err := os.MkdirTemp(root, "download-")
	if err != nil {
		return "", err
	}
	published := false
	defer func() {
		if !published {
			_ = os.RemoveAll(folder)
		}
	}()
	archive := filepath.Join(folder, "python.tar.gz")
	if err := downloadArchive(ctx, release, archive); err != nil {
		return "", err
	}
	tar := filepath.Join(os.Getenv("SystemRoot"), "System32", "tar.exe")
	if _, err := runPython(ctx, 2*time.Minute, tar, "-xzf", archive, "-C", folder); err != nil {
		return "", errors.New("无法解压便携 Python")
	}
	if err := os.Remove(archive); err != nil {
		return "", err
	}
	python := probePython(ctx, filepath.Join(folder, "python", "python.exe"))
	if python == "" {
		return "", errors.New("便携 Python 无法启动")
	}
	if err := publishEnvironment(root, folder); err != nil {
		return "", err
	}
	published = true
	return python, nil
}

// preparePython installs locked dependencies into a new environment and reuses a tested one offline.
func preparePython(ctx context.Context, resources, directory string, release portableRelease, progress func(string)) (string, error) {
	lock, err := os.ReadFile(filepath.Join(resources, "backend", "requirements-lock.txt"))
	if err != nil {
		return "", errors.New("后端依赖清单缺失")
	}
	var lines []string
	for _, line := range strings.Split(strings.ReplaceAll(string(lock), "\r\n", "\n"), "\n") {
		if !freezeOnly.MatchString(strings.TrimSpace(line)) {
			lines = append(lines, line)
		}
	}
	requirements := strings.Join(lines, "\n")
	digest := sha256.Sum256([]byte("cpython-3.12-x64\n" + requirements))
	runtimeRoot := filepath.Join(directory, "python-runtime")
	root := filepath.Join(runtimeRoot, hex.EncodeToString(digest[:12]))
	if ready := readEnvironment(root, "env-"); ready != "" {
		python := filepath.Join(ready, "Scripts", "python.exe")
		if probePython(ctx, python) != "" {
			if _, err := runPython(ctx, 30*time.Second, python, "-I", "-B", "-c", importProbe); err == nil {
				return python, nil
			}
		}
	}
	base := localPython(ctx)
	if base == "" {
		progress("正在准备便携 Python…")
		base, err = portablePython(ctx, runtimeRoot, release)
		if err != nil {
			return "", err
		}
	}
	progress("正在安装锁定的后端依赖…")
	if err := os.MkdirAll(root, 0700); err != nil {
		return "", err
	}
	folder, err := os.MkdirTemp(root, "env-")
	if err != nil {
		return "", err
	}
	published := false
	defer func() {
		if !published {
			_ = os.RemoveAll(folder)
		}
	}()
	if _, err := runPython(ctx, 2*time.Minute, base, "-I", "-B", "-m", "venv", "--without-pip", folder); err != nil {
		return "", errors.New("无法创建 Python 专用环境")
	}
	python := filepath.Join(folder, "Scripts", "python.exe")
	manifest := filepath.Join(folder, "requirements.txt")
	if err := os.WriteFile(manifest, []byte(requirements), 0600); err != nil {
		return "", err
	}
	steps := []struct {
		name string
		wait time.Duration
		args []string
	}{
		{"初始化 pip", 2 * time.Minute, []string{"-I", "-m", "ensurepip", "--upgrade"}},
		{"安装 Python 依赖", 15 * time.Minute, []string{"-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--no-deps", "-r", manifest}},
		{"检查 Python 依赖", 30 * time.Second, []string{"-I", "-m", "pip", "check"}},
		{"验证后端导入", 30 * time.Second, []string{"-I", "-B", "-c", importProbe}},
	}
	for _, step := range steps {
		if _, err := runPython(ctx, step.wait, python, step.args...); err != nil {
			return "", fmt.Errorf("%s失败，请检查网络和 pip 源后重试", step.name)
		}
	}
	if err := publishEnvironment(root, folder); err != nil {
		return "", err
	}
	published = true
	return python, nil
}
