import { testConnection } from '@/api/settings'
import type { ConnectionProfile, ModelVerification } from '@/types/settings'

const verified = new WeakMap<ConnectionProfile, Map<string, { until: number; result: Promise<ModelVerification> }>>()

/** Saved connection and model selected for this conversation. */
interface VerifyResponsesParams { connection: ConnectionProfile; model: string; refresh?: boolean }
/** Verify Responses on selection and reuse its recent result for the next turn. */
export function verifyResponses({ connection, model, refresh }: VerifyResponsesParams): Promise<ModelVerification> {
  const results = verified.get(connection) ?? new Map()
  verified.set(connection, results)
  const cached = results.get(model)
  if (cached && cached.until > Date.now() && !refresh) return cached.result
  const result = testConnection({ connection: { ...connection, model, model_mode: 'responses' } })
  results.set(model, { until: Date.now() + 10 * 60_000, result })
  void result.catch(() => { if (results.get(model)?.result === result) results.delete(model) })
  return result
}
