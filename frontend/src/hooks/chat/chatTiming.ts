import { request } from '@/http/request'
import { chatIdentity } from '@/views/chat/utils/chatIdentity'
/** Observe only interaction phases, never input, reasoning, parameters or model output. */
export function createChatTiming(action: 'send' | 'retry' | 'edit') {
  const started = performance.now(), requestId = chatIdentity()
  let accepted: number | undefined, firstOutput: number | undefined, feedback: number | undefined
  requestAnimationFrame(() => { feedback = Math.round(performance.now() - started) })
  /** Record acceptance independently from first model activity and network-stream completion. */
  function accept(): void { accepted ??= Math.round(performance.now() - started) }
  /** Keep the earliest user-visible model or tool activity. */
  function output(): void { firstOutput ??= Math.round(performance.now() - started) }
  /** Persist in the background so diagnostics never block returning control to the user. */
  function finish(runId: string, outcome: 'completed' | 'failed' | 'cancelled' | 'interrupted'): void {
    void request('/chat/telemetry', { method: 'POST', body: { action, request_id: requestId, run_id: runId, outcome, feedback_ms: feedback, accepted_ms: accepted, first_output_ms: firstOutput, finished_ms: Math.round(performance.now() - started) } }).catch(() => {})
  }
  return { accept, output, finish }
}
