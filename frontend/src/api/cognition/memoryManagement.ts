import { getTransport, request, responseError } from '@/http/request'
import type { GraphImportPreview } from './graphManagement'

/** Memory workbook rows use the same bounded preview/report protocol as graph imports. */
export type MemoryImportPreview = GraphImportPreview
/** Counts remain visible after the import dialog closes. */
export interface MemoryImportResult { memories: number; skipped: number; invalid: number }
/** Download a memory template containing current-account persona identity hints. */
export async function getMemoryTemplate(): Promise<Blob> {
  const transport = await getTransport()
  const response = await fetch(transport.baseUrl + '/cognition/memory-import/template', { headers: transport.headers, signal: AbortSignal.timeout(30000) })
  if (!response.ok) throw await responseError(response)
  return response.blob()
}
/** Explicitly chosen local workbook, separate from portable archive recovery. */
interface MemoryPreviewInput { file: File }
/** Preview row validation without modifying memory or invoking a model. */
export async function previewMemoryImport({ file }: MemoryPreviewInput): Promise<MemoryImportPreview> {
  if (!file.name.toLowerCase().endsWith('.xlsx') || file.size > 2 * 1024 * 1024) throw new Error('请选择不超过2MB的xlsx文件')
  const transport = await getTransport()
  const response = await fetch(transport.baseUrl + '/cognition/memory-import/preview', { method: 'POST', headers: { ...transport.headers, 'Content-Type': 'application/octet-stream' }, body: file, signal: AbortSignal.timeout(60000) })
  if (!response.ok) throw await responseError(response)
  return response.json() as Promise<MemoryImportPreview>
}
/** Preview explicitly approved after its row counts and conflicts have been shown. */
interface MemoryConfirmationInput { previewId: string }
/** Revalidate and import effective rows without overwriting existing memories. */
export function confirmMemoryImport({ previewId }: MemoryConfirmationInput): Promise<MemoryImportResult> { return request('/cognition/memory-import/confirm', { method: 'POST', body: { preview_id: previewId } }) }
