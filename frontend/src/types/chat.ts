import type { KnowledgeCitation } from '@/types/knowledge'
import type { ToolArtifact } from '@/types/tools'
import type { ModelMode } from '@/types/settings'

/** Persisted task lifecycle, including recovery after an application crash. */
export type RunStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
/** Conversation list entry. */
export interface Conversation { memory_enabled?: boolean | number; persona_ids?: string[]; is_pinned: boolean; title_mode?: 'pending' | 'manual' | 'generated'; id: string; title: string; updated_at: string; persona_id: string; connection_id: string; model: string; model_mode?: ModelMode | ''; workspace_path?: string; workspace_paused?: boolean | number }
/** Viewport coordinates of the conversation whose context menu is open. */
export interface ConversationMenuState { id: string; x: number; y: number }
/** Actions supported by the conversation context menu. */
export type ConversationMenuAction = 'rename' | 'remove' | 'pin' | 'archive'
/** Explicit per-conversation model override; an empty value follows the active profile. */
export interface ModelSelection { connection_id: string; model: string; model_mode?: ModelMode }
/** A selected capability reference, distinct from literal dollar text. */
export interface CapabilityReference { kind: 'tool' | 'skill' | 'knowledge' | 'cognition'; id: string; name: string; description: string; position?: number | null }
/** Display snapshot of a selected tool or skill and its optional inline position. */
export type MessageCapability = Pick<CapabilityReference, 'id' | 'name' | 'position'> & { kind: 'tool' | 'skill' }
/** Unsent conversation-local input and the exact snapshot consumed by an accepted turn. */
export interface ChatDraft { text: string; references: CapabilityReference[]; revision: string; attachment_ids: string[] }
/** File metadata issued by the authenticated chat attachment service. */
export interface ChatAttachment { id: string; name: string; size: number; mime: string; kind: 'image' | 'document'; chars: number }
/** A transient attachment card; File objects stay outside persisted state. */
export interface AttachmentCard extends ChatAttachment { status?: 'uploading' | 'failed' | 'loading'; error?: string }
/** Result of importing one file explicitly pasted from the native file manager. */
export interface ClipboardAttachment { name: string; attachment?: ChatAttachment; error?: string }
/** Only draft contents persist; loading and failure feedback remain process-local. */
export interface ChatDraftState { entries: Record<string, ChatDraft>; ready: boolean; error: string }
/** Observed website metadata stored separately from the assistant answer. */
export interface WebSource { url: string; retrieved_at: string; title?: string }
/** Explicit action and target for replacing one persisted conversation turn. */
export interface RegenerateMessageInput { conversationId: string; messageId: string; mode: 'edit' | 'retry'; text?: string; capabilityReferences?: MessageCapability[] }

/** Provider-reported counts for one assistant reply, excluding background calls. */
/** Details the user reviews before enabling a disabled tool. */
export interface ToolConfirmation { run_id: string; name: string; description: string; version: string; source_path?: string | null }
/** Distinct permissions for each external target. */
export type WorkspaceOperation = 'read' | 'write' | 'delete'
export interface WorkspaceTarget { path: string; directory: string; operation: WorkspaceOperation }
export interface WorkspaceApproval { run_id: string; reason: string; targets: WorkspaceTarget[]; remote?: boolean; python_export?: boolean }
/** External command displayed in the task timeline. */
export interface CommandDetail { script: string; executable: string; arguments: string[]; cwd: string; purpose: string }
/** Pending approval and its optional task-scoped category. */
export interface CommandApproval extends CommandDetail { run_id: string; task_scope?: 'git' | 'npm' | 'pwsh' | null }
export interface WorkspaceDecision { mode: 'task' | 'remember' | 'deny'; selected: number[]; directories: number[] }
export interface WorkspaceRule { id: string; path: string; operation: WorkspaceOperation; recursive: boolean; remote?: boolean }

