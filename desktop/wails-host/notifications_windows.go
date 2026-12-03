package main

import (
	"log"
	"regexp"

	"github.com/wailsapp/wails/v2/pkg/runtime"
)

type taskNotice struct {
	Run          string `json:"run"`
	Conversation string `json:"conversation"`
	Status       string `json:"status"`
	Approval     string `json:"approval"`
	Recipient    string `json:"recipient"`
	account      string
}

type backendEvent struct {
	taskNotice
	Type string `json:"event"`
	Port int    `json:"port"`
}

var noticeID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,64}$`)

// message validates the event and returns a fixed label without exposing chat content.
func (notice taskNotice) message() string {
	if !noticeID.MatchString(notice.Run) || !noticeID.MatchString(notice.Conversation) {
		return ""
	}
	switch notice.Status {
	case "approval":
		if noticeID.MatchString(notice.Approval) {
			return "有任务等待审批"
		}
	case "completed":
		return "对话回复已完成"
	case "failed":
		return "任务执行失败"
	}
	return ""
}

// startNotifications connects Python task events to Windows toast delivery and activation.
func (host *Host) startNotifications() {
	host.notices = make(chan taskNotice, 32)
	err := runtime.InitializeNotifications(host.ctx)
	if err != nil {
		log.Printf("Windows 桌面通知初始化失败: %v", err)
	} else {
		runtime.OnNotificationResponse(host.ctx, host.openNotification)
	}
	go func() {
		for {
			select {
			case <-host.ctx.Done():
				return
			case notice := <-host.notices:
				if notice.Recipient == "host" {
					if err == nil {
						host.showNotification(notice)
					}
				} else if host.remote != nil {
					host.remote.gateway.notices.publish(notice)
				}
			}
		}
	}()
}

// showNotification delivers events scoped to the active Windows workspace session.
func (host *Host) showNotification(notice taskNotice) {
	message := notice.message()
	if message == "" {
		return
	}
	session, _, err := host.authorizedRuntime()
	if err != nil || session.account.ID != notice.account {
		return
	}
	err = runtime.SendNotification(host.ctx, runtime.NotificationOptions{
		ID: notice.Run + "-" + notice.Status + "-" + notice.Approval, Title: "渡鸦 Raven-Watcher", Body: message,
		Data: map[string]any{"account": notice.account, "conversation": notice.Conversation, "revision": session.revision},
	})
	if err != nil {
		log.Printf("Windows 桌面通知发送失败: %v", err)
	}
}

// openNotification rechecks the session before following a toast into a conversation.
func (host *Host) openNotification(result runtime.NotificationResult) {
	if result.Error != nil || host.ctx.Err() != nil {
		return
	}
	data := result.Response.UserInfo
	conversation, _ := data["conversation"].(string)
	account, _ := data["account"].(string)
	revision, _ := data["revision"].(string)
	session, _, err := host.authorizedRuntime()
	if err != nil || account != session.account.ID || revision != session.revision || !noticeID.MatchString(conversation) {
		return
	}
	runtime.WindowUnminimise(host.ctx)
	runtime.WindowShow(host.ctx)
	runtime.EventsEmit(host.ctx, "task-notice:open", conversation)
}
