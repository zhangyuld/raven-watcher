import { request } from '@/http/request'
import type { MessageExtractions } from '@/types/cognition'
import type { BulkReviewResult } from '@/types/cognition'
import type { FactStatus, GraphOwnerFilter, CognitionSettings, CognitionPage, MemoryFact, MemoryDraft, GraphEntity, EntityDraft, GraphRelation, RelationDraft, ExtractionSource, ExtractionJob, GraphView } from '@/types/cognition'
import type { KnowledgePreview } from '@/types/knowledge'

/** Exact assistant reply whose background candidate extraction should be inspected. */
interface MessageExtractionsParams { messageId: string }
/** Read per-message candidate progress without reopening or extending the answer stream. */
export function getMessageExtractions(params: MessageExtractionsParams): Promise<MessageExtractions> { return request(`/cognition/messages/${encodeURIComponent(params.messageId)}/extractions`) }

/** Load cognition preferences independently of the RAG embedding configuration. */
export function getCognitionSettings(): Promise<CognitionSettings> { return request('/cognition/settings') }
/** Save only explicit user-controlled cognition switches. */
export function saveCognitionSettings(value: CognitionSettings): Promise<CognitionSettings> { return request('/cognition/settings', { method: 'PUT', body: value }) }
/** Domain whose existing pending records the user explicitly approves. */
interface BulkReviewInput { mode: 'memory' | 'graph' }
/** Confirm every pending record in the domain, including those outside the displayed page. */
export function reviewAllCandidates({ mode }: BulkReviewInput): Promise<BulkReviewResult> { return request(`/cognition/review-all/${mode}`, { method: 'POST' }) }
/** Server-side list filters. */
interface ListInput { query?: string; status?: string; statuses?: FactStatus[]; area?: 'all' | 'candidates' | 'facts'; persona_id?: string; page?: number; page_size?: number }
/** Find memories including pending, confirmed and historical states. */
export function listMemories({ query = '', status = '', statuses, area = 'all', persona_id = '__all__', page = 1, page_size = 50 }: ListInput = {}): Promise<CognitionPage<MemoryFact>> { return request(`/cognition/memories?query=${encodeURIComponent(query)}&status=${encodeURIComponent(statuses?.join(',') ?? status)}&area=${area}&persona_id=${encodeURIComponent(persona_id)}&page=${page}&page_size=${page_size}`) }
/** Explicit memory edit or creation payload. */
interface MemoryInput { id?: string; value: MemoryDraft }
/** Save a manual fact; edits do not silently resolve other conflicting memories. */
export function saveMemory({ id, value }: MemoryInput): Promise<MemoryFact> { return request('/cognition/memories' + (id ? `/${encodeURIComponent(id)}` : ''), { method: id ? 'PUT' : 'POST', body: value }) }
/** User review decision for a candidate and any conflicting confirmed facts. */
interface ReviewInput { kind: 'memory' | 'entity' | 'relation'; id: string; action: 'confirm' | 'replace' | 'keep' | 'reject' }
/** Confirm, reject or explicitly resolve a candidate conflict. */
export function reviewFact({ kind, id, action }: ReviewInput): Promise<void> { return request(`/cognition/review/${kind}/${encodeURIComponent(id)}`, { method: 'POST', body: { action } }) }
/** A fact selected for explicit forgetting. */
interface DeleteInput { kind: 'memory' | 'entity' | 'relation'; id: string }
/** Forget a fact and invalidate dependent evidence. */
export function deleteFact({ kind, id }: DeleteInput): Promise<void> { return request(`/cognition/facts/${kind}/${encodeURIComponent(id)}`, { method: 'DELETE' }) }
/** Server-side node filters. */
/** Filters for the entity list and entity picker. */
interface EntityListInput { owner_scope?: GraphOwnerFilter; query?: string; status?: string; statuses?: FactStatus[]; area?: 'all' | 'candidates' | 'facts'; page?: number; page_size?: number; eligible?: boolean; exclude_id?: string }
/** List entities with their source evidence. */
export function listEntities({ query = '', status = '', statuses, area = 'all', page = 1, page_size = 50, eligible = false, exclude_id = '', owner_scope = '' }: EntityListInput = {}): Promise<CognitionPage<GraphEntity>> { return request(`/cognition/entities?query=${encodeURIComponent(query)}&status=${encodeURIComponent(statuses?.join(',') ?? status)}&area=${area}&page=${page}&page_size=${page_size}&eligible=${eligible}&exclude_id=${encodeURIComponent(exclude_id)}&owner_scope=${encodeURIComponent(owner_scope)}`) }
/** Saved entity whose label is needed outside the current picker page. */
interface EntityParams { id: string }
/** Resolve a selected relation endpoint without loading all entities. */
export function getEntity({ id }: EntityParams): Promise<GraphEntity> { return request(`/cognition/entities/${encodeURIComponent(id)}`) }
/** Explicit node edit or creation. */
interface EntityInput { id?: string; value: EntityDraft }
/** Save a user-asserted node and aliases. */
export function saveEntity({ id, value }: EntityInput): Promise<GraphEntity> { return request('/cognition/entities' + (id ? `/${encodeURIComponent(id)}` : ''), { method: id ? 'PUT' : 'POST', body: value }) }
/** Server-projected effect of an entity merge. */
export interface EntityMergePreview { source_type: string; target_type: string; relations: number; self_loops: number; duplicates: number; target_owners: string[] | null; scope_mismatch: boolean; sources: { id: string; name: string; type: string; owners: string[] | null }[] }
/** Source entity merged into a different target. */
interface MergePreviewInput { sourceId: string; targetId: string; sourceIds?: string[] }
/** Read merge eligibility and affected relationship counts. */
export function previewEntityMerge({ sourceId, targetId, sourceIds = [] }: MergePreviewInput): Promise<EntityMergePreview> {
  return request(`/cognition/entities/${encodeURIComponent(sourceId)}/merge-preview`, { method: 'POST', body: { target_id: targetId, source_ids: sourceIds } })
}
/** Source entity merged into a different target. */
interface MergeInput { sourceId: string; targetId: string; sourceIds?: string[]; alignScope?: boolean }
/** Merge nodes, relation endpoints and evidence after explicit user confirmation. */
export function mergeEntities({ sourceId, targetId, sourceIds = [], alignScope = false }: MergeInput): Promise<void> { return request(`/cognition/entities/${encodeURIComponent(sourceId)}/merge`, { method: 'POST', body: { target_id: targetId, source_ids: sourceIds, align_scope: alignScope } }) }
/** Server-side edge filters. */
/** Filters for the relation list and entity details. */
interface RelationListInput { owner_scope?: GraphOwnerFilter; query?: string; status?: string; statuses?: FactStatus[]; area?: 'all' | 'candidates' | 'facts'; page?: number; page_size?: number; entity_id?: string }
/** List relationships and their exact endpoint names. */
export function listRelations({ query = '', status = '', statuses, area = 'all', page = 1, page_size = 50, entity_id = '', owner_scope = '' }: RelationListInput = {}): Promise<CognitionPage<GraphRelation>> { return request(`/cognition/relations?query=${encodeURIComponent(query)}&status=${encodeURIComponent(statuses?.join(',') ?? status)}&area=${area}&page=${page}&page_size=${page_size}&entity_id=${encodeURIComponent(entity_id)}&owner_scope=${encodeURIComponent(owner_scope)}`) }
/** Explicit relationship edit or creation. */
interface RelationInput { id?: string; value: RelationDraft }
/** Save an edge with source evidence and validity dates. */
export function saveRelation({ id, value }: RelationInput): Promise<GraphRelation> { return request('/cognition/relations' + (id ? `/${encodeURIComponent(id)}` : ''), { method: id ? 'PUT' : 'POST', body: value }) }
/** Load the complete valid graph, optionally filtered by a keyword neighborhood. */
export function getGraph(query = ''): Promise<GraphView> { return request(`/cognition/graph?query=${encodeURIComponent(query)}`) }
/** Read eligible user messages, active document chunks and confirmed memories. */
export function listExtractionSources(): Promise<ExtractionSource[]> { return request('/cognition/sources') }
/** Explicit extraction authorization for one selected source. */
interface ExtractInput { mode: 'memory' | 'graph'; source_kind: ExtractionSource['kind']; source_id: string }
/** Schedule candidates using the selected conversation or current chat model. */
export function extractCandidates(value: ExtractInput): Promise<ExtractionJob> { return request('/cognition/extractions', { method: 'POST', body: value }) }
/** Read durable candidate extraction jobs. */
export function listExtractions(): Promise<ExtractionJob[]> { return request('/cognition/extractions') }
/** Stop an extraction and acknowledge upstream cancellation. */
export function cancelExtraction(id: string): Promise<void> { return request(`/cognition/extractions/${encodeURIComponent(id)}/cancel`, { method: 'POST' }) }
/** Retry a failed/cancelled/interrupted source while it remains valid. */
export function retryExtraction(id: string): Promise<ExtractionJob> { return request(`/cognition/extractions/${encodeURIComponent(id)}/retry`, { method: 'POST' }) }
/** Resolve memory/graph citation evidence live, invalidating modified or deleted facts. */
export function getCognitionPreview(id: string): Promise<KnowledgePreview> { return request(`/cognition/citations/${encodeURIComponent(id)}`) }


