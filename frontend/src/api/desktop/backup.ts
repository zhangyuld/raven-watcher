import type { SiteBackupPreview, SiteBackupSelection } from './siteBackupTypes'

/** Open the native export workflow for the administrator. */
export function exportSiteBackup(): Promise<{ message: string } | null> {
  return window.desktop.exportSiteBackup()
}

/** Authenticate an archive and return its public preview. */
export function previewSiteBackup(): Promise<SiteBackupPreview | null> {
  return window.desktop.previewSiteBackup()
}

type ImportSiteBackupInput = SiteBackupSelection
/** Apply the confirmed recovery selection against its authenticated preview. */
export function importSiteBackup(selection: ImportSiteBackupInput): Promise<{ message: string } | null> {
  return window.desktop.importSiteBackup(selection)
}

/** Release an unused preview in the native host. */
export function cancelSiteBackup(token: SiteBackupPreview['token']): Promise<void> {
  return window.desktop.cancelSiteBackup(token)
}

/** Reveal the latest local rollback snapshot in the file manager. */
export function openRollbackBackups(): Promise<void> {
  return window.desktop.openRollbackBackups()
}

/** Clean expired local rollback snapshots and return per-directory failures. */
export function cleanRollbackBackups(): Promise<{ deleted: number; failed: string[] }> {
  return window.desktop.cleanRollbackBackups()
}
