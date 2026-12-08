import { getTransport, request, responseError } from '@/http/request'
import type { ChatAttachment, NativeAttachmentResult } from '@/types/chat'

/** Maximum remaining attachment slots for the native file picker. */
interface ChooseChatAttachmentsParams { limit: number }
/** Import files selected through the trusted Windows picker. */
export function chooseChatAttachments({ limit }: ChooseChatAttachmentsParams): Promise<NativeAttachmentResult[]> {
  return window.desktop.chooseChatAttachments(limit)
}

/** Bounded reading view and per-file excerpt from the stored extraction. */
export interface AttachmentPreviewResult {
  kind: 'markdown' | 'text'
  text: string
  truncated: boolean
  model_text: string
  model_truncated: boolean
}

/** Host-issued identity for a document attachment. */
interface PreviewAttachmentParams { id: string }
/** Read a document projection without downloading its original file. */
export function previewAttachment({ id }: PreviewAttachmentParams): Promise<AttachmentPreviewResult> {
  return request(`/chat-attachments/${encodeURIComponent(id)}/preview`)
}

/** Explicitly selected input file and its cancellation owner. */
interface UploadAttachmentParams { file: File; signal?: AbortSignal }
/** Upload a file without treating multipart data as a JSON request. */
export async function uploadAttachment({ file, signal }: UploadAttachmentParams): Promise<ChatAttachment> {
  const { baseUrl, headers } = await getTransport()
  const body = new FormData()
  body.append('file', file)
  const response = await fetch(`${baseUrl}/chat-attachments`, { method: 'POST', headers: Object.fromEntries(Object.entries(headers).filter(([name]) => name !== 'Content-Type')), body, signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(180000)]) : AbortSignal.timeout(180000) })
  if (!response.ok) throw await responseError(response)
  return response.json() as Promise<ChatAttachment>
}

/** Host-issued attachment identity. */
interface AttachmentParams { id: string }
/** Restore a card from a durable draft without reading the entire input file. */
export function getAttachment({ id }: AttachmentParams): Promise<ChatAttachment> { return request(`/chat-attachments/${encodeURIComponent(id)}`) }

/** Host-issued attachment identity. */
interface ReadAttachmentParams { id: string; signal?: AbortSignal }
/** Read immutable attachment bytes through authenticated transport. */
export async function readAttachment({ id, signal }: ReadAttachmentParams): Promise<Blob> {
  const { baseUrl, headers } = await getTransport()
  const timeout = AbortSignal.timeout(60000)
  const response = await fetch(`${baseUrl}/chat-attachments/${encodeURIComponent(id)}/content`, { headers, signal: signal ? AbortSignal.any([signal, timeout]) : timeout })
  if (!response.ok) throw await responseError(response)
  return response.blob()
}

/** Removed draft file; referenced history is protected on the server. */
interface RemoveAttachmentParams { id: string }
/** Request collection after the updated draft has been durably saved. */
export function removeAttachment({ id }: RemoveAttachmentParams): Promise<{ saved: boolean }> { return request(`/chat-attachments/${encodeURIComponent(id)}`, { method: 'DELETE' }) }
