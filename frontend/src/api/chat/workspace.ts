import { request } from '@/http/request'
import type { Conversation, WorkspaceDecision, WorkspaceRule } from '@/types/chat'

/** Conversation and the selected directory, or empty to clear the boundary. */
interface SetWorkspaceParams { conversationId: string; path: string }
/** Save the directory for later turns. */
export function setConversationWorkspace({ conversationId, path }: SetWorkspaceParams): Promise<Conversation> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/workspace`, { method: 'PUT', body: { path } })
}

/** A saved conversation folder can be paused or reused without changing its path. */
interface SetWorkspaceActiveParams { conversationId: string; enabled: boolean }
/** Update the shared workspace status from the host or a connected client. */
export function updateWorkspaceActive({ conversationId, enabled }: SetWorkspaceActiveParams): Promise<Conversation> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/workspace-active`, { method: 'PUT', body: { enabled } })
}

/** Pending run, approval identity and exact selection. */
interface DecideWorkspaceParams { runId: string; identity: string; decision: WorkspaceDecision }
/** Resume a pending file batch with the user's permission decision. */
export function decideWorkspace({ runId, identity, decision }: DecideWorkspaceParams): Promise<{ saved: boolean }> {
  return request(`/runs/${encodeURIComponent(runId)}/workspace-approval/${encodeURIComponent(identity)}`, { method: 'POST', body: decision })
}

/** Fetch durable rules for the local administrator. */
export function listWorkspaceRules(): Promise<WorkspaceRule[]> { return request('/tools/workspace-approvals') }

/** Remove a rule before it can authorize another operation. */
export function revokeWorkspaceRule(id: string): Promise<{ saved: boolean }> {
  return request(`/tools/workspace-approvals/${encodeURIComponent(id)}`, { method: 'DELETE' })
}
