package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

const cfHDrop = 15
const clipboardListLimit = 64 * 1024

var (
	clipboardUser32       = windows.NewLazySystemDLL("user32.dll")
	clipboardKernel32     = windows.NewLazySystemDLL("kernel32.dll")
	openClipboard         = clipboardUser32.NewProc("OpenClipboard")
	closeClipboard        = clipboardUser32.NewProc("CloseClipboard")
	clipboardAvailable    = clipboardUser32.NewProc("IsClipboardFormatAvailable")
	getClipboardData      = clipboardUser32.NewProc("GetClipboardData")
	registerClipboard     = clipboardUser32.NewProc("RegisterClipboardFormatW")
	clipboardGlobalSize   = clipboardKernel32.NewProc("GlobalSize")
	clipboardGlobalLock   = clipboardKernel32.NewProc("GlobalLock")
	clipboardGlobalUnlock = clipboardKernel32.NewProc("GlobalUnlock")
)

// NativeAttachmentResult reports an imported attachment or a per-file failure.
type NativeAttachmentResult struct {
	Name       string          `json:"name"`
	Attachment json.RawMessage `json:"attachment,omitempty"`
	Error      string          `json:"error,omitempty"`
}

// ImportClipboardFiles uploads selected clipboard files to the current account.
func (host *Host) ImportClipboardFiles(limit int) ([]NativeAttachmentResult, error) {
	if limit < 1 || limit > 10 {
		return nil, errors.New("附件数量无效")
	}
	session, process, err := host.authorizedRuntime()
	if err != nil {
		return nil, err
	}
	paths, err := readClipboardFiles(limit + 1)
	if err != nil {
		return nil, err
	}
	return host.importNativeAttachments(session, process, paths, limit)
}

// importNativeAttachments only accepts paths supplied by a native picker or the Windows clipboard.
func (host *Host) importNativeAttachments(session *localSession, process *backendProcess, paths []string, limit int) ([]NativeAttachmentResult, error) {
	results := make([]NativeAttachmentResult, 0, min(limit, len(paths)))
	for _, path := range paths[:min(limit, len(paths))] {
		current, worker, err := host.authorizedRuntime()
		if err != nil || current.token != session.token || worker != process {
			return nil, errors.New("账户已切换，请重新添加附件")
		}
		name := filepath.Base(path)
		attachment, err := uploadNativeAttachment(host.ctx, process, path)
		result := NativeAttachmentResult{Name: name, Attachment: attachment}
		if err != nil {
			result.Error = err.Error()
		}
		results = append(results, result)
	}
	if len(results) > 0 {
		current, worker, err := host.authorizedRuntime()
		if err != nil || current.token != session.token || worker != process {
			return nil, errors.New("账户已切换，请重新添加附件")
		}
	}
	if len(paths) > limit {
		results = append(results, NativeAttachmentResult{Name: "其余文件", Error: fmt.Sprintf("本次最多添加%d个文件", limit)})
	}
	return results, nil
}

// readClipboardFiles copies only the Windows file-list formats and closes the clipboard before file IO.
func readClipboardFiles(limit int) ([]string, error) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	opened := false
	for range 5 {
		if result, _, _ := openClipboard.Call(0); result != 0 {
			opened = true
			break
		}
		time.Sleep(15 * time.Millisecond)
	}
	if !opened {
		return nil, errors.New("剪贴板正忙，请重试")
	}
	defer closeClipboard.Call()

	format := uintptr(cfHDrop)
	if available, _, _ := clipboardAvailable.Call(format); available == 0 {
		format, _, _ = registerClipboard.Call(uintptr(unsafe.Pointer(windows.StringToUTF16Ptr("FileNameW"))))
		if format == 0 {
			return nil, nil
		}
		if available, _, _ := clipboardAvailable.Call(format); available == 0 {
			return nil, nil
		}
	}
	handle, _, _ := getClipboardData.Call(format)
	if handle == 0 {
		return nil, errors.New("无法读取剪贴板文件")
	}
	size, _, _ := clipboardGlobalSize.Call(handle)
	if size == 0 || size > clipboardListLimit {
		return nil, errors.New("剪贴板文件列表大小无效")
	}
	address, _, _ := clipboardGlobalLock.Call(handle)
	if address == 0 {
		return nil, errors.New("无法读取剪贴板文件")
	}
	defer clipboardGlobalUnlock.Call(handle)
	data := make([]byte, size)
	var count uintptr
	if err := windows.ReadProcessMemory(windows.CurrentProcess(), address, &data[0], size, &count); err != nil || count != size {
		return nil, errors.New("无法读取剪贴板文件")
	}
	return decodeClipboardFiles(data, format == cfHDrop, limit)
}

