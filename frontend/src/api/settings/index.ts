import { request } from '@/http/request'
import type { ConnectionProfile, GlobalSettings, ModelGroup, ModelVerification, Settings } from '@/types/settings'
import * as desktopConnections from '@/api/desktop/connections'
import { getApplicationVersion as getDesktopVersion } from '@/api/desktop/runtime'

/** Saved profile whose credential availability should be displayed. */
interface CredentialStatusParams { connectionId: string }
/** Get an actionable recovery warning without returning any key material. */
export function getCredentialStatus(params: CredentialStatusParams): Promise<import('@/types/settings').CredentialStatus> { return desktopConnections.getCredentialStatus(params) }

/** Optionally retain the editor baseline if its local draft changed during refresh. */
interface GetSettingsParams { acceptRevision?: () => boolean }
/** Load non-secret application settings. */
export function getSettings(params: GetSettingsParams = {}): Promise<Settings> { return request('/settings', params) }

/** Read the version of the actual desktop process rather than maintaining a separate UI constant. */
export function getApplicationVersion(): Promise<string> { return getDesktopVersion() }

/** Settings update payload kept adjacent to its API function. */
interface SaveSettingsParams { settings: GlobalSettings }
/** Save global preferences without overwriting any connection profile. */
export function saveSettings({ settings }: SaveSettingsParams): Promise<Settings> { return request('/settings', { method: 'PUT', body: settings }) }

/** Unsaved settings to use for a minimal provider test. */
interface TestConnectionParams { connection: ConnectionProfile; apiKey?: string }
/** Probe an unsaved connection and transient credential through the desktop bridge. */
export function testConnection(params: TestConnectionParams): Promise<ModelVerification> { return desktopConnections.testConnection(params) }

/** Recognize a definitive Responses protocol rejection from the backend. */
export function responsesUnsupported(error: unknown): boolean {
  return /Responses 不受支持（HTTP (404|405|501)）/.test(String(error))
}

/** Verify Responses first, falling back only if the provider rejects the protocol. */
export async function verifyPreferredConnection(params: TestConnectionParams): Promise<{ mode: import('@/types/settings').ModelMode; result: ModelVerification }> {
  try {
    return { mode: 'responses', result: await testConnection({ ...params, connection: { ...params.connection, model_mode: 'responses' } }) }
  } catch (error) {
    if (!responsesUnsupported(error)) throw error
    return { mode: 'chat_completions', result: await testConnection({ ...params, connection: { ...params.connection, model_mode: 'chat_completions' } }) }
  }
}

/** Endpoint draft and optional ephemeral key used only for catalog discovery. */
interface ListModelsParams { connection: ConnectionProfile; apiKey?: string }
/** Fetch grouped models from a provider without changing its saved profile. */
export function listModels(params: ListModelsParams): Promise<ModelGroup[]> { return desktopConnections.listModels(params) }

/** Profile metadata and optional replacement credential. */
interface SaveConnectionParams { connection: ConnectionProfile; apiKey?: string }
/** Commit a single profile with an OS-encrypted key without activating it. */
export function saveConnection(params: SaveConnectionParams): Promise<Settings> { return desktopConnections.saveConnection(params) }

/** Existing profile selected for subsequent tasks. */
interface ActivateConnectionParams { connectionId: string }
/** Activate only a saved connection. */
export function activateConnection(params: ActivateConnectionParams): Promise<Settings> { return request(`/connections/${encodeURIComponent(params.connectionId)}/activate`, { method: 'POST' }) }

/** Inactive profile to remove along with its credential. */
interface DeleteConnectionParams { connectionId: string }
/** Delete a saved inactive connection. */
export function deleteConnection(params: DeleteConnectionParams): Promise<Settings> { return request(`/connections/${encodeURIComponent(params.connectionId)}`, { method: 'DELETE' }) }

/** Named personalities and default used by new conversations. */
interface SavePersonasParams { settings: import('@/types/settings').PersonaSettings }
/** Save styles independently of global and connection settings. */
export function savePersonas(params: SavePersonasParams): Promise<Settings> { return request('/personas', { method: 'PUT', body: params.settings }) }


/** Display-only preference, independent of unsaved capability/persona drafts. */
interface ThemeParams { theme: import('@/types/settings').AppTheme }
/** Save the current display theme without replacing other preferences. */
export function saveTheme(value: ThemeParams): Promise<Settings> { return request('/settings/theme', { method: 'PUT', body: value }) }
