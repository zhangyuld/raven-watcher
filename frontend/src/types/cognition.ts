/** Independent global retrieval, extraction and automatic-admission switches. */
export interface CognitionSettings { memory_enabled: boolean; graph_enabled: boolean; automatic_memory: boolean; automatic_graph: boolean; auto_save_memory: boolean; auto_save_graph: boolean }
/** Source-bound maintenance entry; human edits take priority over later extraction. */
export interface CognitionChange { id: string; action: string; before_value: Record<string, unknown>; after_value: Record<string, unknown>; source_kind: string; created_at: string }
/** Explicit historical-candidate batch review outcome. */
export interface BulkReviewResult { reviewed: number; skipped: number; errors: string[] }
/** Candidate and historical fact lifecycle. */
export type FactStatus = 'pending' | 'confirmed' | 'rejected' | 'superseded' | 'expired'
/** Immutable evidence referenced by a fact. */
export interface EvidenceSource { id: string; kind: 'manual' | 'message' | 'document' | 'memory' | 'archive'; origin_id: string; title: string; text: string; locator: string; created_at: string }
/** A memory conflict is never resolved automatically by the model. */
export interface MemoryConflict { id: string; content: string }
/** User-confirmed memory or review candidate, independently stored from vector indexes. */
export interface MemoryFact { retained?: boolean; persona_id?: string; id: string; category: string; key: string; content: string; status: FactStatus; expires_at: string; created_at: string; updated_at: string; conflicts: MemoryConflict[]; sources: EvidenceSource[]; history?: CognitionChange[]; quality?: CognitionQuality }
/** Editable memory fields; edits are explicit user assertions with their own provenance. */
export interface MemoryDraft { persona_id?: string; category: string; key: string; content: string; expires_at: string }
/** Graph node and aliases used for exact/keyword matching. */
/** Filter by stored graph ownership. An empty value shows all records. */
export type GraphOwnerFilter = '' | 'shared' | 'unassigned' | `persona:${string}`
/** Stored graph owner IDs. Null is unassigned and an empty list is shared. */
export interface GraphFactScope { scope_owners?: string[] | null }
export interface GraphEntity extends GraphFactScope { retained?: boolean; retained_by_relation?: boolean; id: string; name: string; entity_type: string; aliases: string[]; status: FactStatus; created_at: string; updated_at: string; sources: EvidenceSource[]; history?: CognitionChange[]; quality?: CognitionQuality }
/** Graph edge with explicit endpoints and validity dates. */
/** Lightweight identity returned for relation endpoints. */
export type GraphEntityLabel = Pick<GraphEntity, 'name' | 'entity_type' | 'scope_owners'>

