import type { DesktopPetAction, DesktopPetPreferences, DesktopPetStatus } from '@/views/settings/desktop-pet/types'

/** Read the linked computer's desktop pet status. */
export function getDesktopPet(): Promise<DesktopPetStatus> {
  return window.desktop.petStatus()
}

/** Native desktop action and its optional preference changes. */
interface DesktopPetParams { action: DesktopPetAction; preferences?: DesktopPetPreferences }
/** Run a fixed pet operation through the desktop bridge. */
export function runDesktopPetAction({ action, preferences }: DesktopPetParams): Promise<DesktopPetStatus> {
  return window.desktop.petAct(action, preferences)
}
