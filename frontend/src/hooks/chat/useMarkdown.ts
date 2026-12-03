import { onBeforeUnmount, ref, watch } from 'vue'
import type { RenderedMarkdown } from '@/types/chat'
import type { KnowledgeCitation } from '@/types/knowledge'
import { renderMarkdown } from '@/views/chat/utils/markdown'

/** Throttle mobile previews and coalesce desktop deltas per frame and flush completed output immediately. */
export function useMarkdown(text: () => string, streaming: () => boolean, citations: () => KnowledgeCitation[] = () => []) {
  const rendered = ref<RenderedMarkdown>({ html: '', codeBlocks: [] })
  let frame: number | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let cost = 0
  const mobile = window.matchMedia('(max-width: 767px)')
  /** Stop obsolete previews before rendering the final authoritative message. */
  function cancel(): void { if (frame !== undefined) cancelAnimationFrame(frame); clearTimeout(timer); frame = undefined; timer = undefined }
  /** Render the latest source; mobile code coloring waits until streaming has ended. */
  function update(): void {
    frame = undefined; timer = undefined
    const started = performance.now()
    rendered.value = renderMarkdown(text(), citations(), !(mobile.matches && streaming()))
    cost = performance.now() - started
  }
  watch([text, streaming, () => citations().map(item => `${item.id}:${item.label}`).join(',')], () => {
    if (!streaming()) { cancel(); update() }
    else if (frame === undefined && timer === undefined) {
      if (mobile.matches) timer = setTimeout(update, Math.max(100, Math.min(300, cost * 4)))
      else frame = requestAnimationFrame(update)
    }
  }, { immediate: true })
  onBeforeUnmount(cancel)
  return rendered
}
