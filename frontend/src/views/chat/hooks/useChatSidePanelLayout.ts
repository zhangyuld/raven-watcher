import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import { canResizeDesktopWindow, getWindowState, observeWindowState, resizeDesktopWindowWidth, setDesktopMinimumWidth, type WindowWidthSnapshot } from '@/api/desktop/window'
import { workbenchSidebarCompactKey } from '@/layout/workbenchSidebarContext'

const minimumChatWidth = 900
const minimumPanelWidth = 300
const normalPanelDefault = 400
const minimumSplitWidth = minimumChatWidth + minimumPanelWidth

/** Desktop split bounds in CSS pixels, shared by the panel and its drag handle. */
export interface SidePanelSizing { width: number; minimum: number; maximum: number }

/** The chat page owns the split while its search or preview panel is visible. */
interface SidePanelLayoutInput {
  workspace: Ref<HTMLElement | null>
  active: Readonly<Ref<boolean>>
  open: Readonly<Ref<boolean>>
  mobile: Readonly<Ref<boolean>>
}

/** Match the split to the native window mode and restore any temporary expansion. */
export function useChatSidePanelLayout({ workspace, active, open, mobile }: SidePanelLayoutInput) {
  const native = canResizeDesktopWindow()
  const compactNavigation = inject(workbenchSidebarCompactKey, null)
  const available = ref(0)
  const maximized = ref(false)
  const preferredPanelWidth = ref<number | null>(null)
  const normalChatWidth = ref<number | null>(null)
  const nativeLayout = computed(() => native && open.value && !mobile.value)
  const overlay = computed(() => nativeLayout.value && available.value < minimumSplitWidth)
  const sizing = computed<SidePanelSizing | undefined>(() => {
    if (!nativeLayout.value || overlay.value) return
    const maximum = available.value - minimumChatWidth
    const requested = maximized.value
      ? preferredPanelWidth.value ?? available.value / 2
      : available.value - (normalChatWidth.value ?? available.value - normalPanelDefault)
    const width = Math.round(Math.min(maximum, Math.max(minimumPanelWidth, requested)))
    return { width, minimum: minimumPanelWidth, maximum }
  })
  let original: WindowWidthSnapshot | undefined
  let resizeObserver: ResizeObserver | undefined
  let stopWindowState: (() => void) | undefined
  let pending = Promise.resolve()
  let revision = 0
  let disposed = false
  let previousMinimum: number | undefined

  /** Use the actual workbench width, including changes to the left navigation. */
  function measure(): void {
    const width = workspace.value?.clientWidth ?? 0
    if (width !== available.value) {
      if (maximized.value) preferredPanelWidth.value = null
      else if (normalChatWidth.value !== null && width >= minimumSplitWidth) {
        normalChatWidth.value = Math.min(normalChatWidth.value, width - minimumPanelWidth)
      }
    }
    available.value = width
    const floor = native && active.value && !disposed && width > 0
      ? window.innerWidth - width + (nativeLayout.value && !overlay.value && !maximized.value ? minimumSplitWidth : minimumChatWidth)
      : undefined
    if (floor !== previousMinimum) {
      setDesktopMinimumWidth(floor)
      previousMinimum = floor
    }
  }

  /** Serialize window commands so a fast expand and collapse cannot leave the window widened. */
  function syncWindow(): void {
    if (!native) return
    const request = ++revision
    pending = pending.then(async () => {
      if (request !== revision) return
      const state = await getWindowState()
      if (request !== revision) return
      if (state.maximized !== maximized.value) preferredPanelWidth.value = null
      maximized.value = state.maximized
      if (disposed || !nativeLayout.value) {
        if (compactNavigation) compactNavigation.value = false
        if (original && !state.maximized && await resizeDesktopWindowWidth(original.width, original)) original = undefined
        return
      }
      if (state.maximized) {
        if (compactNavigation) compactNavigation.value = false
        measure()
        return
      }
      const previousChatWidth = normalChatWidth.value
      normalChatWidth.value = null
      measure()
      const viewportCapacity = window.screen.availWidth - Math.max(0, window.outerWidth - window.innerWidth)
      const capacity = viewportCapacity - (window.innerWidth - available.value)
      if (capacity < minimumSplitWidth && compactNavigation && !compactNavigation.value) {
        compactNavigation.value = true
        await nextTick()
        if (request !== revision) return
        measure()
      }
      const navigationWidth = window.innerWidth - available.value
      if (viewportCapacity - navigationWidth < minimumSplitWidth) return
      if (original && previousChatWidth !== null && !overlay.value) {
        normalChatWidth.value = previousChatWidth
        return
      }
      const target = Math.min(viewportCapacity, window.innerWidth + normalPanelDefault)
      normalChatWidth.value = Math.max(minimumChatWidth, target - navigationWidth - normalPanelDefault)
      if (target <= window.innerWidth) return
      const snapshot = await resizeDesktopWindowWidth(target)
      original ??= snapshot
    }).catch(() => { measure() })
  }

  /** Keep the current drag preference within the live split bounds. */
  function resizePanel(width: number): void {
    if (maximized.value) preferredPanelWidth.value = width
    else normalChatWidth.value = available.value - width
  }

  watch(active, measure, { flush: 'post' })
  watch([open, mobile], () => {
    preferredPanelWidth.value = null
    normalChatWidth.value = null
    measure()
    syncWindow()
  }, { flush: 'post' })
  onMounted(() => {
    if (!native || !workspace.value) return
    measure()
    resizeObserver = new ResizeObserver(measure)
    resizeObserver.observe(workspace.value)
    stopWindowState = observeWindowState(state => {
      if (state.maximized !== maximized.value || (original && !nativeLayout.value)) syncWindow()
    })
    syncWindow()
  })
  onBeforeUnmount(() => {
    disposed = true
    measure()
    resizeObserver?.disconnect()
    stopWindowState?.()
    if (compactNavigation) compactNavigation.value = false
    syncWindow()
  })
  return { overlay, sizing, resizePanel }
}