export interface GraphRelation extends GraphFactScope { subject_entity?: GraphEntityLabel; object_entity?: GraphEntityLabel; retained?: boolean; retained_by_relation?: boolean; id: string; subject_id: string; predicate: string; object_id: string; subject: string; object: string; status: FactStatus; note: string; valid_from: string; valid_until: string; created_at: string; updated_at: string; sources: EvidenceSource[]; history?: CognitionChange[]; quality?: CognitionQuality }
/** Editable graph node fields. */
export interface EntityDraft { name: string; entity_type: string; aliases: string[]; scope_owners?: string[] }
/** Editable graph edge fields. */
export interface RelationDraft { subject_id: string; predicate: string; object_id: string; note: string; valid_from: string; valid_until: string }
/** Source picker never offers assistant replies as user facts. */
export interface ExtractionSource { kind: 'message' | 'document' | 'memory'; id: string; title: string; preview: string }
/** Durable extraction lifecycle. */
export interface ExtractionJob { admission?: 'automatic' | 'review'; summary?: Record<string, number>; id: string; mode: 'memory' | 'graph'; source_kind?: ExtractionSource['kind']; source_id: string; title: string; status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'; error: string; count: number; created_at: string }
/** Validated per-turn extraction snapshot, distinct from subsequently reviewed or edited records. */
export type ExtractionResult = { kind: 'memory'; category: string; key: string; content: string; quote: string } | { kind: 'entity'; name: string; entity_type: string; aliases: string[]; quote: string } | { kind: 'relation'; subject: string; predicate: string; object: string; quote: string }
/** Extraction tasks bound to one assistant message, including their immutable result snapshots. */
export interface MessageExtractions { message_id: string; conversation_id: string; items: (Pick<ExtractionJob, 'id' | 'mode' | 'status' | 'count' | 'error' | 'admission' | 'summary'> & { result: (ExtractionResult & { action?: 'added' | 'updated' | 'reused' | 'protected' | 'blocked' | 'skipped'; record_id?: string; reason?: string })[] })[] }
/** Server-side filtered page, independent from the full graph canvas. */
export interface CognitionPage<T> { items: T[]; total: number; page: number; page_size: number }
/** Independently paged management lists. */
export type CognitionList = 'memories' | 'entities' | 'relations'
/** Page navigation requested by the module-local pagination control. */
export interface CognitionPageChange { page: number; pageSize: number }
/** Canvas payload omits provenance; the existing fact endpoint supplies details on demand. */
export type GraphCanvasNode = Pick<GraphEntity, 'id' | 'name' | 'entity_type' | 'aliases' | 'scope_owners'>
/** Lightweight directed edge, independent of management-list pages. */
export type GraphCanvasEdge = Pick<GraphRelation, 'id' | 'subject_id' | 'object_id' | 'subject' | 'object' | 'predicate' | 'note'>
/** Complete confirmed graph rendered by G6 Canvas without a list-page limit. */
export interface GraphView { entities: GraphCanvasNode[]; relations: GraphCanvasEdge[]; truncated: boolean }
/** Independent graph workspace views and their retained local filters. */
export type GraphTab = 'graph' | 'entities' | 'relations'
/** List filters stay local to their graph tab or memory workspace. */
export interface CognitionFilters { owner_scope?: GraphOwnerFilter; query: string; statuses: FactStatus[] }
/** Each graph view retains its own filter and parent viewport position. */
export interface GraphTabsState { active: GraphTab; filters: Record<GraphTab, CognitionFilters>; scroll: Record<GraphTab, { top: number; left: number }> }
/** Module-local settings and editor state; nothing is persisted in browser storage. */
export interface CognitionState { personaId: string; settings: CognitionSettings; loading: boolean; busy: boolean; error: string; result: string; query: string; statuses: FactStatus[]; sources: ExtractionSource[]; sourceKey: string; jobs: ExtractionJob[]; memories: CognitionPage<MemoryFact>; entities: CognitionPage<GraphEntity>; relations: CognitionPage<GraphRelation>; graph: GraphView }

/** Local evidence heuristics; scores are not a guarantee of truth. */
export interface CognitionQuality { importance: number; factuality: number; freshness: number; confidence: number; score: number; reason: string; pinned?: boolean; human_reviewed?: boolean }
/** Durable sequential queue progress without source text. */
export interface ExtractionBatch { id: string; created_at: string; status: string; total: number; completed: number; failed: number; skipped: number; errors: { source_id?: string; mode?: string; error: string }[] }
/** Private details fetched only when explicitly opened. */
/** Original JSON value and its state before normalization. */
export interface ExtractionDiagnosticField {
  name: 'memories' | 'entities' | 'relations'
  status: 'array' | 'empty' | 'invalid' | 'missing'
  value: string
}

/** Private diagnostic data for one model attempt. */
export interface ExtractionDiagnosticAttempt {
  number: number
  output: string
  parser_output?: string
  issue: string
  stage: 'request' | 'parse' | 'validation' | 'legacy'
  finish_reason: string
  partial: boolean
  object_count: number | null
  fields: ExtractionDiagnosticField[]
  syntax: { line: number; column: number; message: string; excerpt: string } | null
}

/** Detail requested explicitly by the user, separate from job summaries. */
export interface ExtractionDiagnostic {
  issue: string
  can_replay: boolean
  responses: ExtractionDiagnosticAttempt[]
}
/** Reversible local maintenance overview. */
export interface MaintenanceOverview { archives: { id: string; label: string; kind: string; reason: string; created_at: string }[]; history: { created_at: string; archived: number; merged: number; compressed: number; model_calls: number; suggestions: { kind: string; source: string; target: string; label: string }[] }[]; settings: { enabled: boolean; interval_hours: number }; token_usage: number }
/** List operations accept explicit current-page identities, never a filter-wide selection. */
export type FactKind = 'memory' | 'entity' | 'relation'
/** Available human-reviewed batch lifecycle operations. */
export type FactBatchAction = 'delete' | 'pin' | 'unpin' | 'retain' | 'release' | 'confirm' | 'reject'
/** Per-record outcomes keep unsuccessful current-page records selectable for retry. */
export interface FactBatchResult { succeeded: string[]; skipped: { id: string; reason: string }[]; failed: { id: string; reason: string }[] }
