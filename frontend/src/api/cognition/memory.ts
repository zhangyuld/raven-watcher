import { getTransport, request, responseError } from '@/http/request'
import type { Conversation } from '@/types/chat'
import type { MemoryStatus, MemorySettings, MemoryRestorePreview, MemoryRestoreResult } from '@/types/memory'

/** Read backup health and index compatibility without starting a rebuild. */
export function getMemoryStatus(): Promise<MemoryStatus> { return request('/memory/status') }
/** Explicit bounded recall preferences for future answers. */
export function saveMemorySettings(value: MemorySettings): Promise<MemoryStatus> { return request('/memory/settings', { method: 'PUT', body: value }) }
/** Conversation consent persisted independently of the user's current text draft. */
interface ConversationMemoryParams { conversationId: string; enabled: boolean }
/** Disable both cross-session reads and extraction while retaining existing canonical memory. */
export function setConversationMemory({ conversationId, enabled }: ConversationMemoryParams): Promise<Conversation> { return request(`/conversations/${encodeURIComponent(conversationId)}/memory`, { method: 'PUT', body: { enabled } }) }
/** Retry publishing atomic local memory snapshots. */
export function syncMemoryFiles(): Promise<MemoryStatus> { return request('/memory/sync', { method: 'POST' }) }
/** Explicitly start a new optional embedding generation. */
export function rebuildMemoryIndex(): Promise<void> { return request('/memory/index/rebuild', { method: 'POST' }) }
/** Cancel a staged generation without dropping canonical records. */
export function cancelMemoryIndex(): Promise<void> { return request('/memory/index/cancel', { method: 'POST' }) }
/** Selection is null for all owners, including personas that were deleted from settings. */
interface ExportMemoryParams { persona_ids: string[] | null }
/** Download portable JSONL, Markdown and change history without provider keys or vectors. */
export async function exportMemory(value: ExportMemoryParams): Promise<Blob> {
  const transport = await getTransport()
  const response = await fetch(transport.baseUrl + '/memory/export', { method: 'POST', headers: transport.headers, body: JSON.stringify(value), signal: AbortSignal.timeout(180000) })
  if (!response.ok) throw await responseError(response)
  return response.blob()
}
/** User-selected ZIP; no native filesystem paths are sent to the backend. */
interface PreviewMemoryParams { file: File }
/** Upload a bounded archive and obtain a non-mutating version/conflict preview. */
export async function previewMemoryRestore({ file }: PreviewMemoryParams): Promise<MemoryRestorePreview> {
  if (file.size > 50 * 1024 * 1024) throw new Error('恢复文件不能超过50MB')
  const transport = await getTransport()
  const response = await fetch(transport.baseUrl + '/memory/restore/preview', { method: 'POST', headers: { Authorization: transport.headers.Authorization!, 'Content-Type': 'application/zip' }, body: file, signal: AbortSignal.timeout(180000) })
  if (!response.ok) throw await responseError(response)
  return response.json()
}
/** Explicitly reviewed original-owner to destination-owner mapping. */
interface RestoreMemoryParams { preview_id: string; mapping: Record<string, string>; create_personas: boolean }
/** Merge with local revisions after creating a backup; conflicts preserve local data. */
export function restoreMemory(value: RestoreMemoryParams): Promise<MemoryRestoreResult> { return request('/memory/restore', { method: 'POST', body: value }) }
/** Synopsis to correct without affecting its original messages. */
interface UpdateSummaryParams { id: string; text: string }
/** Human edits stop subsequent automatic replacement of the synopsis. */
export function updateMemorySummary({ id, text }: UpdateSummaryParams): Promise<MemoryStatus> { return request(`/memory/summaries/${encodeURIComponent(id)}`, { method: 'PUT', body: { text } }) }
/** Synopsis whose removal should also prevent automatic recreation. */
interface DeleteSummaryParams { id: string }
/** Forget a synopsis while retaining its source conversation. */
export function deleteMemorySummary({ id }: DeleteSummaryParams): Promise<MemoryStatus> { return request(`/memory/summaries/${encodeURIComponent(id)}`, { method: 'DELETE' }) }
/** Persona whose actual eligible historical chats may be compacted. */
interface SummarizeHistoryParams { persona_id: string }
/** Explicitly generate user-excerpt synopses, without additional model requests. */
export function summarizeMemoryHistory(value: SummarizeHistoryParams): Promise<MemoryStatus> { return request('/memory/history', { method: 'POST', body: value }) }
