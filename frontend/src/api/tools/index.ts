import { request } from '@/http/request'
import { getTransport, responseError } from '@/http/request'
import type { Tool, ToolAccess, ToolDraft, ToolArtifactPreview } from '@/types/tools'

/** List builtin tools and saved custom candidates. */
export function listTools(): Promise<Tool[]> { return request('/tools') }

/** Candidate source and metadata to validate and save. */
interface SaveCandidateParams { draft: ToolDraft }
/** Validate syntax and save a disabled candidate for user review. */
export function saveCandidate(params: SaveCandidateParams): Promise<{ message: string }> { return request('/tools/candidates', { method: 'POST', body: params.draft }) }

/** Explicit activation state for a user-owned Python tool. */
interface SetToolEnabledParams { name: string; enabled: boolean }
/** Update trusted tool activation for subsequent model turns. */
export function setToolEnabled(params: SetToolEnabledParams): Promise<{ saved: boolean }> { return request(`/tools/${encodeURIComponent(params.name)}/enabled`, { method: 'PUT', body: { enabled: params.enabled } }) }

/** Target project tool and its new distribution scope. */
interface SetToolAccessParams { name: string; access: ToolAccess }
/** Save the distribution scope of a development tool. */
export function setToolAccess({ name, access }: SetToolAccessParams): Promise<{ saved: boolean }> {
	return request(`/tools/${encodeURIComponent(name)}/access`, { method: 'PUT', body: { access } })
}

/** Identifier of an immutable tool-generated file. */
interface ToolArtifactParams { id: string; signal?: AbortSignal }
/** Read generated content without putting the process token in a URL. */
export async function readToolArtifact({ id, signal }: ToolArtifactParams): Promise<Blob> {
  if (!/^[0-9a-f]{32}$/.test(id)) throw new Error('生成文件标识无效')
  const { baseUrl, headers } = await getTransport()
  const timeout = AbortSignal.timeout(60000)
  const response = await fetch(`${baseUrl}/tool-artifacts/${id}`, { headers, signal: signal ? AbortSignal.any([signal, timeout]) : timeout })
  if (!response.ok) throw await responseError(response)
  return response.blob()
}

/** Host-issued identifier of the document to preview. */
interface PreviewToolArtifactParams { id: string }
/** Read a bounded document projection through the authenticated transport. */
export function previewToolArtifact(params: PreviewToolArtifactParams): Promise<ToolArtifactPreview> {
  if (!/^[0-9a-f]{32}$/.test(params.id)) return Promise.reject(new Error('生成文件标识无效'))
  return request(`/tool-artifacts/${params.id}/preview`)
}