/** Return durable batch progress. */
export function listExtractionBatches(): Promise<import('@/types/cognition').ExtractionBatch[]> { return request('/cognition/batches') }
/** Historical user-message scope, independent from display pagination. */
export function listBatchConversations(): Promise<{ id: string; title: string; memory_enabled: boolean }[]> { return request('/cognition/batch/conversations') }
/** One explicit queue with optional selected failures; disabled-chat sources remain excluded. */
interface BatchExtractionInput { conversation_ids?: string[]; modes: ('memory' | 'graph')[]; retry_failed?: boolean; job_ids?: string[]; force?: boolean }
/** Start bounded sequential extraction and return immediately. */
export function startExtractionBatch(value: BatchExtractionInput): Promise<import('@/types/cognition').ExtractionBatch> { return request('/cognition/batches', { method: 'POST', body: value }) }
/** Stop the current queue and upstream child request. */
export function stopExtractionBatch(): Promise<void> { return request('/cognition/batches/cancel', { method: 'POST' }) }
/** Exact reply and extraction domain to regenerate. */
interface RetryMessageInput { messageId: string; mode: 'memory' | 'graph' }
/** Re-extract a historical reply's original user message. */
export function retryMessageExtraction({ messageId, mode }: RetryMessageInput): Promise<ExtractionJob> { return request(`/cognition/messages/${encodeURIComponent(messageId)}/extractions/${mode}`, { method: 'POST' }) }
/** Read private failed output only after a user opens details. */
export function getExtractionDiagnostic(id: string): Promise<import('@/types/cognition').ExtractionDiagnostic> { return request(`/cognition/extractions/${encodeURIComponent(id)}/diagnostic`) }
/** Identify a failed extraction attached to a specific assistant reply. */
interface MessageDiagnosticParams { messageId: string; jobId: string }
/** Read one reply's failed extraction details through the browser gateway. */
export function getMessageDiagnostic({ messageId, jobId }: MessageDiagnosticParams): Promise<import('@/types/cognition').ExtractionDiagnostic> {
  return request(`/cognition/messages/${encodeURIComponent(messageId)}/extractions/${encodeURIComponent(jobId)}/diagnostic`)
}
/** Revalidate saved output locally without generating another model response. */
export function reparseExtraction(id: string): Promise<ExtractionJob> { return request(`/cognition/extractions/${encodeURIComponent(id)}/reparse`, { method: 'POST' }) }
/** Read scores, archive recovery and maintenance results. */
export function getMaintenance(): Promise<import('@/types/cognition').MaintenanceOverview> { return request('/cognition/maintenance') }
/** Explicit local periodic maintenance settings. */
interface MaintenanceInput { enabled: boolean; interval_hours: number }
/** Save coalesced maintenance schedule. */
export function saveMaintenance(value: MaintenanceInput): Promise<import('@/types/cognition').MaintenanceOverview> { return request('/cognition/maintenance/settings', { method: 'PUT', body: value }) }
/** Run deterministic maintenance without model generation. */
export function runMaintenance(): Promise<void> { return request('/cognition/maintenance/run', { method: 'POST' }) }
/** Restore and protect one live archived record. */
export function restoreCognition(id: string): Promise<void> { return request(`/cognition/maintenance/restore/${encodeURIComponent(id)}`, { method: 'POST' }) }
/** Explicit user importance decision. */
interface PinInput { id: string; pinned: boolean }
/** Protect important facts from automatic retirement. */
export function pinCognition({ id, pinned }: PinInput): Promise<import('@/types/cognition').CognitionQuality> { return request(`/cognition/quality/${encodeURIComponent(id)}`, { method: 'PUT', body: { pinned } }) }
