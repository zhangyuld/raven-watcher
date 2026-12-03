import { request } from '@/http/request'
/** Resources maintained within the current account. */
export type RecallScopeKind = 'entity' | 'relation' | 'library' | 'document'
/** Null excludes unclassified resources, empty owners means shared. */
export interface RecallScopeItem { id: string; label: string; owners: string[] | null; inherited: boolean }
/** One independent scope-maintenance page. */
export interface RecallScopePage { items: RecallScopeItem[]; total: number; page: number; page_size: number }
/** Bounded source-based backfill proposal. */
export interface RecallScopePreview { preview_id: string; items: (RecallScopeItem & { kind: RecallScopeKind })[] }
/** Page-local filters. */
interface ScopeListInput { kind: RecallScopeKind; query: string; page: number; unassigned: boolean }
/** Read classification without changing retrieval settings. */
export function listRecallScopes(value: ScopeListInput): Promise<RecallScopePage> { return request(`/cognition/recall-scopes?kind=${value.kind}&query=${encodeURIComponent(value.query)}&page=${value.page}&page_size=50&unassigned=${value.unassigned}`) }
/** Explicit scope decision for selected resources. */
interface ScopeAssignment { kind: RecallScopeKind; identities: string[]; owners: string[] | null; inherit: boolean }
/** Save a resource batch independently from document indexing. */
export function assignRecallScopes(value: ScopeAssignment): Promise<{ updated: number }> { return request('/cognition/recall-scopes', { method: 'PUT', body: value }) }
/** Preview only ownership supported by captured conversation metadata. */
export function previewRecallScopes(): Promise<RecallScopePreview> { return request('/cognition/recall-scopes/preview', { method: 'POST' }) }
/** Exact backfill proposal accepted by the user. */
interface ScopeConfirmation { previewId: string }
/** Revalidate provenance before accepting the proposal. */
export function confirmRecallScopes({ previewId }: ScopeConfirmation): Promise<{ updated: number }> { return request('/cognition/recall-scopes/confirm', { method: 'POST', body: { preview_id: previewId } }) }
