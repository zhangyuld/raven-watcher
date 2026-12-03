import { computed, onUnmounted, ref, watch } from 'vue'
import type { Message } from '@/types/chat'
import { formatDuration, formatMessageTime } from '@/views/chat/utils/messageTime'

/** Own only an active message's display timer; terminal elapsed time comes from persisted server data. */
export function useMessageTiming(message: () => Message) {
  const clock = ref(Date.now())
  let timer: ReturnType<typeof setInterval> | undefined
  /** Refresh on hover/focus as well, so midnight/year changes are reflected without idle per-message timers. */
  function refresh(): void { clock.value = Date.now() }
  watch(() => [message().id, message().status, message().started_at], () => {
    clearInterval(timer); timer = undefined; refresh()
    if (['pending', 'running'].includes(message().status) && message().started_at) timer = setInterval(refresh, 500)
  }, { immediate: true })
  onUnmounted(() => clearInterval(timer))
  const timestamp = computed(() => formatMessageTime(message().sent_at || message().created_at, new Date(clock.value)))
  const elapsed = computed(() => {
    const value = message()
    const start = Date.parse(value.started_at ?? '')
    if (['pending', 'running'].includes(value.status) && !Number.isNaN(start)) return formatDuration(Math.max(value.duration_ms ?? 0, clock.value - start))
    return value.duration_ms == null ? '' : formatDuration(value.duration_ms)
  })
  return { timestamp, elapsed, refresh }
}
