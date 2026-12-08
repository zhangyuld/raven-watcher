import { request } from '@/http/request'
import { streamEvents } from '@/http/sse'
import { browserStreamMode, expireBrowserSession, webClient } from '@/api/desktop/browser'
import { pollRun } from './polling'
import type { Conversation, MessagePage, ModelInputRequest, ModelSelection, Run, RunEvent, SubmittedTurn } from '@/types/chat'
import type { MessageCapability, RegenerateMessageInput } from '@/types/chat'

/** Identify the pending call and the user's explicit decision. */
interface DecideRunToolParams { runId: string; executionId: string; action: 'enable' | 'skip' }
/** Resume the run at its pending tool call. */
export function decideRunTool({ runId, executionId, action }: DecideRunToolParams): Promise<{ saved: boolean }> {
  return request(`/runs/${encodeURIComponent(runId)}/tool-confirmation/${encodeURIComponent(executionId)}/${action}`, { method: 'POST' })
}

/** Replace a stopped turn after server validation; retry reuses the original user text. */
export function regenerateMessage({ conversationId, messageId, mode, text = '', capabilityReferences }: RegenerateMessageInput): Promise<SubmittedTurn> { return request(`/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/regenerate?include_messages=true`, { method: 'POST', body: { mode, text, capability_references: capabilityReferences } }) }

/** The reply to inspect and the lifetime of its detail panel. */
interface GetModelInputsParams { messageId: string; signal: AbortSignal }
/** Load the textual inputs of one reply in the order they were sent. */
export function getModelInputs({ messageId, signal }: GetModelInputsParams): Promise<ModelInputRequest[]> {
  return request(`/messages/${encodeURIComponent(messageId)}/model-inputs`, { signal })
}

