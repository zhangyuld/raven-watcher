/** Protocol used to send a model request. */
export type ModelMode = 'responses' | 'chat_completions'
/** Capabilities checked independently of the basic Responses connection. */
export type NativeCapability = 'image_input' | 'image_generation' | 'web_search'
/** Saved mode and capabilities for a model on its connection. */
export interface ModelConfiguration { mode: ModelMode; capabilities: NativeCapability[]; image_verified?: boolean; context_window_tokens?: number | null }
/** Connection test result for the selected mode. */
export interface ModelVerification { message: string; capabilities: NativeCapability[]; image_verified?: boolean }
/** Model endpoint settings; the API key is stored by the desktop process. */
export interface Connection { base_url: string; model: string; timeout: number; model_mode?: ModelMode | null; model_configurations?: Record<string, ModelConfiguration> }
/** Saved connection identity and display name, independent of activation. */
export interface ConnectionProfile extends Connection { id: string; name: string; image_only?: boolean }
/** Saved ciphertext can exist even when the OS cannot currently decrypt it. */
export interface CredentialStatus { has_key: boolean; warning: string }
/** Models grouped by the first hyphen-separated part of their unqualified ID. */
export interface ModelGroup { label: string; models: { id: string }[] }
/** Global assistant identity and response preferences. */
export interface Persona { assistant_name: string; user_name: string; role: string; instructions: string }
/** Saved personality with an optional model override; credentials stay in connections. */
export interface PersonaProfile extends Persona { id: string; name: string; connection_id?: string; model?: string }
/** Hidden routing model and the number of persona utterances allowed per discussion. */
export interface DiscussionSettings { max_turns: number; connection_id: string; model: string }
/** Atomic persona settings payload. */
export interface PersonaSettings { personas: PersonaProfile[]; default_persona_id: string }
/** Persistent non-secret application preferences. */
export type AppTheme = 'light' | 'dark'
/** SQLite-persisted preferences, shared by chat and settings. */
export interface Settings { theme: AppTheme; discussion: DiscussionSettings; connections: ConnectionProfile[]; active_connection_id: string; persona: Persona; personas: PersonaProfile[]; default_persona_id: string; normalize_input: boolean; cross_session_memory_enabled?: boolean | null; auto_approve_safe_operations?: boolean; tools_enabled: boolean; web: WebSettings; welcome_message: string; general_prompt: string }
/** Keyless public search engines configured independently from the model endpoint. */
export interface WebSettings { enabled: boolean; engine: 'auto' | 'ddgs' | 'baidu' | 'bing'; fallback: boolean; ddgs_backend: 'auto' | 'bing' | 'duckduckgo' | 'brave'; region: string; timeout: number; max_results: number }
/** Independent engine preferences passed through the fixed desktop bridge. */
export interface WebSettingsInput { settings: WebSettings }
/** Local networking editor state. */
export interface WebEditorState { draft: WebSettings | null; loading: boolean; saving: boolean; testing: boolean; error: string; result: string }
/** Global preference payload that cannot overwrite connection profiles. */
export type GlobalSettings = Pick<Settings, 'normalize_input' | 'tools_enabled' | 'welcome_message' | 'general_prompt' | 'auto_approve_safe_operations'> & { cross_session_memory_enabled: boolean; discussion?: DiscussionSettings }
/** Settings form lifecycle and transient credentials. */
export interface SettingsPageState { loading: boolean; saving: boolean; error: string; result: string }
/** Stable settings tab keys used by the registry and legacy route redirects. */
export type SettingsTabId = 'general' | 'accounts' | 'personas' | 'models' | 'web' | 'release' | 'tools' | 'skills' | 'knowledge' | 'memory' | 'graph' | 'archives'
/** Local draft and operation flags reported by independent settings modules. */
export interface SettingsTabsState { dirty: Record<SettingsTabId, boolean>; busy: Record<SettingsTabId, boolean>; loading: boolean; error: string }
/** Transient connection editor state; credentials never enter the settings store. */
export interface ConnectionEditorState { selectedId: string; draft: ConnectionProfile | null; apiKey: string; hasKey: boolean; saving: boolean; testing: boolean; modelsLoading: boolean; error: string; result: string; verification: ModelVerification | null }
