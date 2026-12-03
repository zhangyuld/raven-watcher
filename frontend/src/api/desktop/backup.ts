import type { SiteBackupPreview, SiteBackupSelection } from './siteBackupTypes'

/** Open the native export workflow for the administrator. */
export function exportSiteBackup(password: string): Promise<{ message: string } | null> {
  return window.desktop.exportSiteBackup(password)
}

/** Authenticate an archive and return its public preview. */
export function previewSiteBackup(password: string): Promise<SiteBackupPreview | null> {
  return window.desktop.previewSiteBackup(password)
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
