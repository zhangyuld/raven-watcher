/** Conservative cross-session recall cap; applies to an entire multi-persona discussion. */
export interface MemorySettings { token_budget: number }
/** User-owned compact synopsis; imported and human-edited records remain protected. */
export interface MemorySummary { id: string; persona_id: string; text: string; updated_at: string; conversation_id: string }
/** Disposable embedding generation progress. */
export interface MemoryIndexJob { status: 'idle' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'; completed: number; total: number; error: string }
/** Canonical-data and portable-file health, independently of embedding availability. */
export interface MemoryStatus { settings: MemorySettings; directory: string; sync_error: string; synced_at: string; records: number; indexed: number; index_compatible: boolean; job: MemoryIndexJob; summaries: MemorySummary[] }
/** Sanitized identity metadata; contains neither prompts nor provider credentials. */
export interface MemoryOwner { id: string; name: string; count?: number }
/** A validated restore preview never mutates current records. */
export interface MemoryRestorePreview { preview_id: string; owners: MemoryOwner[]; personas: MemoryOwner[]; total: number; counts: { new: number; updated: number; conflicts: number; deleted: number; skipped: number } }
/** Transactional restore outcome and automatically created backup. */
export interface MemoryRestoreResult { restored: number; skipped: number; backup: string; message: string }
