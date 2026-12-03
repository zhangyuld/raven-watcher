import { request, getTransport, responseError } from '@/http/request'
import type { EmbeddingSettings, KnowledgeLibrary, KnowledgeDocument, KnowledgeJob, KnowledgePreview, KnowledgeFolders } from '@/types/knowledge'

/** Load collection metadata without triggering retrieval or embedding. */
export function listLibraries(): Promise<KnowledgeLibrary[]> { return request('/knowledge/libraries') }
/** Read the separately persisted embedding configuration. */
export function getEmbedding(): Promise<EmbeddingSettings> { return request('/knowledge/embedding') }
/** Save/test payload references an existing encrypted connection. */
interface EmbeddingInput { connection_id: string; model: string; consent: boolean }
/** Test embeddings without committing an editor draft. */
export function testEmbedding(value: EmbeddingInput): Promise<{ dimension: number; message: string }> { return request('/knowledge/embedding/test', { method: 'POST', body: value }) }
/** Validate and persist an embedding space, marking incompatible indexes for rebuild. */
export function saveEmbedding(value: EmbeddingInput): Promise<EmbeddingSettings> { return request('/knowledge/embedding', { method: 'PUT', body: value }) }
/** One collection editor payload. */
interface LibraryInput { name: string; is_default: boolean }
/** Create a named collection. */
export function createLibrary(value: LibraryInput): Promise<KnowledgeLibrary> { return request('/knowledge/libraries', { method: 'POST', body: value }) }
/** Existing collection update. */
interface LibraryUpdate extends LibraryInput { id: string }
/** Rename or change default participation without altering documents. */
export function updateLibrary({ id, ...value }: LibraryUpdate): Promise<KnowledgeLibrary> { return request(`/knowledge/libraries/${encodeURIComponent(id)}`, { method: 'PUT', body: value }) }
/** Delete a collection and all owned source versions and indexes. */
export function deleteLibrary(id: string): Promise<void> { return request(`/knowledge/libraries/${encodeURIComponent(id)}`, { method: 'DELETE' }) }
/** List imported files for a collection. */
export function listDocuments(id: string): Promise<KnowledgeDocument[]> { return request(`/knowledge/libraries/${encodeURIComponent(id)}/documents`) }
/** Read recent durable tasks for a collection. */
export function listJobs(id: string): Promise<KnowledgeJob[]> { return request(`/knowledge/libraries/${encodeURIComponent(id)}/jobs`) }
/** Terminal task selected for removal from the visible history. */
interface DismissJobInput { id: string }
/** Hide a task entry without removing its document or index. */
export function dismissJob({ id }: DismissJobInput): Promise<void> { return request(`/knowledge/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }) }
/** Multipart upload targeting a collection or an explicit existing document version. */
interface ImportInput { libraryId: string; file: File; documentId?: string }
/** Upload a bounded file through the authenticated local transport. */
export async function importDocument({ libraryId, file, documentId }: ImportInput): Promise<{ duplicate: boolean; job?: KnowledgeJob | null }> {
  const transport = await getTransport(), body = new FormData()
  body.append('file', file)
  const path = documentId ? `/knowledge/documents/${encodeURIComponent(documentId)}/update` : `/knowledge/libraries/${encodeURIComponent(libraryId)}/documents`
  const headers = new Headers(transport.headers)
  headers.delete('Content-Type')
  const response = await fetch(transport.baseUrl + path, { method: 'POST', headers, body, signal: AbortSignal.timeout(180000) })
  if (!response.ok) throw await responseError(response)
  return response.json()
}
/** Remove original file versions and retrieval evidence. */
export function deleteDocument(id: string): Promise<void> { return request(`/knowledge/documents/${encodeURIComponent(id)}`, { method: 'DELETE' }) }
/** Rebuild using the current embedding space. */
export function rebuildDocument(id: string): Promise<KnowledgeJob> { return request(`/knowledge/documents/${encodeURIComponent(id)}/rebuild`, { method: 'POST' }) }
/** Cancel work after acknowledging any outstanding embedding request. */
export function cancelJob(id: string): Promise<void> { return request(`/knowledge/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }) }
/** Retry persisted failed, cancelled or interrupted work. */
export function retryJob(id: string): Promise<KnowledgeJob> { return request(`/knowledge/jobs/${encodeURIComponent(id)}/retry`, { method: 'POST' }) }
/** Source preview coordinates. */
interface PreviewInput { documentId?: string; citationId?: string; offset?: number }
/** Load paged extracted source or the exact cited chunk. */
export function getPreview({ documentId, citationId, offset = 0 }: PreviewInput): Promise<KnowledgePreview> { return request(citationId ? `/knowledge/citations/${encodeURIComponent(citationId)}` : `/knowledge/documents/${encodeURIComponent(documentId!)}/preview?offset=${offset}`) }

/** Read managed paths and scanner/batch progress without starting embeddings. */
export function getKnowledgeFolders(): Promise<KnowledgeFolders> { return request('/knowledge/folders') }
/** Independently persisted automatic folder scanning preference. */
interface ScanSettingsInput { enabled: boolean }
/** Pause or enable application-owned recursive polling. */
export function saveKnowledgeScanning(value: ScanSettingsInput): Promise<KnowledgeFolders> { return request('/knowledge/folders', { method: 'PUT', body: value }) }
/** Compare all supported files in both roots, including nested directories. */
export function scanKnowledgeFolders(): Promise<KnowledgeFolders> { return request('/knowledge/folders/scan', { method: 'POST' }) }
/** Explicitly re-index all available files using the saved embedding configuration. */
export function rebuildAllKnowledge(): Promise<KnowledgeFolders> { return request('/knowledge/rebuild-all', { method: 'POST' }) }
/** Cancel the aggregate batch and await its current embedding request. */
export function cancelKnowledgeRebuild(): Promise<KnowledgeFolders> { return request('/knowledge/rebuild-all/cancel', { method: 'POST' }) }
