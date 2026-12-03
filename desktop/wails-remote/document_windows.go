package main

import (
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const maxDocumentBytes = 50 * 1024 * 1024

var documentID = regexp.MustCompile(`^[a-f0-9]{32}$`)
var documentExtension = regexp.MustCompile(`^\.(pdf|docx|pptx|ppt|xlsx|xls|csv|tsv|md|markdown|txt|log|json|png|jpg|jpeg|gif|webp)$`)
var previewDir = regexp.MustCompile(`^preview-[0-9]+$`)
var shellExecute = syscall.NewLazyDLL("shell32.dll").NewProc("ShellExecuteW")

// openOriginal downloads a fixed authenticated route and opens a bounded copy in Windows.
func (app *App) openOriginal(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost || r.Header.Get("Content-Type") != "application/json" ||
		r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		writeError(w, http.StatusForbidden, "文件操作来源无效")
		return
	}
	var selection struct {
		ID     string `json:"id"`
		Source string `json:"source"`
	}
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024)).Decode(&selection) != nil || !documentID.MatchString(selection.ID) {
		writeError(w, http.StatusBadRequest, "文件标识无效")
		return
	}
	var route string
	switch selection.Source {
	case "attachment":
		route = "/api/chat-attachments/" + selection.ID + "/content"
	case "artifact":
		route = "/api/tool-artifacts/" + selection.ID
	default:
		writeError(w, http.StatusBadRequest, "文件来源无效")
		return
	}
	origin := app.origin.Load()
	if origin == nil || app.ensureGateway(r.Context(), origin) != nil || origin != app.origin.Load() {
		writeError(w, http.StatusServiceUnavailable, "无法连接渡鸦主机")
		return
	}
	original := &http.Request{Method: http.MethodGet, URL: &url.URL{Path: route}, Header: r.Header.Clone()}
	original.Header.Del("Content-Type")
	response, err := forwardRequest(r.Context(), origin, original)
	if err != nil {
		writeError(w, http.StatusBadGateway, "无法读取原文件")
		return
	}
	defer response.Body.Close()
	if response.StatusCode == http.StatusUnauthorized {
		writeError(w, response.StatusCode, "请先重新登录渡鸦")
		return
	}
	if response.StatusCode != http.StatusOK {
		writeError(w, http.StatusBadGateway, "无法读取原文件")
		return
	}
	if err = app.cacheAndOpen(response, origin); err != nil {
		writeError(w, http.StatusBadGateway, err.Error())
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

// cacheAndOpen validates the extension, marks the download and starts its Windows file association.
func (app *App) cacheAndOpen(response *http.Response, origin *url.URL) error {
	_, parameters, err := mime.ParseMediaType(response.Header.Get("Content-Disposition"))
	extension := strings.ToLower(filepath.Ext(parameters["filename"]))
	if err != nil || !documentExtension.MatchString(extension) {
		return errors.New("此文件格式无法使用本机应用打开，可下载原文件查看")
	}
	if response.ContentLength > maxDocumentBytes {
		return errors.New("原文件超过 50 MB，请下载后打开")
	}
	root := filepath.Join(filepath.Dir(app.configFile), "opened-documents")
	if err = os.MkdirAll(root, 0700); err != nil {
		return errors.New("无法创建文件缓存")
	}
	entries, _ := os.ReadDir(root)
	for _, entry := range entries {
		if entry.IsDir() && previewDir.MatchString(entry.Name()) {
			if info, err := entry.Info(); err == nil && time.Since(info.ModTime()) > 24*time.Hour {
				_ = os.RemoveAll(filepath.Join(root, entry.Name()))
			}
		}
	}
	folder, err := os.MkdirTemp(root, "preview-")
	if err != nil {
		return errors.New("无法创建文件缓存")
	}
	opened := false
	defer func() {
		if !opened {
			_ = os.RemoveAll(folder)
		}
	}()
	target := filepath.Join(folder, "document"+extension)
	file, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return errors.New("无法保存原文件")
	}
	count, writeErr := io.Copy(file, io.LimitReader(response.Body, maxDocumentBytes+1))
	if err = errors.Join(writeErr, file.Close()); err != nil {
		return errors.New("无法保存原文件")
	}
	if count > maxDocumentBytes {
		return errors.New("原文件超过 50 MB，请下载后打开")
	}
	if err = os.WriteFile(target+":Zone.Identifier", []byte("[ZoneTransfer]\r\nZoneId=3\r\n"), 0600); err != nil {
		return errors.New("无法标记下载来源")
	}
	if app.origin.Load() != origin {
		return errors.New("服务地址已更换，请重试")
	}
	open, _ := syscall.UTF16PtrFromString("open")
	name, _ := syscall.UTF16PtrFromString(target)
	result, _, _ := shellExecute.Call(0, uintptr(unsafe.Pointer(open)), uintptr(unsafe.Pointer(name)), 0, 0, 1)
	opened = result > 32
	if !opened {
		return errors.New("系统未能打开此文件，请检查默认应用")
	}
	return nil
}
