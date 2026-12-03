import { request } from '@/http/request'

/** Account-level matching setting for each registered capability category. */
export type AutomaticCapability = 'skills' | 'tools'
interface AutomaticPreference { enabled: boolean }

/** Read the current account's saved preference. */
export function getAutomaticCapability(capability: AutomaticCapability): Promise<AutomaticPreference> {
  return request(`/settings/automatic/${capability}`)
}

/** The preference to update and its next value. */
interface SaveAutomaticCapabilityParams { capability: AutomaticCapability; enabled: boolean }
/** Save a matching preference for future turns. */
export function saveAutomaticCapability({ capability, enabled }: SaveAutomaticCapabilityParams): Promise<AutomaticPreference> {
  return request(`/settings/automatic/${capability}`, { method: 'PUT', body: { enabled } })
}
