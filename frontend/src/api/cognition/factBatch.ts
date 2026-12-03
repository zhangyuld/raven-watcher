import { request } from '@/http/request'
import type { FactBatchAction, FactBatchResult, FactKind } from '@/types/cognition'

/** Exactly the current page's selected records approved in the confirmation dialog. */
interface FactBatchInput { kind: FactKind; action: FactBatchAction; identities: string[] }
/** Apply a bounded operation and return individual success, skip and failure results. */
export function applyFactBatch(value: FactBatchInput): Promise<FactBatchResult> { return request('/cognition/facts/batch', { method: 'POST', body: value }) }
