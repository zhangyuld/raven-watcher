import { getTransport, request, responseError } from '@/http/request'
import type { GraphEntity, GraphRelation } from '@/types/cognition'

/** One spreadsheet row's validation outcome. */
export interface GraphImportRow { sheet: string; row: number; status: 'valid' | 'skipped' | 'invalid'; message: string }
/** Account-local workbook preview; no graph records exist until confirmation. */
export interface GraphImportPreview { preview_id: string; items: GraphImportRow[]; valid: number; skipped: number; invalid: number }
/** Atomic publication result for valid rows. */
export interface GraphImportResult { entities: number; relations: number; skipped: number; invalid: number }
/** Explicit fact protection choice. */
interface RetentionInput { kind: 'memory' | 'entity' | 'relation'; id: string; enabled: boolean }
/** Change retention independently of the original conversation. */
export function setGraphRetention({ kind, id, enabled }: RetentionInput): Promise<{ saved: boolean; exists: boolean }> { return request(`/cognition/retention/${kind}/${encodeURIComponent(id)}`, { method: 'PUT', body: { enabled } }) }
/** Current identity selected outside the loaded list page. */
interface DetailInput { kind: 'entity' | 'relation'; id: string }
/** Refresh a live graph fact and its retention metadata. */
export function getGraphFact({ kind, id }: DetailInput): Promise<GraphEntity | GraphRelation> { return request(`/cognition/facts/${kind}/${encodeURIComponent(id)}`) }
/** Download the workbook through the existing authenticated transport. */
export async function getGraphTemplate(): Promise<Blob> {
  const transport = await getTransport()
  const response = await fetch(transport.baseUrl + '/cognition/import/template', { headers: transport.headers, signal: AbortSignal.timeout(30000) })
  if (!response.ok) throw await responseError(response)
  return response.blob()
}
/** Workbook selected explicitly by the user. */
interface PreviewInput { file: File }
/** Upload a bounded XLSX file as raw bytes, retaining CSRF headers for browser sessions. */
export async function previewGraphImport({ file }: PreviewInput): Promise<GraphImportPreview> {
  if (!file.name.toLowerCase().endsWith('.xlsx') || file.size > 2 * 1024 * 1024) throw new Error('请选择不超过2MB的xlsx文件')
  const transport = await getTransport()
  const response = await fetch(transport.baseUrl + '/cognition/import/preview', { method: 'POST', headers: { ...transport.headers, 'Content-Type': 'application/octet-stream' }, body: file, signal: AbortSignal.timeout(60000) })
  if (!response.ok) throw await responseError(response)
  return response.json() as Promise<GraphImportPreview>
}
/** Preview explicitly approved for import. */
interface ConfirmationInput { previewId: string }
/** Publish valid preview rows after a fresh server-side validation. */
export function confirmGraphImport({ previewId }: ConfirmationInput): Promise<GraphImportResult> { return request('/cognition/import/confirm', { method: 'POST', body: { preview_id: previewId } }) }
