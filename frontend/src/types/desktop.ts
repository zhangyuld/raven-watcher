import type { ConnectionProfile, CredentialStatus, ModelGroup, Settings, WebSettingsInput } from '@/types/settings'
import type { ClipboardAttachment } from '@/types/chat'
import type { PreviewDocument } from '@/types/documentPreview'
import type { Account, AccountState, AccountLogin, AccountCreate, AccountUpdate, AccountLoginResult, AccountModerationInput } from './accounts'
import type { DesktopPetAction, DesktopPetPreferences, DesktopPetStatus } from '@/views/settings/desktop-pet/types'
import type { ClientDownloadsBridge } from '@/types/clientDownloads'
import type { SiteBackupPreview, SiteBackupSelection } from '@/api/desktop/siteBackupTypes'

/** Fixed desktop action supported by the native application shell. */
export type WindowAction = 'minimize' | 'maximize' | 'hide'
/** Native focus and maximized state used by layout and viewed-message acknowledgement. */
export interface WindowState { focused: boolean; maximized: boolean }
/** Process-local authenticated backend endpoint; never persisted in browser storage. */
export interface DesktopRuntime { baseUrl: string; token: string; version: string; web?: boolean; csrf?: string; account?: Account }
/** Desktop-only listener preferences; password hashes never leave the main process. */
export interface RemoteAccessStatus { enabled: boolean; port: number; running: boolean; has_password: boolean; error: string; url: string }
/** Optional password replacement, transmitted only through the trusted native bridge. */
export interface RemoteAccessInput { enabled: boolean; port: number; password?: string }
/** Narrow desktop bridge exposed by the sandboxed preload script. */
export interface DesktopBridge {
  accountState(): Promise<AccountState>
  accountLogin(value: AccountLogin): Promise<AccountLoginResult>
  accountLogout(): Promise<string>
  accountList(): Promise<Account[]>
  accountCreate(value: AccountCreate): Promise<Account>
  accountUpdate(value: AccountUpdate): Promise<Account>
  accountModeration(value: AccountModerationInput): Promise<Account>
  accountRename(value: { id: string; name: string }): Promise<Account>
  accountDelete(value: { id: string; eraseData: boolean }): Promise<{ dataRemoved: boolean; archive: string | null; cleanupFailed: boolean }>
  exportSiteBackup(): Promise<{ message: string } | null>
  previewSiteBackup(): Promise<SiteBackupPreview | null>
  importSiteBackup(selection: SiteBackupSelection): Promise<{ message: string } | null>
  cancelSiteBackup(token: string): Promise<void>
  openRollbackBackups(): Promise<void>
  cleanRollbackBackups(): Promise<{ deleted: number; failed: string[] }>
  remoteStatus(): Promise<RemoteAccessStatus>
  configureRemote(value: RemoteAccessInput): Promise<RemoteAccessStatus>
  petStatus(): Promise<DesktopPetStatus>
  petAct(action: DesktopPetAction, value?: DesktopPetPreferences): Promise<DesktopPetStatus>
  importClipboardFiles(limit: number): Promise<ClipboardAttachment[]>
  windowAction(action: WindowAction): Promise<void>
  getWindowState(): Promise<WindowState>
  onWindowState(callback: (state: WindowState) => void): () => void
  onTaskNoticeOpen?(callback: (conversationId: string) => void): () => void
  saveWebSettings(params: WebSettingsInput): Promise<Settings>
  testWebSettings(params: WebSettingsInput): Promise<{ message: string; retrieved_at: string }>
  openSource(url: string): Promise<void>
  copyText(text: string): Promise<void>
  getRuntime(): Promise<DesktopRuntime>
  openOriginalDocument?(selection: Pick<PreviewDocument, 'source' | 'id'>): Promise<void>
  saveConnection(params: { connection: ConnectionProfile; apiKey?: string }): Promise<Settings>
  testConnection(params: { connection: ConnectionProfile; apiKey?: string }): Promise<{ message: string }>
  listModels(params: { connection: ConnectionProfile; apiKey?: string }): Promise<ModelGroup[]>
  hasApiKey(connectionId: string): Promise<boolean>
  credentialStatus(connectionId: string): Promise<CredentialStatus>
  openDataFolder(): Promise<void>
  chooseWorkspace(): Promise<string>
  clientDownloads: ClientDownloadsBridge
  openKnowledgeFolder(identity: string): Promise<void>
}
declare global {
  interface Window {
    desktop: DesktopBridge
    ravenRemoteDesktop?: Pick<DesktopBridge, 'petStatus' | 'petAct' | 'windowAction' | 'getWindowState' | 'onWindowState' | 'onTaskNoticeOpen' | 'openOriginalDocument'> & {
      mode?: 'local' | 'web'
      serviceAction(action: 'address' | 'reconnect'): Promise<boolean | void>
    }
  }
}
