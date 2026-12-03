import { request } from '@/http/request'

/** One live command decision and its proposed execution identity. */
interface DecideCommandParams { runId: string; identity: string; allow: boolean; reuse: boolean }
/** Resume the waiting command and optionally allow its routine category for this run. */
export function decideCommand({ runId, identity, allow, reuse }: DecideCommandParams): Promise<{ saved: boolean }> {
  return request(`/runs/${encodeURIComponent(runId)}/command-approval/${encodeURIComponent(identity)}`, {
    method: 'POST', body: { allow, reuse },
  })
}
