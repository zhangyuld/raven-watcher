/** Business data groups supported by both desktop hosts. */
export type SiteBackupModule = 'settings' | 'chat' | 'knowledge' | 'memory' | 'tools' | 'workspaces'

/** Account metadata safe to show before restoring the archive. */
export interface SiteBackupAccount { id: string; username: string }

/** Authenticated backup metadata and initialized local targets. */
export interface SiteBackupPreview {
  token: string
  version: string
  createdAt: string
  accounts: (SiteBackupAccount & { ready: boolean })[]
  targets: SiteBackupAccount[]
}

/** One-time restore request using the preview created by the native host. */
export type SiteBackupSelection = { token: string; mode: 'whole' } | {
  token: string
  mode: 'modules'
  source: string
  target: string
  modules: SiteBackupModule[]
}