/** List conversations by last activity. */
export function listConversations(): Promise<Conversation[]> { return request('/conversations') }
/** List archived conversations for the signed-in account. */
export function listArchivedConversations(): Promise<ArchivedConversation[]> { return request('/conversations/archived') }
/** Archive list rows include the time the conversation was moved out of the sidebar. */
export interface ArchivedConversation extends Conversation { archived_at: string }
/** Target conversation and desired archive state. */
interface ArchiveConversationParams { conversationId: string; archived: boolean }
/** Move a conversation between the archive and the sidebar. */
export function archiveConversation({ conversationId, archived }: ArchiveConversationParams): Promise<Conversation> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/archive`, { method: 'PUT', body: { archived } })
}
/** Conversation identity and the desired pinned state. */
interface PinConversationParams { conversationId: string; pinned: boolean }
/** Persist sidebar priority without changing the active conversation or message history. */
export function pinConversation({ conversationId, pinned }: PinConversationParams): Promise<Conversation> { return request(`/conversations/${encodeURIComponent(conversationId)}/pin`, { method: 'PUT', body: { pinned } }) }
/** Conversation whose active reply should resume after page activation. */
interface ActiveRunParams { conversationId: string; signal?: AbortSignal }
/** Read an existing task without starting a model request. */
export function getActiveRun({ conversationId, signal }: ActiveRunParams): Promise<Run | null> { return request(`/conversations/${encodeURIComponent(conversationId)}/active-run`, { signal }) }
/** Create an empty conversation. */
export function createConversation(): Promise<Conversation> { return request('/conversations', { method: 'POST', body: { title: '新对话' } }) }

/** Conversation identity and user-edited display name. */
interface RenameConversationParams { conversationId: string; title: string }
/** Update a name while preserving messages, model preferences and recency. */
export function renameConversation(params: RenameConversationParams): Promise<Conversation> { return request(`/conversations/${encodeURIComponent(params.conversationId)}/title`, { method: 'PUT', body: { title: params.title } }) }

/** Stopped conversation whose complete local history should be removed. */
interface DeleteConversationParams { conversationId: string; cleanupToken?: string }
/** Delete a conversation together with all saved messages and tasks. */
export function deleteConversation(params: DeleteConversationParams): Promise<{ deleted: boolean; workspace_cleanup_skipped?: boolean }> {
  const query = params.cleanupToken ? `?cleanup_token=${encodeURIComponent(params.cleanupToken)}` : ''
  return request(`/conversations/${encodeURIComponent(params.conversationId)}${query}`, { method: 'DELETE' })
}

/** Conversation whose generated workspace files are being considered for cleanup. */
interface ConversationWorkspaceFilesParams { conversationId: string }
/** Load the generated files and preview token for the deletion confirmation. */
export function conversationWorkspaceFiles(params: ConversationWorkspaceFilesParams): Promise<{ files: string[]; token: string }> {
  return request(`/conversations/${encodeURIComponent(params.conversationId)}/workspace-files`)
}

/** Complete turns selected by their original user-message IDs. */
interface DeleteTurnsParams { conversationId: string; turnIds: string[] }
/** Stop selected writers and remove messages plus source-dependent memory. */
export function deleteTurns({ conversationId, turnIds }: DeleteTurnsParams): Promise<{ deleted: boolean; message_ids: string[]; turn_count: number }> { return request(`/conversations/${encodeURIComponent(conversationId)}/messages/delete`, { method: 'POST', body: { turn_ids: turnIds } }) }

/** Model override saved only for the specified conversation. */
interface SetConversationModelParams { conversationId: string; selection: ModelSelection }
/** Persist a model choice without modifying global activation. */
export function setConversationModel(params: SetConversationModelParams): Promise<Conversation> { return request(`/conversations/${encodeURIComponent(params.conversationId)}/model`, { method: 'PUT', body: params.selection }) }

/** Conversation whose saved messages should be restored. */
interface GetMessagesParams { conversationId: string; before?: string }
/** Read ten recent or older messages, preserving stopped and interrupted answers. */
export function getMessages(params: GetMessagesParams): Promise<MessagePage> {
  const query = new URLSearchParams({ limit: '10' })
  if (params.before) query.set('before', params.before)
  return request(`/conversations/${encodeURIComponent(params.conversationId)}/messages?${query}`)
}

/** User turn and explicit skill selection. */
export interface CreateRunParams { conversation_id: string; text: string; skill_ids: string[]; tool_names: string[]; knowledge_ids?: string[] | null; use_memory?: boolean | null; use_graph?: boolean | null; draft_revision?: string; attachment_ids?: string[]; capability_references?: MessageCapability[] }
/** Reserve a task identity before subscribing to its stream. */
export function createRun(params: CreateRunParams): Promise<Run> { return request('/runs', { method: 'POST', body: params }) }

/** Task whose upstream model and tool execution should stop. */
interface CancelRunParams { runId: string }
/** Wait for backend cancellation acknowledgement. */
export function cancelRun(params: CancelRunParams): Promise<Run> { return request(`/runs/${encodeURIComponent(params.runId)}/cancel`, { method: 'POST' }) }

/** Stream ownership and callback for normalized backend events. */
interface StreamRunParams { runId: string; signal: AbortSignal; onEvent: (event: RunEvent) => void; observe?: boolean }
/** Follow the APK transport choice; every SSE client independently observes a server-owned task. */
export function streamRun(params: StreamRunParams): Promise<void> {
  if (window.desktop.wailsHost || (webClient && browserStreamMode === 'poll')) return pollRun(params)
  return streamEvents<RunEvent>({ path: `/runs/${encodeURIComponent(params.runId)}/observe`, signal: params.signal, onEvent: params.onEvent, isTerminal: event => event.type === 'done', idleTimeoutMs: webClient ? 45000 : undefined, onUnauthorized: webClient ? expireBrowserSession : undefined, unexpectedEndMessage: webClient ? 'SSE连接已中断，请刷新聊天恢复；Quick Tunnel请关闭地址设置中的SSE开关' : '连接意外中断，请重新加载会话查看已保存内容' })
}

/** Conversation and saved style override; empty follows the global default. */
interface SetConversationPersonaParams { conversationId: string; personaId: string }
/** Select a personality for future replies only. */
export function setConversationPersona(params: SetConversationPersonaParams): Promise<Conversation> { return request(`/conversations/${encodeURIComponent(params.conversationId)}/persona`, { method: 'PUT', body: { persona_id: params.personaId } }) }

/** Ordered conversation members; the server enforces one to three unique IDs. */
interface SetConversationPersonasParams { conversationId: string; personaIds: string[] }
/** Apply membership changes without generating conversation messages. */
export function setConversationPersonas(params: SetConversationPersonasParams): Promise<Conversation> { return request(`/conversations/${encodeURIComponent(params.conversationId)}/persona`, { method: 'PUT', body: { persona_ids: params.personaIds } }) }

/** Existing topic to resume without duplicating the user message. */
interface ContinueDiscussionParams { conversationId: string }
/** Start another finite discussion budget while retaining unsent input. */
export function continueDiscussion(params: ContinueDiscussionParams): Promise<Run> { return request(`/conversations/${encodeURIComponent(params.conversationId)}/discussion/continue`, { method: 'POST' }) }
