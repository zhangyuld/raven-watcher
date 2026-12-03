import { request } from '@/http/request'
import type { NotificationPage } from '@/types/chat'

/** Restore reminders and unread count from the local database. */
export function listNotifications(): Promise<NotificationPage> { return request('/notifications') }

/** Reminder whose completed conversation has been opened. */
interface ReadNotificationParams { notificationId: string }
/** Persist a single reminder's read status. */
export function readNotification(params: ReadNotificationParams): Promise<{ saved: boolean }> { return request(`/notifications/${encodeURIComponent(params.notificationId)}/read`, { method: 'POST' }) }

/** Mark every completion reminder as read. */
export function readAllNotifications(): Promise<{ saved: boolean }> { return request('/notifications/read-all', { method: 'POST' }) }

/** A completed assistant message whose end has entered the foreground viewport. */
interface ViewedConversationParams { conversationId: string; through: string }
/** Acknowledge all reminders through the viewed message, including those outside the five-item popup. */
export function readConversationNotifications(params: ViewedConversationParams): Promise<{ saved: boolean }> { return request(`/conversations/${encodeURIComponent(params.conversationId)}/notifications/read?through=${encodeURIComponent(params.through)}`, { method: 'POST' }) }
