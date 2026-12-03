/** Locally registered Python tool and activation state. */
export interface Tool { name: string; display_name?: string; description: string; enabled: boolean; version: string; parameters: Record<string, unknown>; builtin: boolean; configurable?: boolean; access?: ToolAccess; access_editable?: boolean; shareable?: boolean; risk?: 'normal' | 'high'; kind?: 'workflow' | 'bundled'; validation?: { status: 'passed'; tested_at: string; steps: number } }
/** Immutable generated file registered by the backend, never an arbitrary local path. */
export interface ToolArtifact { id: string; name: string; size: number; preview: boolean; output_key?: string }
/** Bounded readonly projection of a generated document. */
export interface ToolArtifactPreview { kind: 'markdown' | 'text'; text: string; truncated: boolean }
/** Candidate source and JSON Schema submitted for validation. */
export interface ToolDraft { name: string; description: string; code: string; parameters: Record<string, unknown> }
/** Distribution scope stored in a development tool manifest. */
export type ToolAccess = 'admin' | 'all'
