import { onMounted, onUnmounted, reactive } from 'vue'
import { getDesktopPet, runDesktopPetAction } from '@/api/settings/desktopPet'
import type { DesktopPetAction, DesktopPetPreferences, DesktopPetStatus } from './types'

/** State of the desktop pet settings panel. */
interface DesktopPetPanelState { status: DesktopPetStatus | null; action: DesktopPetAction | null; error: string }

/** Keep status current and prevent overlapping settings commands. */
export function useDesktopPet() {
  const state = reactive<DesktopPetPanelState>({ status: null, action: null, error: '' })
  let timer: ReturnType<typeof setInterval>
  let revision = 0
  let reading = false

  /** Refresh status without overwriting the result of a more recent action. */
  async function refresh(): Promise<void> {
    if (state.action || reading || document.hidden) return
    reading = true
    const current = revision
    try {
      const value = await getDesktopPet()
      if (current === revision) state.status = value
    } catch (error) {
      if (current === revision && !state.status) state.error = error instanceof Error ? error.message : '无法读取桌宠状态'
    } finally { reading = false }
  }

  /** Run a command and show its status when it settles. */
  async function execute(action: DesktopPetAction, preferences?: DesktopPetPreferences): Promise<void> {
    if (state.action) return
    revision++
    state.action = action
    state.error = ''
    try { state.status = await runDesktopPetAction({ action, preferences }) }
    catch (error) { state.error = error instanceof Error ? error.message : '桌宠操作失败' }
    finally { state.action = null }
  }

  /** Persist the changed switch together with the other saved preference. */
  function configure(key: keyof DesktopPetPreferences, value: boolean): void {
    const status = state.status
    if (status) void execute('configure', { autoStart: status.autoStart, sync: status.sync, [key]: value })
  }

  onMounted(() => { void refresh(); timer = setInterval(() => void refresh(), 2500) })
  onUnmounted(() => { clearInterval(timer); revision++ })
  return { state, execute, configure, refresh }
}
