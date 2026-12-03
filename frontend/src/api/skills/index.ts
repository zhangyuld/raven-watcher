import { request } from '@/http/request'
import type { Skill } from '@/types/skills'

/** Discover bundled and user-owned skills without loading their bodies into chat. */
export function listSkills(): Promise<Skill[]> { return request('/skills') }

/** Saved skill activation preference. */
interface SetSkillEnabledParams { id: string; enabled: boolean }
/** Enable or disable a skill for subsequent conversation turns. */
export function setSkillEnabled(params: SetSkillEnabledParams): Promise<{ saved: boolean }> { return request(`/skills/${encodeURIComponent(params.id)}/enabled`, { method: 'PUT', body: { enabled: params.enabled } }) }
