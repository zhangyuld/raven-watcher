import { getTransport, responseError } from '@/http/request'

/** Transport interruptions are distinct from HTTP, model and event-decoding failures. */
export class StreamTransportError extends Error {
  constructor(message: string) { super(message); this.name = 'StreamTransportError' }
}
/** Mark only failures from the network read itself; explicit cancellation stays unchanged. */
export function streamTransportFailure(error: unknown, signal: AbortSignal): never {
  if (signal.aborted) throw error
  throw new StreamTransportError(error instanceof Error ? error.message : '连接中断')
}
/** Local stream route, ownership and normalized event consumer. */
interface StreamEventsParams<T> { path: string; signal: AbortSignal; onEvent: (event: T) => void; isTerminal: (event: T) => boolean; unexpectedEndMessage: string; idleTimeoutMs?: number; onUnauthorized?: () => void }
/** Decode fragmented UTF-8 and SSE frames until the business-defined terminal event. */
export async function streamEvents<T>(params: StreamEventsParams<T>): Promise<void> {
  const transport = await getTransport()
  const idle = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined
  /** Count received bytes, including heartbeat comments, rather than waiting for model text. */
  function resetIdle(): void {
    clearTimeout(timer)
    if (params.idleTimeoutMs) timer = setTimeout(() => idle.abort(new Error(params.unexpectedEndMessage)), params.idleTimeoutMs)
  }
  resetIdle()
  try {
    const response = await fetch(transport.baseUrl + params.path, { headers: transport.headers, cache: 'no-store', signal: AbortSignal.any([params.signal, idle.signal]) }).catch(error => streamTransportFailure(error, params.signal))
    if (!response.ok) { if (response.status === 401) params.onUnauthorized?.(); throw await responseError(response) }
    if (!response.headers.get('content-type')?.toLowerCase().includes('text/event-stream')) { await response.body?.cancel(); throw new Error('当前连接未返回SSE流，请检查代理或切换到长轮询') }
    if (!response.body) throw new Error('当前环境未提供流式响应')
    reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let terminal = false
    while (true) {
      const { value, done } = await reader.read().catch(error => streamTransportFailure(error, params.signal))
      resetIdle()
      buffer += decoder.decode(value, { stream: !done })
      let boundary: number
      while ((boundary = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        const data = frame.split('\n').filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
        if (data) {
          const event = JSON.parse(data) as T
          params.onEvent(event)
          if (params.isTerminal(event)) terminal = true
        }
      }
      if (terminal) return
      if (done) break
    }
    throw new StreamTransportError(params.unexpectedEndMessage)
  } finally { clearTimeout(timer); if (reader) { await reader.cancel().catch(() => {}); reader.releaseLock() } }
}
