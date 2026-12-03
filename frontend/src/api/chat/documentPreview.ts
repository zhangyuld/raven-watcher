import { getTransport, responseError } from '@/http/request'
import { previewAttachment, readAttachment } from './attachments'
import { previewToolArtifact, readToolArtifact } from '@/api/tools'
import type { DocumentGrid, DocumentLayout, DocumentText, PreviewDocument } from '@/types/documentPreview'

/** Load the bounded text for either source. */
export function getDocumentText(item: PreviewDocument): Promise<DocumentText> {
  return item.source === 'attachment' ? previewAttachment(item) : previewToolArtifact(item)
}

/** Download the immutable original from the correct account endpoint. */
export function readPreviewDocument({ source, id }: PreviewDocument, signal?: AbortSignal): Promise<Blob> {
  return source === 'attachment' ? readAttachment({ id, signal }) : readToolArtifact({ id, signal })
}

interface LayoutInput { item: PreviewDocument; sheet: number; offset: number; signal: AbortSignal }
/** Read fixed page bytes or one grid page without placing credentials in the URL. */
export async function getDocumentLayout({ item, sheet, offset, signal }: LayoutInput): Promise<DocumentLayout> {
  const { baseUrl, headers } = await getTransport()
  const source = item.source === 'attachment' ? 'chat-attachments' : 'tool-artifacts'
  const response = await fetch(`${baseUrl}/${source}/${encodeURIComponent(item.id)}/layout?sheet=${sheet}&offset=${offset}`, {
    headers, signal: AbortSignal.any([signal, AbortSignal.timeout(90000)]),
  })
  if (!response.ok) throw await responseError(response)
  if (response.headers.get('Content-Type')?.startsWith('application/pdf')) {
    return { kind: 'pdf', data: new Uint8Array(await response.arrayBuffer()) }
  }
  return response.json() as Promise<DocumentGrid>
}
