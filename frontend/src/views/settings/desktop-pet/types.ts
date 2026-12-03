/** Desktop pet status returned without local paths or credentials. */
export interface DesktopPetStatus extends DesktopPetPreferences {
  version: string
  availableVersion: string
  updateChecked: boolean
  running: boolean
  busy: boolean
  activity: 'idle' | 'thinking' | 'working' | 'success' | 'error'
  error: string
  canManage: boolean
}

/** Preferences for the Windows desktop process. */
export interface DesktopPetPreferences { autoStart: boolean; sync: boolean }

/** Fixed actions supported by the desktop bridge. */
export type DesktopPetAction = 'install' | 'start' | 'stop' | 'check' | 'update' | 'configure'
