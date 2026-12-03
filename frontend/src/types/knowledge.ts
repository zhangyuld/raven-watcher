import type { ModelGroup } from '@/types/settings'

/** Independent embedding settings; the selected connection owns its encrypted credential. */
export interface EmbeddingSettings { connection_id: string; model: string; consent: boolean; dimension: number; fingerprint: string }
/** A user-managed collection and its default scope. */
export interface KnowledgeLibrary { id: string; name: string; kind: 'system' | 'user'; directory: string; is_default: boolean; document_count: number }
/** Imported document and the currently searchable version. */
export interface KnowledgeDocument { id: string; library_id: string; name: string; relative_path?: string; source_missing: boolean; active_version: string; indexed_fingerprint: string; needs_rebuild: boolean; chunk_count: number }
/** Aggregate explicit rebuilding progress across both directory roots. */
export interface KnowledgeBatch { status: 'idle' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'; total: number; completed: number; failed: number; error: string }
/** Per-file scan observation with a live index state resolved by the backend. */
export interface KnowledgeScanItem { library_id: string; library_name: string; path: string; document_id: string; action: 'added' | 'updated' | 'unchanged' | 'removed' | 'skipped' | 'deferred'; reason: string; index_status: 'waiting' | 'waiting_configuration' | 'needs_rebuild' | 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted' | 'missing' | 'deleted' | 'skipped'; index_error: string; locatable: boolean }
/** Persisted bounded scan snapshot; counters cover every observed file. */
export interface KnowledgeScanReport { scanned_at: string; counts: { found?: number; added?: number; updated?: number; unchanged?: number; skipped?: number; removed?: number; deferred?: number }; items: KnowledgeScanItem[]; detail_total: number }
/** Live directory paths, scan feedback and vector-space replacement gate. */
export interface KnowledgeFolders { development_user_path?: string; scan: KnowledgeScanReport | null; last_change: KnowledgeScanReport | null; last_manual: KnowledgeScanReport | null; system_path: string; user_path: string; enabled: boolean; ready: boolean; rebuild_required: boolean; pending: number; scanned_at: string; error: string; skipped: number; issues: { path: string; reason: string }[]; batch: KnowledgeBatch }
/** Durable indexing job, including interrupted work available for retry. */
export interface KnowledgeJob { finished_at: string; hidden_at: string; id: string; document_id: string; name: string; status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'; progress: number; error: string; created_at: string }
/** Observed retrieval evidence attached to one assistant message. */
export interface KnowledgeCitation { kind?: 'knowledge' | 'memory' | 'graph'; id: string; label: string; document_id: string; name: string; locator: string }
/** A plain-text source page or paragraph group; never rendered as executable content. */
export interface KnowledgeSection { text: string; locator: string }
/** Server-authoritative source preview. Deleted evidence returns unavailable. */
export interface KnowledgePreview { available: boolean; name: string; sections: KnowledgeSection[]; total: number; offset: number }
/** Local knowledge workspace state and an independent embedding draft. */
export interface KnowledgeState { highlightedId: string; folders: KnowledgeFolders | null; libraries: KnowledgeLibrary[]; documents: KnowledgeDocument[]; jobs: KnowledgeJob[]; selectedId: string; draft: EmbeddingSettings; loading: boolean; busy: boolean; error: string; result: string; groups: ModelGroup[] }
