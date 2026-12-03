import { request } from '@/http/request'
import type { ChatDraft } from '@/types/chat'

/** Restore local draft snapshots without changing conversation history. */
export function listChatDrafts(): Promise<Record<string, ChatDraft>> { return request('/chat-drafts') }
/** Conversation identity; empty identifies the unsent scratch input. */
interface SaveChatDraftParams { conversationId: string; value: ChatDraft }
/** Persist one plain-text draft and its selected capability metadata. */
export function saveChatDraft({ conversationId, value }: SaveChatDraftParams): Promise<void> { return request(`/chat-drafts/${encodeURIComponent(conversationId || '__new__')}`, { method: 'PUT', body: value }) }
