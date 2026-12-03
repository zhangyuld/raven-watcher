import { request } from '@/http/request'
import type { ChatSearchPage, MessageWindow } from '@/types/chat'

interface SearchChatsInput { conversationId: string; query: string; answers: boolean; questions: boolean; before?: string }
/** Search saved messages in the selected conversation. */
export function searchChats({ conversationId, query, answers, questions, before }: SearchChatsInput): Promise<ChatSearchPage> {
  const params = new URLSearchParams({ conversation_id: conversationId, query, answers: String(answers), questions: String(questions) })
  if (before) params.set('before', before)
  return request(`/chat-search?${params}`)
}

interface MessageWindowInput { conversationId: string; anchor?: string; after?: boolean; limit?: number }
/** Load around an exact message, advance forward, or open a matched conversation title. */
export function getMessageWindow({ conversationId, anchor, after, limit }: MessageWindowInput): Promise<MessageWindow> {
  const params = new URLSearchParams()
  if (anchor) params.set('anchor', anchor)
  if (after) params.set('after', 'true')
  if (limit !== undefined) params.set('limit', String(limit))
  return request(`/conversations/${encodeURIComponent(conversationId)}/message-window?${params}`)
}