// decodeClipboardFiles reads terminated UTF-16 paths from DROPFILES or FileNameW.
func decodeClipboardFiles(data []byte, dropFiles bool, limit int) ([]string, error) {
	if dropFiles {
		if len(data) < 20 || binary.LittleEndian.Uint32(data[16:20]) == 0 {
			return nil, errors.New("剪贴板文件列表编码不受支持")
		}
		offset := int(binary.LittleEndian.Uint32(data[:4]))
		if offset < 20 || offset >= len(data) || offset%2 != 0 {
			return nil, errors.New("剪贴板文件列表无效")
		}
		data = data[offset:]
	} else {
		limit = 1
	}
	var paths []string
	var name []uint16
	for len(data) >= 2 {
		unit := binary.LittleEndian.Uint16(data[:2])
		data = data[2:]
		if unit != 0 {
			name = append(name, unit)
			continue
		}
		if len(name) == 0 {
			return paths, nil
		}
		paths = append(paths, windows.UTF16ToString(name))
		if len(paths) == limit {
			return paths, nil
		}
		name = name[:0]
	}
	return nil, errors.New("剪贴板文件列表不完整")
}

// uploadNativeAttachment streams a bounded file through the authenticated attachment API.
func uploadNativeAttachment(ctx context.Context, process *backendProcess, path string) (json.RawMessage, error) {
	if !filepath.IsAbs(path) || strings.HasPrefix(path, `\\.\`) || strings.HasPrefix(path, `\\?\`) {
		return nil, errors.New("附件路径无效")
	}
	info, err := os.Stat(path)
	if err != nil {
		return nil, errors.New("文件不存在或无法访问")
	}
	limit := int64(50 << 20)
	switch strings.ToLower(filepath.Ext(path)) {
	case ".png", ".jpg", ".jpeg", ".webp", ".gif":
		limit = 10 << 20
	}
	if !info.Mode().IsRegular() {
		return nil, errors.New("请选择普通文件")
	}
	if info.Size() == 0 {
		return nil, errors.New("不能上传空文件")
	}
	if info.Size() > limit {
		return nil, fmt.Errorf("附件大小不能超过%d MB", limit>>20)
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, errors.New("无法读取文件")
	}
	defer file.Close()

	var envelope bytes.Buffer
	multipartBody := multipart.NewWriter(&envelope)
	if _, err := multipartBody.CreateFormFile("file", filepath.Base(path)); err != nil {
		return nil, errors.New("无法创建附件上传请求")
	}
	header := bytes.Clone(envelope.Bytes())
	envelope.Reset()
	if err := multipartBody.Close(); err != nil {
		return nil, errors.New("无法创建附件上传请求")
	}
	body := io.MultiReader(bytes.NewReader(header), io.LimitReader(file, limit+1), &envelope)
	ctx, cancel := context.WithTimeout(ctx, 3*time.Minute)
	defer cancel()
	url := fmt.Sprintf("http://127.0.0.1:%d/chat-attachments", process.port)
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, url, body)
	if err != nil {
		return nil, errors.New("无法创建附件上传请求")
	}
	request.Header.Set("Authorization", "Bearer "+process.token)
	request.Header.Set("Content-Type", multipartBody.FormDataContentType())
	response, err := localBackendClient.Do(request)
	if err != nil {
		return nil, errors.New("文件上传失败，请重试")
	}
	defer response.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(response.Body, 64*1024))
	if err != nil || !json.Valid(raw) {
		return nil, errors.New("附件上传响应无效")
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		var failure struct {
			Detail string `json:"detail"`
		}
		if json.Unmarshal(raw, &failure) == nil && failure.Detail != "" {
			return nil, errors.New(failure.Detail)
		}
		return nil, errors.New("文件上传失败")
	}
	return raw, nil
}
