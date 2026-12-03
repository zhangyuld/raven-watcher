import { webClient } from '@/api/desktop/browser'
import { computed, reactive } from 'vue'
import { defineStore } from 'pinia'
import * as api from '@/api/chat/notifications'
import type { NotificationState } from '@/types/chat'

/** Keep completion reminders available while navigating away from a running chat. */
export const useNotificationsStore = defineStore('chat-notifications', () => {
  const state = reactive<NotificationState>({ items: [], unreadCount: 0, loading: false, saving: false, error: '' })
  const unread = computed(() => state.unreadCount > 0)
  let revision = 0
  /** Refresh persisted reminders and reject stale overlapping responses. */
  async function load(): Promise<void> {
    if (webClient) return
    const ticket = ++revision
    state.loading = true; state.error = ''
    try {
      const page = await api.listNotifications()
      if (ticket === revision) { state.items = page.items; state.unreadCount = page.unread_count }
    } catch (error) { if (ticket === revision) state.error = String(error) }
    finally { if (ticket === revision) state.loading = false }
  }
  /** Save read status only after successfully opening the target conversation. */
  async function read(id?: string): Promise<void> {
    if (state.saving) return
    state.saving = true; state.error = ''
    try {
      if (id) await api.readNotification({ notificationId: id })
      else await api.readAllNotifications()
      await load()
    } catch (error) { state.error = String(error) }
    finally { state.saving = false }
  }
  /** Read only reminders represented by the successfully displayed message. */
  async function readViewed(conversationId: string, through: string): Promise<void> {
    if (webClient) return
    try { await api.readConversationNotifications({ conversationId, through }); await load() }
    catch (error) { state.error = String(error) }
  }
  return { state, unread, load, read, readViewed }
})
