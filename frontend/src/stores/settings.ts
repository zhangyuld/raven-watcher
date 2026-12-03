import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { activateConnection, deleteConnection, getSettings, saveConnection, saveSettings, savePersonas, saveTheme } from '@/api/settings'
import type { ConnectionProfile, GlobalSettings, Settings, PersonaSettings, AppTheme } from '@/types/settings'

/** Share saved non-secret configuration between settings and conversation pages. */
export const useSettingsStore = defineStore('app-settings', () => {
  const settings = ref<Settings | null>(null)
  const activeConnection = computed(() => settings.value?.connections.find(profile => profile.id === settings.value?.active_connection_id) ?? null)
  /** Update the document-level palette so teleported popovers and graph canvases follow it. */
  function applyTheme(theme: AppTheme): void {
    document.documentElement.classList.toggle('dark', theme === 'dark')
    document.documentElement.style.colorScheme = theme
  }
  watch(() => settings.value?.theme, value => applyTheme(value ?? 'light'), { immediate: true })
  /** Preview immediately, persist independently, and roll back the palette on failure. */
  async function changeTheme(theme: AppTheme): Promise<void> {
    const previous = settings.value?.theme ?? 'light'
    applyTheme(theme)
    try { settings.value = await saveTheme({ theme }) } catch (error) { applyTheme(previous); throw error }
  }
  /** Reload persistent preferences from the application database. */
  async function load(): Promise<void> { settings.value = await getSettings() }
  /** Save preferences and publish the server-validated result. */
  async function save(value: GlobalSettings): Promise<void> { settings.value = await saveSettings({ settings: value }) }
  /** Save one profile and publish the validated list without changing activation. */
  async function saveProfile(connection: ConnectionProfile, apiKey?: string): Promise<void> { settings.value = await saveConnection({ connection, apiKey }) }
  /** Switch the saved profile used by new tasks. */
  async function activate(connectionId: string): Promise<void> { settings.value = await activateConnection({ connectionId }) }
  /** Remove an inactive saved connection and its credential. */
  async function remove(connectionId: string): Promise<void> { settings.value = await deleteConnection({ connectionId }) }
  /** Publish independently saved personality profiles across pages. */
  async function saveStyles(value: PersonaSettings): Promise<void> { settings.value = await savePersonas({ settings: value }) }
  return { changeTheme, saveStyles, settings, activeConnection, load, save, saveProfile, activate, remove }
})
