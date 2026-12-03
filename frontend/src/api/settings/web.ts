import type { Settings, WebSettingsInput } from '@/types/settings'
import * as desktopWeb from '@/api/desktop/web'

/** Keyless search configuration to persist. */
interface SaveWebSettingsParams extends WebSettingsInput {}
/** Save engine preferences without modifying model credentials. */
export async function saveWebSettings(params: SaveWebSettingsParams): Promise<Settings> {
  return desktopWeb.saveWebSettings(params)
}

/** Unsaved search engine preferences for the connectivity probe. */
interface TestWebSettingsParams extends WebSettingsInput {}
/** Test the current draft without replacing the active search configuration. */
export async function testWebSettings(params: TestWebSettingsParams): Promise<{ message: string; retrieved_at: string }> {
  return desktopWeb.testWebSettings(params)
}

