import type { Settings, WebSettingsInput } from '@/types/settings'

/** Keyless search engine preferences to persist. */
interface SaveWebSettingsParams extends WebSettingsInput {}
/** Save search preferences through the fixed desktop IPC. */
export function saveWebSettings(params: SaveWebSettingsParams): Promise<Settings> { return window.desktop.saveWebSettings(params) }

/** Unsaved search configuration for a connection test. */
interface TestWebSettingsParams extends WebSettingsInput {}
/** Use native engine-specific timeout handling without saving the draft. */
export function testWebSettings(params: TestWebSettingsParams): Promise<{ message: string; retrieved_at: string }> { return window.desktop.testWebSettings(params) }
