package main

import (
	"net/http"
	"sync"
	"time"
)

const remoteNoticeLimit = 512
const remoteNoticeWait = 18 * time.Second

type remoteNotice struct {
	taskNotice
	Cursor string `json:"cursor"`
}

type remoteNoticePage struct {
	Recipient string         `json:"recipient"`
	Events    []remoteNotice `json:"events"`
}

type remoteNoticeQueue struct {
	mu      sync.Mutex
	events  []remoteNotice
	changed chan struct{}
}

// noticeRecipient gives the renderer an opaque identifier without exposing the session hash or cookie.
func (identity remoteIdentity) noticeRecipient() string {
	return remoteSessionHash("raven-task-notice:" + identity.session.Hash)
}

// publish retains a bounded list of valid, distinct notices and wakes waiting clients.
func (queue *remoteNoticeQueue) publish(notice taskNotice) {
	if !longHex.MatchString(notice.Recipient) || notice.account == "" || notice.message() == "" {
		return
	}
	cursor := notice.Run + ":" + notice.Status + ":" + notice.Approval
	queue.mu.Lock()
	defer queue.mu.Unlock()
	for _, event := range queue.events {
		if event.Recipient == notice.Recipient && event.Cursor == cursor {
			return
		}
	}
	if len(queue.events) == remoteNoticeLimit {
		queue.events = queue.events[1:]
	}
	queue.events = append(queue.events, remoteNotice{taskNotice: notice, Cursor: cursor})
	if queue.changed != nil {
		close(queue.changed)
		queue.changed = nil
	}
}

// after returns only the authenticated session's events after its last cursor.
func (queue *remoteNoticeQueue) after(identity remoteIdentity, recipient, cursor string) ([]remoteNotice, <-chan struct{}) {
	queue.mu.Lock()
	defer queue.mu.Unlock()
	events := []remoteNotice{}
	for _, event := range queue.events {
		if event.Recipient != recipient || event.account != identity.account.ID {
			continue
		}
		if event.Cursor == cursor {
			events = events[:0]
		} else {
			events = append(events, event)
		}
	}
	if queue.changed == nil {
		queue.changed = make(chan struct{})
	}
	return events, queue.changed
}

// pollNotices waits for new task events and revalidates the session before returning them.
func (gateway *remoteGateway) pollNotices(w http.ResponseWriter, r *http.Request, identity remoteIdentity) {
	recipient := identity.noticeRecipient()
	cursor := r.URL.Query().Get("after")
	timer := time.NewTimer(remoteNoticeWait)
	defer timer.Stop()
	for {
		events, changed := gateway.notices.after(identity, recipient, cursor)
		if len(events) > 0 || r.URL.Query().Get("wait") == "0" {
			if _, ok := gateway.auth.identity(w, r); ok {
				writeRemoteJSON(w, remoteNoticePage{Recipient: recipient, Events: events})
			}
			return
		}
		select {
		case <-r.Context().Done():
			return
		case <-timer.C:
			if _, ok := gateway.auth.identity(w, r); ok {
				writeRemoteJSON(w, remoteNoticePage{Recipient: recipient, Events: events})
			}
			return
		case <-changed:
		}
	}
}