export interface MessageTokenUsage {
  total_tokens?: number
  prompt_tokens?: number
  completion_tokens?: number
  cached_tokens?: number
  prompt_cache_miss_tokens?: number
  reasoning_tokens?: number
  partial?: boolean
}
/** A persisted message, with reasoning kept separate from the answer. */
/** One ordered input, with binary media represented by text placeholders. */
export interface ModelInputEntry { role: string; content: string }
/** One invocation within an assistant reply. */
export interface ModelInputRequest { model: string; stage: 'intent' | 'reply' | 'tool' | 'image'; entries: ModelInputEntry[]; context?: ConversationContextUsage | null }
/** History actually selected for the initial request, using a conservative byte estimate. */
export interface ConversationContextUsage {
  summary_through_message_id: string | null
  retained_message_ids: string[]
  recalled_message_ids: string[]
  summary_estimated_tokens: number
  recent_estimated_tokens: number
  recall_estimated_tokens: number
  history_budget: number
  estimate_method: 'utf8_bytes'
}
export interface Message { action_pending?: boolean; turn_user_id?: string; attachments?: ChatAttachment[]; attachment_ids?: string[]; extraction_available?: boolean; assistant_name?: string; persona_id?: string; created_at?: string; sent_at?: string; started_at?: string; finished_at?: string; duration_ms?: number | null; token_usage?: MessageTokenUsage | null; model_request_count?: number; action_error?: string; web_sources?: WebSource[]; id: string; role: 'user' | 'assistant' | 'event'; discussion_id?: string; reply_to_id?: string; event_kind?: string; model_name?: string; connection_name?: string; content: string; reasoning: string; status: RunStatus; error: string; activities: MessageActivity[]; citations?: KnowledgeCitation[]; capability_references?: MessageCapability[] }
/** Search/tool progress or recoverable failure belonging to one assistant bubble. */
export interface MessageActivity { text: string; level: 'info' | 'error'; created_at: string; artifacts?: ToolArtifact[]; reasoning_offset?: number; execution_id?: string; execution_stage?: 'started' | 'completed' | 'failed'; tool_confirmation?: ToolConfirmation; workspace_approval?: WorkspaceApproval; command_approval?: CommandApproval; command_detail?: CommandDetail; capability_notice?: 'workspace_command_blocked' }
/** Sanitized Markdown preview and the exact source text of each fenced/indented code block. */
export interface RenderedMarkdown { html: string; codeBlocks: string[] }
/** Ten recent messages or an older page, ordered chronologically for display. */
export interface MessagePage { items: Message[]; next_cursor: string | null; has_more: boolean }
/** A window centered on a saved message, or a newer page after an anchor. */
export interface MessageWindow extends MessagePage { newer_cursor: string | null; conversation: Conversation & { archived_at?: string } }
/** A bounded excerpt of a saved question or answer. */
export interface ChatSearchHit { role: 'user' | 'assistant'; conversation_id: string; message_id: string; created_at: string; excerpt: string }
/** Stable cursor page of account-owned search matches. */
export interface ChatSearchPage { items: ChatSearchHit[]; next_cursor: string | null }
/** Completion reminder persisted independently from its read status in the UI. */
export interface TaskNotification { id: string; conversation_id: string; title: string; created_at: string; is_read: boolean }
/** Recent reminders and total unread count across the complete inbox. */
export interface NotificationPage { items: TaskNotification[]; unread_count: number }
/** Inbox state shared by the sidebar and background chat stream. */
export interface NotificationState { items: TaskNotification[]; unreadCount: number; loading: boolean; saving: boolean; error: string }
/** Created task descriptor. */
export interface Run { discussion?: boolean; id: string; message_id: string; status: RunStatus; connection_id: string; connection_name: string; model: string }
/** Authoritative JSON output snapshot; unchanged heartbeats carry no message payload. */
export interface RunPollPage { cursor: number; changed: boolean; terminal: boolean; run: Run; messages: Message[] }
/** Normalized backend stream event. */
export interface RunEvent { messages?: Message[]; type: 'snapshot' | 'speaker' | 'member_event' | 'reply_done' | 'text' | 'reset' | 'reasoning' | 'tool' | 'done' | 'error' | 'citations' | 'sources'; item?: Message; message_id?: string; discussion?: boolean; text?: string; level?: 'info' | 'error'; created_at?: string; status?: RunStatus; message?: string; items?: KnowledgeCitation[]; sources?: WebSource[]; artifacts?: ToolArtifact[]; started_at?: string; finished_at?: string; duration_ms?: number | null; token_usage?: MessageTokenUsage; model_request_count?: number; reasoning_offset?: number; execution_id?: string; execution_stage?: 'started' | 'completed' | 'failed'; tool_confirmation?: ToolConfirmation; workspace_approval?: WorkspaceApproval; command_approval?: CommandApproval; command_detail?: CommandDetail; capability_notice?: 'workspace_command_blocked' }
/** Chat state retained while navigating between pages. */
export interface ChatState { submitting: boolean; recoveryNotice: string; conversations: Conversation[]; messages: Message[]; activeId: string; pendingConversationId: string; switching: boolean; run: Run | null; busy: boolean; loading: boolean; error: string; selection: ModelSelection; personaId: string; personaIds: string[]; selectionSaving: boolean; nextCursor: string | null; hasMore: boolean; olderLoading: boolean; olderError: string; historyRevision: number }

/** Accepted turn and its authoritative message pair, avoiding a separate history request. */
export interface SubmittedTurn { run: Run; conversation: Conversation; messages: MessagePage; replace_user_id: string }
