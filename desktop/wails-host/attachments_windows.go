package main

import (
	"errors"

	"github.com/wailsapp/wails/v2/pkg/runtime"
)

// ChooseChatAttachments selects files in Windows and sends their bytes directly to the active backend.
func (host *Host) ChooseChatAttachments(limit int) ([]NativeAttachmentResult, error) {
	if limit < 1 || limit > 10 {
		return nil, errors.New("附件数量无效")
	}
	session, process, err := host.authorizedRuntime()
	if err != nil {
		return nil, err
	}
	paths, err := runtime.OpenMultipleFilesDialog(host.ctx, runtime.OpenDialogOptions{
		Title: "选择聊天附件",
		Filters: []runtime.FileFilter{{
			DisplayName: "支持的聊天附件",
			Pattern:     "*.png;*.jpg;*.jpeg;*.webp;*.gif;*.pdf;*.docx;*.ppt;*.pptx;*.xlsx;*.xls;*.csv;*.tsv;*.md;*.markdown;*.txt",
		}},
	})
	if err != nil {
		return nil, errors.New("无法打开附件选择器")
	}
	return host.importNativeAttachments(session, process, paths, limit)
}
