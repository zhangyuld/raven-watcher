import type { RunEvent } from '@/types/chat'

/** Coalesce mobile token updates while preserving metadata, error and completion ordering. */
export function createRunEventBuffer(apply: (event: RunEvent) => void, mobile: () => boolean = () => window.matchMedia('(max-width: 767px)').matches) {
  let pending: RunEvent[] = []
  let timer: ReturnType<typeof setTimeout> | undefined
  /** Commit every received character before applying a terminal or structural event. */
  function flush(): void { clearTimeout(timer); timer = undefined; const events = pending; pending = []; for (const event of events) apply(event) }
  /** Discard only the old observer's pending display work after detachment or replacement. */
  function cancel(): void { clearTimeout(timer); timer = undefined; pending = [] }
  /** Batch text and reasoning for one short interval; control events remain immediate. */
  function receive(event: RunEvent): void {
    if (mobile() && (event.type === 'text' || event.type === 'reasoning')) {
      const last = pending.at(-1)
      if (last?.type === event.type && last.message_id === event.message_id) last.text = (last.text ?? '') + (event.text ?? '')
      else pending.push({ ...event })
      timer ??= setTimeout(flush, 50)
    } else { flush(); apply(event) }
  }
  return { receive, flush, cancel }
}
