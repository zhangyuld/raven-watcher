import { getTransport, responseError } from '@/http/request'
import { expireBrowserSession } from '@/api/desktop/browser'
import { streamTransportFailure } from '@/http/sse'
import type { RunEvent, RunPollPage } from '@/types/chat'

/** Current task, last acknowledged update and request cancellation owner. */
interface ReadRunPollParams { runId: string; after?: number; signal: AbortSignal }
/** Read existing output with a bounded long wait, without submitting another model request. */
export async function readRunPoll({ runId, after, signal }: ReadRunPollParams): Promise<RunPollPage> {
  const transport = await getTransport()
  const query = new URLSearchParams({ wait: '12' })
  if (after !== undefined) query.set('after', String(after))
  const response = await fetch(`${transport.baseUrl}/runs/${encodeURIComponent(runId)}/poll?${query}`, { headers: transport.headers, cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(25000)]) }).catch(error => streamTransportFailure(error, signal))
  if (!response.ok) { if (response.status === 401) expireBrowserSession(); throw await responseError(response) }
  return response.json() as Promise<RunPollPage>
}

/** Abortable active-task coalescing interval. */
interface PausePollParams { signal: AbortSignal; milliseconds: number }
/** Coalesce fast token updates while allowing stop or page recovery to interrupt immediately. */
async function pausePoll({ signal, milliseconds }: PausePollParams): Promise<void> {
  signal.throwIfAborted()
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve() }, milliseconds)
    /** Cancel the pending delay without leaving timer listeners behind. */
    function abort(): void { clearTimeout(timer); signal.removeEventListener('abort', abort); reject(signal.reason) }
    signal.addEventListener('abort', abort, { once: true })
  })
}

/** One active task's output consumer; each browser owns only its request signal. */
interface PollRunParams { runId: string; signal: AbortSignal; onEvent: (event: RunEvent) => void }
/** Adapt JSON snapshots to the existing message renderer and stop all requests at task completion. */
export async function pollRun({ runId, signal, onEvent }: PollRunParams): Promise<void> {
  let after: number | undefined
  while (!signal.aborted) {
    const page = await readRunPoll({ runId, after, signal })
    signal.throwIfAborted()
    if (page.changed) onEvent({ type: 'snapshot', messages: page.messages })
    after = page.cursor
    if (page.terminal) { onEvent({ type: 'done', discussion: page.run.discussion, status: page.run.status }); return }
    await pausePoll({ signal, milliseconds: page.changed ? 250 : 0 })
  }
  signal.throwIfAborted()
}
