import { defineAsyncComponent, h, type Component } from 'vue'
import { Box, Compass, Connection, Cpu, Notebook, Postcard, Reading, Setting, Upload, User } from '@element-plus/icons-vue'
import ToolWrenchIcon from '@/components/icons/ToolWrenchIcon.vue'
import SkillBookIcon from '@/components/icons/SkillBookIcon.vue'
import type { SettingsTabId } from '@/types/settings'
import PersonasWorkspace from './components/personas/PersonasWorkspace.vue'
import GeneralSettings from '@/views/settings/components/GeneralSettings.vue'
import WebSettingsForm from '@/views/settings/components/WebSettingsForm.vue'
import ConnectionsWorkspace from '@/views/settings/components/ConnectionsWorkspace.vue'
import ToolsWorkspace from '@/views/tools/components/ToolsWorkspace.vue'
import SkillsWorkspace from '@/views/skills/components/SkillsWorkspace.vue'
import AccountSettings from './components/AccountSettings.vue'
import ArchivedChats from './components/ArchivedChats.vue'
import ClientDownloadSettings from './components/ClientDownloadSettings.vue'

/** Defer knowledge editors and graph rendering libraries until their tab is opened. */
const moduleLoading = { render: () => h('p', { class: 'muted', role: 'status' }, '正在打开模块…') }
const KnowledgeWorkspace = defineAsyncComponent({ loader: () => import('@/views/knowledge/components/KnowledgeWorkspace.vue'), loadingComponent: moduleLoading })
const MemoryWorkspace = defineAsyncComponent({ loader: () => import('@/views/cognition/components/MemoryWorkspace.vue'), loadingComponent: moduleLoading })
const GraphWorkspace = defineAsyncComponent({ loader: () => import('@/views/cognition/components/GraphWorkspace.vue'), loadingComponent: moduleLoading })

/** A settings module reports optional dirty/busy events and retains its own draft. */
interface SettingsTab { id: SettingsTabId; label: string; icon: Component; component: Component }
/** Ordered extension point for future settings modules. */
export const settingsTabs: readonly SettingsTab[] = [
  { id: 'general', label: '通用', icon: Setting, component: GeneralSettings },
  { id: 'accounts', label: '账号', icon: User, component: AccountSettings },
  { id: 'personas', label: '人格', icon: Postcard, component: PersonasWorkspace },
  { id: 'models', label: '模型', icon: Cpu, component: ConnectionsWorkspace },
  { id: 'web', label: '联网', icon: Compass, component: WebSettingsForm },
  { id: 'release', label: '发布', icon: Upload, component: ClientDownloadSettings },
  { id: 'tools', label: '工具', icon: ToolWrenchIcon, component: ToolsWorkspace },
  { id: 'skills', label: '技能', icon: SkillBookIcon, component: SkillsWorkspace },
  { id: 'knowledge', label: '知识库', icon: Reading, component: KnowledgeWorkspace },
  { id: 'memory', label: '长期记忆', icon: Notebook, component: MemoryWorkspace },
  { id: 'graph', label: '知识图谱', icon: Connection, component: GraphWorkspace },
  { id: 'archives', label: '归档聊天', icon: Box, component: ArchivedChats },
]

/** Resolve direct links and fall back to the first settings tab. */
export function settingsTab(value: unknown): SettingsTabId { return settingsTabs.find(tab => tab.id === value)?.id ?? 'general' }
