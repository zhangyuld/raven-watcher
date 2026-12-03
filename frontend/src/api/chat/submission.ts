import { request } from '@/http/request'
import type { CreateRunParams } from './index'
import type { CapabilityReference, SubmittedTurn } from '@/types/chat'
import type { ModelMode } from '@/types/settings'

/** First-turn defaults are applied only when no conversation exists yet. */
export interface SubmitTurnParams extends CreateRunParams { initial_persona_id: string; initial_connection_id: string; initial_model: string; initial_model_mode?: ModelMode; draft_base_revision: string; draft_references: CapabilityReference[]; initial_workspace?: string; initial_workspace_paused?: boolean }
/** Reserve the turn and return its initial messages in one authenticated request. */
export function submitTurn(params: SubmitTurnParams): Promise<SubmittedTurn> { return request('/chat/submit', { method: 'POST', body: params }) }
