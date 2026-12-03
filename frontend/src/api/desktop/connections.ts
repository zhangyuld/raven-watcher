import type { DesktopBridge } from '@/types/desktop'
import type { ConnectionProfile, CredentialStatus, ModelGroup, ModelVerification, Settings } from '@/types/settings'

/** Copy primitive profile fields into an IPC-safe object without forwarding Vue proxies or extra state. */
function connectionSnapshot(connection: ConnectionProfile): ConnectionProfile {
  return { id: connection.id, name: connection.name, base_url: connection.base_url, model: connection.model, timeout: connection.timeout,
    model_mode: connection.model_mode, model_configurations: Object.fromEntries(Object.entries(connection.model_configurations ?? {}).map(
      ([model, configuration]) => [model, { ...configuration, capabilities: [...configuration.capabilities] }])),
    image_only: connection.image_only }
}

/** Saved profile whose credential recovery status is needed. */
interface CredentialStatusParams { connectionId: string }
/** Inspect availability and a non-sensitive warning without returning the key. */
export function getCredentialStatus(params: CredentialStatusParams): Promise<CredentialStatus> { return window.desktop.credentialStatus(params.connectionId) }

/** Named model profile and optional transient replacement key. */
type SaveConnectionParams = Parameters<DesktopBridge['saveConnection']>[0]
/** Commit profile metadata and OS-encrypted credentials through the fixed IPC. */
export function saveConnection(params: SaveConnectionParams): Promise<Settings> { return window.desktop.saveConnection({ connection: connectionSnapshot(params.connection), apiKey: params.apiKey }) }

/** Draft profile and optional test-only key. */
type TestConnectionParams = Parameters<DesktopBridge['testConnection']>[0]
/** Probe a draft connection without replacing its saved credential. */
export function testConnection(params: TestConnectionParams): Promise<ModelVerification> { return window.desktop.testConnection({ connection: connectionSnapshot(params.connection), apiKey: params.apiKey }) }

/** Draft provider used for catalog discovery. */
type ListModelsParams = Parameters<DesktopBridge['listModels']>[0]
/** Fetch grouped models through the authenticated native bridge. */
export function listModels(params: ListModelsParams): Promise<ModelGroup[]> { return window.desktop.listModels({ connection: connectionSnapshot(params.connection), apiKey: params.apiKey }) }
