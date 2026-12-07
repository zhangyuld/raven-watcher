<script setup lang="ts">
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import { chooseWorkspace } from '@/api/desktop/shell'
import { useAccountStore } from '@/stores/account'
import { Close, FolderOpened, RefreshLeft } from '@element-plus/icons-vue'
import { MULTI_PERSONA_DISCUSSION_ENABLED } from '@/config/features'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { onBeforeUnmount } from 'vue'
import { computed, nextTick, onActivated, onDeactivated, onMounted, provide, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { useChatDraftsStore } from '@/stores/chatDrafts'
import { storeToRefs } from 'pinia'
import { useChatStore } from '@/stores/chat'
import { useSettingsStore } from '@/stores/settings'
import { listSkills } from '@/api/skills'
import type { Skill } from '@/types/skills'
import type { Tool } from '@/types/tools'
import { ElMessageBox } from 'element-plus'
import MessageEditor from './MessageEditor.vue'
import type { ChatSearchHit, Message, ModelSelection } from '@/types/chat'
import type { PreviewDocument } from '@/types/documentPreview'
import type { CapabilityReference, MessageCapability } from '@/types/chat'
import { isInlineCapability } from '../utils/inlineEditorDom'
import { listTools } from '@/api/tools'
import { listLibraries } from '@/api/knowledge'
import type { KnowledgeLibrary } from '@/types/knowledge'
import MessageList from '@/views/chat/components/MessageList.vue'
import ChatComposer from '@/views/chat/components/ChatComposer.vue'
import ChatPersonaSelector from './ChatPersonaSelector.vue'
import ChatModelSelector from '@/views/chat/components/ChatModelSelector.vue'
import { Expand, Fold, Refresh, Search } from '@element-plus/icons-vue'
import { getCognitionSettings } from '@/api/cognition'
import type { CognitionSettings } from '@/types/cognition'
import { useNotificationsStore } from '@/stores/notifications'
import { useMobileBackLayer } from '@/layout/useMobileBack'
import { attachmentPreviewKey } from './attachmentPreviewContext'
import AttachmentPreviewPane from './AttachmentPreviewPane.vue'
import ChatSearchPane from './ChatSearchPane.vue'
import ChatSidePanel from './ChatSidePanel.vue'
import { useChatSidePanelLayout } from '../hooks/useChatSidePanelLayout'

/** Each open file keeps its own loaded preview and reading position. */
type SideTab = { id: string; label: string; kind: 'search' } |
	{ id: string; label: string; kind: 'file'; item: PreviewDocument }
const sideTabs = ref<SideTab[]>([])
const activeSideTab = ref('')
const sidePanelOpen = ref(false)
const searchJumping = ref(false)
const searchJumpError = ref('')
const modeFeedback = ref('')
let modeFeedbackTimer: ReturnType<typeof setTimeout> | undefined
/** Show the applied model's capabilities above the composer for two seconds. */
function showModeFeedback(text: string): void {
	clearTimeout(modeFeedbackTimer)
	modeFeedback.value = text
	modeFeedbackTimer = setTimeout(() => { modeFeedback.value = '' }, 2000)
}
onBeforeUnmount(() => clearTimeout(modeFeedbackTimer))
/** Show capability feedback only once the selected model has been applied. */
async function applyModel(selection: ModelSelection, feedback: string): Promise<void> {
	if (await chat.setModel(selection)) showModeFeedback(feedback)
}
const messageList = ref<InstanceType<typeof MessageList> | null>(null)
/** Select the file without remounting the pane when reopening the same document. */
function openAttachment(item: PreviewDocument): void {
	const id = `${item.source}:${item.id}`
	if (!sideTabs.value.some(tab => tab.id === id)) sideTabs.value.push({ id, label: item.name, kind: 'file', item })
	activeSideTab.value = id
	sidePanelOpen.value = true
}
/** Show or select the current conversation's search tab. */
function openSearch(): void {
	if (!sideTabs.value.some(tab => tab.kind === 'search')) sideTabs.value.push({ id: 'search', label: '搜索', kind: 'search' })
	activeSideTab.value = 'search'
	sidePanelOpen.value = true
}
/** Close one tab and switch to its nearest remaining neighbor. */
function closeSideTab(id: string): void {
	const index = sideTabs.value.findIndex(tab => tab.id === id)
	if (index < 0) return
	if (id === 'search') searchJumpError.value = ''
	sideTabs.value.splice(index, 1)
	if (activeSideTab.value === id) activeSideTab.value = (sideTabs.value[index] ?? sideTabs.value[index - 1])?.id ?? ''
	if (!sideTabs.value.length) sidePanelOpen.value = false
}
provide(attachmentPreviewKey, openAttachment)
/** Local message edit lifecycle; the chat store continues to own the actual stream. */
interface MessageEditorState {
	target: Message | null
	text: string
	capabilities: MessageCapability[]
	error: string
}
const messageEditor = ref<MessageEditorState>({ target: null, text: '', capabilities: [], error: '' })
const actionPending = ref(false)
const refreshing = ref<boolean>(false)
/** Refresh the current conversation without cancelling its background generation. */
async function refreshChat(): Promise<void> {
	if (refreshing.value || actionPending.value) return
	refreshing.value = true
	try {
		if (webClient) await preferences.load().catch(() => {})
		await chat.refreshCurrent()
	} finally {
		refreshing.value = false
	}
}
/** Confirm source-aware group deletion; a cancelled confirmation never stops generation. */
async function removeMessages(turnIds: string[]): Promise<void> {
	if (actionPending.value) return
	const conversationId = state.value.activeId
	actionPending.value = true
	try {
		await ElMessageBox.confirm(`删除选中的 ${turnIds.length} 组输入和全部回复？仅由这些消息支持的记忆和图谱会一起清理，有其他独立来源的记录保留。正在生成的所选轮次将停止。`, '删除消息', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', customClass: 'chat-delete-confirm' })
		if (state.value.activeId === conversationId) await chat.removeTurns(turnIds)
	} catch (error) {
		if (error !== 'cancel' && error !== 'close') state.value.error = String(error)
	} finally {
		actionPending.value = false
	}
}
/** Stop and settle the prior output before exposing the original text for editing. */
async function editMessage(message: Message): Promise<void> {
	if (remoteDesktop) void loadCapabilities()
	if (actionPending.value) return
	actionPending.value = true
	try {
		if (await chat.pauseForEdit()) {
			const target = state.value.messages.find(item => item.id === message.id) ?? message
			messageEditor.value = { target, text: target.content, capabilities: [...(target.capability_references ?? [])], error: '' }
		}
		else message.action_error = '当前请求尚未停止，请稍后再试'
	} finally {
		actionPending.value = false
	}
}
/** Keep the editor's plain text and positioned references in one replacement draft. */
function updateEditDraft(text: string, capabilities: MessageCapability[]): void {
	const draft = messageEditor.value
	draft.text = text
	draft.capabilities = capabilities
}
/** Close only after the server has accepted the replacement; otherwise retain the entire draft. */
async function resubmit(): Promise<void> {
	const target = messageEditor.value.target
	if (!target || actionPending.value) return
	actionPending.value = true
	try {
		const accepted = await chat.regenerate({ conversationId: state.value.activeId, messageId: target.id, mode: 'edit', text: messageEditor.value.text, capabilityReferences: messageEditor.value.capabilities }, () => {
			messageEditor.value.target = null
			actionPending.value = false
		})
		if (!accepted) messageEditor.value.error = target.action_error || '消息未能重新发送，请检查配置后重试'
	} finally {
		actionPending.value = false
	}
}
/** Confirm destructive history replacement before retrying the original user turn. */
async function retryMessage(message: Message): Promise<void> {
	if (actionPending.value) return
	actionPending.value = true
	message.action_pending = true
	try {
		if ((!MULTI_PERSONA_DISCUSSION_ENABLED || !message.discussion_id) && state.value.messages.findIndex((item) => item.id === message.id) < state.value.messages.length - 1) await ElMessageBox.confirm('重试会替换该轮回复及之后的对话，清理相关引用、提醒和失去依据的事实。是否继续？', '重试回复', { confirmButtonText: '重试', cancelButtonText: '取消' })
		if (!(await chat.pauseForEdit())) {
			message.action_error = '当前请求尚未停止，请稍后再试'
			return
		}
		await chat.regenerate({ conversationId: state.value.activeId, messageId: message.id, mode: 'retry' }, () => {
			actionPending.value = false
		})
	} catch (error) {
		if (error !== 'cancel' && error !== 'close') message.action_error = String(error)
	} finally {
		message.action_pending = false
		actionPending.value = false
	}
}
const inbox = useNotificationsStore()
const chat = useChatStore()
const account = useAccountStore()
const workspaceMenu = ref(false)
const mobileConfigOpen = ref(false)
const wailsHost = window.desktop.wailsHost === true
const workspaceName = computed(() => chat.workspacePath.split(/[\\/]+/).filter(Boolean).at(-1) || chat.workspacePath)
/** Pick a host directory without transferring it to a remote client. */
async function pickWorkspace(): Promise<void> {
	const before = chat.state.activeId
	try {
		const path = await chooseWorkspace()
		if (path && before === chat.state.activeId) await chat.setWorkspace(path)
	} catch (error) { chat.state.error = String(error) }
	finally { workspaceMenu.value = false }
}
/** Pause or reuse the saved working folder for subsequent turns. */
async function toggleWorkspace(enabled: boolean): Promise<void> {
	workspaceMenu.value = false
	await chat.setWorkspaceActive(enabled)
}
const drafts = useChatDraftsStore()
const { state } = storeToRefs(chat)
watch(() => state.value.activeId, () => {
	clearTimeout(modeFeedbackTimer)
	modeFeedback.value = ''
})
watch(
	() => state.value.activeId,
	() => {
		messageEditor.value.target = null
		workspaceMenu.value = false
		sideTabs.value = []
		activeSideTab.value = ''
		sidePanelOpen.value = false
		searchJumpError.value = ''
	}
)
const preferences = useSettingsStore()
const mobile = useMobileLayout()
useMobileBackLayer(() => {
	if (!mobile.value || !sidePanelOpen.value) return false
	sidePanelOpen.value = false
	return true
})
const { settings, activeConnection } = storeToRefs(preferences)
const mobileConfigurationSummary = computed(() => {
	const available = settings.value
	const ids = state.value.personaIds.length ? state.value.personaIds : [state.value.personaId || available?.default_persona_id]
	const personas = ids.flatMap(id => available?.personas.find(item => item.id === id) ?? [])
	const configured = available?.connections.find(item => item.id === state.value.selection.connection_id) ?? activeConnection.value
	const persona = personas[0]
	const model = persona?.connection_id ? persona.model || available?.connections.find(item => item.id === persona.connection_id)?.model
		: state.value.selection.model || configured?.model
	return [personas.map(item => item.name).join('、') || available?.persona.assistant_name,
		!wailsHost && !remoteDesktop && chat.workspaceActive && '工作区', model?.split('/').filter(Boolean).at(-1)].filter(Boolean).join(' · ') || '会话配置'
})
watch(() => state.value.activeId, () => { mobileConfigOpen.value = false })
const nextConnection = computed(() => (state.value.selection.connection_id ? settings.value?.connections.find((item) => item.id === state.value.selection.connection_id) : activeConnection.value))
const modelsReady = computed(() => {
	if (!settings.value) return false
	const conversationReady = !!nextConnection.value && !!(state.value.selection.model || nextConnection.value.model)
	const ids = state.value.personaIds.length ? state.value.personaIds : [state.value.personaId || settings.value.default_persona_id]
	const valid = ids.map((id) => settings.value!.personas.find((profile) => profile.id === id)).filter(Boolean)
	const profiles = MULTI_PERSONA_DISCUSSION_ENABLED ? valid : valid.slice(0, 1)
	return profiles.length > 0 && profiles.every((profile) => (profile!.connection_id ? !!profile!.model : conversationReady)) && (!MULTI_PERSONA_DISCUSSION_ENABLED || profiles.length < 2 || (settings.value.discussion.connection_id ? !!settings.value.discussion.model : conversationReady))
})
const modelLabel = computed(() => (state.value.run && !state.value.switching ? `${state.value.run.connection_name} · ${state.value.run.model}` : nextConnection.value ? `${nextConnection.value.name} · ${state.value.selection.model || nextConnection.value.model || '尚未设置模型'}` : '请先选择可用模型连接'))
const skills = ref<Skill[]>([])
const tools = ref<Tool[]>([])
const libraries = ref<KnowledgeLibrary[]>([])
/** Offer per-message recall controls only while the account permits cross-session memory. */
const cognition = ref<CognitionSettings>({ memory_enabled: true, graph_enabled: true, automatic_memory: true, automatic_graph: true, auto_save_memory: true, auto_save_graph: true })
const cognitionChoices = computed<CapabilityReference[]>(() => settings.value?.cross_session_memory_enabled === false ? [] : [
	...(cognition.value.memory_enabled
		? [
				{ kind: 'cognition' as const, id: 'memory', name: '检索长期记忆', description: '自动按需检索已确认记忆，无需向量模型' },
				{ kind: 'cognition' as const, id: 'no-memory', name: '本轮不使用长期记忆', description: '仅影响当前消息' },
			]
		: []),
	...(cognition.value.graph_enabled
		? [
				{ kind: 'cognition' as const, id: 'graph', name: '查询知识图谱', description: '自动按需检索实体关系和路径' },
				{ kind: 'cognition' as const, id: 'no-graph', name: '本轮不使用知识图谱', description: '仅影响当前消息' },
			]
		: []),
])
const candidates = computed<CapabilityReference[]>(() => [...(settings.value?.tools_enabled ? tools.value.filter((item) => item.enabled).map((item) => ({ kind: 'tool' as const, id: item.name, name: item.name, description: item.description })) : []), ...skills.value.filter((item) => item.enabled).map((item) => ({ kind: 'skill' as const, id: item.id, name: item.name, description: item.description })), ...libraries.value.map((item) => ({ kind: 'knowledge' as const, id: item.id, name: item.name, description: `${item.document_count} 份资料${item.is_default ? ' · 默认范围' : ''}` })), ...(libraries.value.length ? [{ kind: 'knowledge' as const, id: '__none__', name: '本轮不使用知识库', description: '忽略默认范围，仅对当前消息生效' }] : [])])
const editChoices = computed(() => candidates.value.filter(isInlineCapability))
let capabilityLoad: Promise<void> | undefined
/** Fetch picker data on demand, retaining each last successful result independently. */
function loadCapabilities(): Promise<void> {
	return capabilityLoad ??= Promise.allSettled([
		listSkills().then(value => { skills.value = value }),
		listTools().then(value => { tools.value = value }),
		listLibraries().then(value => { libraries.value = value }),
		getCognitionSettings().then(value => { cognition.value = value }),
	]).then(() => {}).finally(() => { capabilityLoad = undefined })
}
/** Keep drafts unavailable until configuration and history restoration have settled. */
const initializing = ref(true)
const workspaceActionLabel = computed(() => {
	if (!wailsHost || !account.state.account?.admin || initializing.value || state.value.loading || state.value.switching ||
		state.value.selectionSaving || state.value.submitting || actionPending.value || messageEditor.value.target) return undefined
	return chat.workspacePath ? '更换工作区' : '选择工作区'
})
const taskNoticeRoute = useRoute()
const taskNoticeRouter = useRouter()
/** Handle a native notification after the chat workspace has finished restoring. */
watch([() => taskNoticeRoute.query.taskConversation, initializing, () => state.value.loading], ([id, restoring, loading]) => {
	if (typeof id !== 'string' || restoring || loading || taskNoticeRoute.name !== 'chat') return
	void taskNoticeRouter.replace({ name: 'chat' }).then(async (failure) => {
		if (!failure) await chat.select(id)
	}).catch((error: unknown) => { state.value.error = String(error) })
}, { immediate: true })
/** Initialize saved configuration, skill choices and conversation history. */
async function initialize(): Promise<void> {
	if (initializing.value === false && state.value.busy) return
	initializing.value = true
	try {
		if (remoteDesktop) {
			const initialHistory = chat.initialize()
			await Promise.allSettled([settings.value ? Promise.resolve() : preferences.load(), drafts.load(), initialHistory])
			return
		}
		await Promise.all([preferences.load(), drafts.load()])
		const history = webClient && mobile.value ? chat.initialize() : undefined
		;[skills.value, tools.value, libraries.value, cognition.value] = await Promise.all([listSkills(), listTools(), listLibraries(), getCognitionSettings()])
		await (history ?? chat.initialize())
	} catch (error) {
		state.value.error = String(error)
	} finally {
		initializing.value = false
	}
}
/** Mark reminders only after MessageList reports an actually viewed completed reply. */
async function viewed(messageId: string): Promise<void> {
	if (state.value.activeId) await inbox.readViewed(state.value.activeId, messageId)
}
/** Locate a referenced utterance, requesting its neighborhood only when needed. */
async function locateMessage(id: string): Promise<void> {
	try {
		if (!await messageList.value?.scrollToMessage(id)) {
			await chat.jumpTo(state.value.activeId, id)
			await messageList.value?.scrollToMessage(id)
		}
	} catch (error) { state.value.error = String(error) }
}
/** Open the selected result and reveal it without losing the current search. */
async function jumpToSearchHit(hit: ChatSearchHit): Promise<void> {
	if (searchJumping.value) return
	searchJumping.value = true; searchJumpError.value = ''
	try {
		if (hit.conversation_id !== state.value.activeId) return
		await chat.jumpTo(hit.conversation_id, hit.message_id)
		if (mobile.value) sidePanelOpen.value = false
		await messageList.value?.scrollToMessage(hit.message_id)
	} catch (error) { searchJumpError.value = String(error) }
	finally { searchJumping.value = false }
}
/** Return to the latest persisted page and follow live output. */
async function returnToLatest(): Promise<void> {
	if (!await chat.returnLatest()) return
	await nextTick()
	messageList.value?.returnToBottom()
}
/** Sending consumes the exact stored snapshot after backend acceptance, even if this page unmounts. */
async function send(text: string, references: CapabilityReference[]): Promise<void> {
	if (chat.newer.cursor && !await chat.returnLatest()) return
	await chat.send(text, references)
}
/** Keep drafts in memory on local failures, and flush normal navigation before unmounting. */
onBeforeRouteLeave(async () => {
	if (remoteDesktop) { void drafts.flush().catch(() => {}); return }
	try {
		await drafts.flush()
	} catch {
		/* The shared draft store retains pending changes for retry. */
	}
})
/** Retry initial restore or unsaved local writes without replacing the current input. */
async function retryDraft(): Promise<void> {
	try {
		if (!drafts.state.ready) {
			await initialize()
			return
		}
		await drafts.flush()
	} catch {
		/* Store feedback stays visible beside the input. */
	}
}
const chatActive = ref(true)
const workspaceElement = ref<HTMLElement | null>(null)
const { overlay: sidePanelOverlay, sizing: sidePanelSizing, resizePanel } = useChatSidePanelLayout({
	workspace: workspaceElement,
	active: chatActive,
	open: computed(() => chatActive.value && sidePanelOpen.value),
	mobile,
})
/** Reconcile when entering the cached chat page or returning to the foreground. */
function foreground(): void {
	if (!webClient || !chatActive.value || document.visibilityState !== 'visible' || messageEditor.value.target || chat.newer.cursor) return
	if (remoteDesktop) { if (!initializing.value) void chat.syncHistory() }
	else if (mobile.value) void chat.resumeForeground()
	else void chat.reconnectBrowser().then(initialize)
}
onActivated(() => {
	chatActive.value = true
	if (mobile.value || remoteDesktop) foreground()
})
onDeactivated(() => {
	chatActive.value = false
})
onMounted(() => {
	void initialize()
	document.addEventListener('visibilitychange', foreground)
	window.addEventListener('online', foreground)
})
onBeforeUnmount(() => {
	document.removeEventListener('visibilitychange', foreground)
	window.removeEventListener('online', foreground)
})
</script>

<template>
	<div class="chat-workspace">
		<div ref="workspaceElement" class="workspace">
			<section class="chat" :inert="(mobile || sidePanelOverlay) && sidePanelOpen">
				<header v-if="!mobile" class="chat-header">
					<strong>{{ chat.viewedConversation?.title ?? '新对话' }}</strong>
					<div class="chat-actions">
						<el-button text circle :icon="Search" :disabled="!state.activeId" aria-label="搜索聊天" title="搜索聊天" @click="openSearch" />
						<el-button v-if="sideTabs.length" text circle :icon="sidePanelOpen ? Fold : Expand" :aria-expanded="sidePanelOpen"
							:aria-label="sidePanelOpen ? '收起侧栏' : '展开侧栏'" :title="sidePanelOpen ? '收起侧栏' : '展开侧栏'" @click="sidePanelOpen = !sidePanelOpen" />
						<el-button text circle :icon="Refresh" :loading="refreshing" :disabled="state.loading || state.selectionSaving || actionPending" aria-label="刷新当前对话" title="刷新聊天记录" @click="refreshChat" />
					</div>
				</header>
				<MessageList ref="messageList" @remove="removeMessages" :active-run="state.busy && !state.switching" :member-count="state.personaIds.length || 1" @continue="chat.continueDiscussion" @locate="locateMessage" :action-disabled="chat.viewingArchive || !!chat.newer.cursor || actionPending || initializing || state.loading || state.switching || state.selectionSaving" @edit="editMessage" @retry="retryMessage" :history-key="`${state.activeId}:${state.historyRevision}`" :reading-key="remoteDesktop ? state.activeId : undefined" :notice="state.error" :recovery-notice="state.recoveryNotice" @refresh="refreshChat" :welcome="settings?.welcome_message ?? ''" :loading="remoteDesktop ? state.loading : !(webClient && mobile) && (state.loading || initializing)" :has-more="state.hasMore" :older-loading="state.olderLoading" :older-error="state.olderError" @older="chat.loadOlder" :has-newer="!!chat.newer.cursor" :newer-loading="chat.newer.loading" :newer-error="chat.newer.error" @newer="chat.loadNewer" @latest="returnToLatest" @viewed="viewed" :messages="state.messages" :assistant-name="settings?.persona.assistant_name ?? '渡鸦'" :user-name="settings?.persona.user_name ?? '你'" />
				<p v-if="drafts.state.error" class="draft-notice error" role="alert">
					{{ drafts.state.error }}
					<el-button text @click="retryDraft">重试草稿保存</el-button>
				</p>
				<p v-if="chat.viewingArchive" class="draft-notice muted">已归档对话</p>
				<ChatComposer v-else :mode-feedback="modeFeedback" :conversation-id="state.activeId" :discussion="!!state.run?.discussion" :busy="state.busy && !state.switching" :submitting="state.submitting" :can-stop="chat.canStopCurrentRun" :disabled="!drafts.state.ready || actionPending || !!messageEditor.target || initializing || state.loading || state.switching || state.selectionSaving || !modelsReady" :candidates="[...candidates, ...cognitionChoices]"
					:workspace-action-label="workspaceActionLabel" @choose-workspace="pickWorkspace" @request-capabilities="remoteDesktop && loadCapabilities()" @send="send" @stop="chat.stop">
					<template #model>
						<div class="persona-controls">
							<el-popover v-if="account.state.account?.admin && chat.workspacePath && (!mobile || wailsHost || remoteDesktop)"
								v-model:visible="workspaceMenu" trigger="click" placement="top-start" :width="280">
								<template #reference>
									<el-button class="workspace-project" text size="small" :icon="FolderOpened"
										:disabled="initializing || state.loading || state.switching || state.selectionSaving || state.submitting"
										:title="webClient ? workspaceName : chat.workspacePath">
										<span class="workspace-project-name">{{ workspaceName }}</span>
										<span v-if="!chat.workspaceActive" class="workspace-project-status">已暂停</span>
									</el-button>
								</template>
								<div class="workspace-menu-heading">
									<strong><el-icon aria-hidden="true"><FolderOpened /></el-icon>{{ workspaceName }}</strong>
									<p v-if="!webClient" class="workspace-menu-path">{{ chat.workspacePath }}</p>
								</div>
								<div class="workspace-menu-actions">
									<el-button v-if="chat.workspaceActive" size="small" text :icon="Close" @click="toggleWorkspace(false)">不在工作区中进行</el-button>
									<el-button v-else size="small" text :icon="RefreshLeft" @click="toggleWorkspace(true)">再次使用工作区</el-button>
								</div>
							</el-popover>
							<ChatPersonaSelector v-if="settings" :profiles="settings.personas" :default-id="settings.default_persona_id" :selected-id="state.personaId" :selected-ids="state.personaIds" :disabled="initializing || state.loading || state.selectionSaving || state.submitting" @change="chat.setPersonas" />
						</div>
						<ChatModelSelector v-if="settings" :profiles="settings.connections" :active-id="settings.active_connection_id" :selection="state.selection" :compact-model-name="!webClient || remoteDesktop" :disabled="initializing || state.loading || state.selectionSaving || state.submitting" @change="applyModel" @notice="state.error = $event" />
					</template>
				</ChatComposer>
			</section>
			<ChatSidePanel :tabs="sideTabs" :active-id="activeSideTab" :open="sidePanelOpen" :mobile="mobile"
				:overlay="sidePanelOverlay" :sizing="sidePanelSizing" @resize="resizePanel"
				@select="activeSideTab = $event" @close="closeSideTab" @collapse="sidePanelOpen = false">
				<template v-for="tab in sideTabs" :key="tab.id">
					<ChatSearchPane v-if="tab.kind === 'search'" v-show="activeSideTab === tab.id"
						:open="sidePanelOpen && activeSideTab === tab.id" :conversation-id="state.activeId" :jumping="searchJumping"
						:jump-error="searchJumpError" @jump="jumpToSearchHit" />
					<AttachmentPreviewPane v-else v-show="activeSideTab === tab.id" :item="tab.item" :active="sidePanelOpen && activeSideTab === tab.id" />
				</template>
			</ChatSidePanel>
			<Teleport v-if="mobile && chatActive" defer to="#mobile-chat-search-action">
				<el-button v-if="sideTabs.length" text circle :icon="sidePanelOpen ? Fold : Expand" :aria-expanded="sidePanelOpen"
					:aria-label="sidePanelOpen ? '收起侧栏' : '展开侧栏'" :title="sidePanelOpen ? '收起侧栏' : '展开侧栏'" @click="sidePanelOpen = !sidePanelOpen" />
				<el-button text circle class="compact-heading-action" :icon="Search" :disabled="!state.activeId" aria-label="搜索聊天" title="搜索聊天" @click="openSearch" />
			</Teleport>
			<Teleport v-if="mobile && chatActive" defer to="#mobile-chat-configuration">
				<button type="button" class="mobile-config-trigger" aria-label="打开会话配置" :aria-expanded="mobileConfigOpen"
					@click="mobileConfigOpen = true">{{ mobileConfigurationSummary }}</button>
			</Teleport>
			<el-drawer v-if="mobile && chatActive" v-model="mobileConfigOpen" class="chat-persona-drawer mobile-chat-config"
				direction="btt" size="auto" title="会话配置" modal-class="mobile-glass-scrim" append-to-body destroy-on-close>
				<div class="mobile-config-row">
					<span>人格</span>
					<ChatPersonaSelector v-if="settings" :profiles="settings.personas" :default-id="settings.default_persona_id"
						:selected-id="state.personaId" :selected-ids="state.personaIds" :disabled="initializing || state.loading || state.selectionSaving || state.submitting" @change="chat.setPersonas" />
				</div>
			<div v-if="account.state.account?.admin && !wailsHost && !remoteDesktop" class="mobile-config-row">
					<span>工作区</span>
					<div v-if="workspaceName" class="mobile-workspace">
						<div>
							<strong :title="workspaceName">{{ workspaceName }}</strong>
							<small>{{ chat.workspaceActive ? '在工作区中进行' : '不在工作区中进行' }}</small>
						</div>
						<el-switch :model-value="chat.workspaceActive" size="small" aria-label="在工作区中进行"
							:disabled="state.loading || state.selectionSaving || state.submitting" @change="toggleWorkspace(Boolean($event))" />
					</div>
					<small v-else>请在主机端选择</small>
				</div>
				<div class="mobile-config-row">
					<span>当前模型</span>
					<ChatModelSelector v-if="settings" :profiles="settings.connections" :active-id="settings.active_connection_id"
						:selection="state.selection" :disabled="initializing || state.loading || state.selectionSaving || state.submitting"
						@change="applyModel" @notice="state.error = $event" />
				</div>
				<p v-if="state.error" class="error mobile-config-error" role="alert">{{ state.error }}</p>
			</el-drawer>
		</div>
		<el-dialog :model-value="!!messageEditor.target" title="编辑消息" width="min(660px, 90vw)" :show-close="!actionPending" :close-on-click-modal="!actionPending" :close-on-press-escape="!actionPending" @close="messageEditor.target = null" append-to-body>
			<MessageEditor v-if="messageEditor.target" :text="messageEditor.text" :capabilities="messageEditor.capabilities" :choices="editChoices" :attachments="messageEditor.target.attachments" :busy="actionPending" :error="messageEditor.error" :keyboard-submit="!webClient || remoteDesktop" @change="updateEditDraft" @save="resubmit" @cancel="messageEditor.target = null" />
		</el-dialog>
	</div>
</template>

<style scoped lang="scss">
.mobile-config-trigger {
	display: block; width: 100%; padding: 1px 0; border: 0; background: transparent; color: var(--text-muted);
	overflow: hidden; white-space: nowrap; text-overflow: ellipsis; text-align: left; font-size: 11px; line-height: 14px;
}
.mobile-config-row {
	display: grid; grid-template-columns: minmax(64px, 1fr) minmax(0, 2.4fr); align-items: center; gap: 14px;
	min-height: 58px; padding: 8px 6px; border-bottom: 1px solid var(--line); font-size: 14px;
	&:last-of-type { border-bottom: 0; }
	> :last-child { justify-self: end; min-width: 0; }
	small { color: var(--text-muted); }
	:deep(.persona-selector), :deep(.model-selector) { max-width: 100%; }
	:deep(.persona-trigger), :deep(.model-trigger) {
		height: auto; min-height: 44px; max-width: 100%; padding: 8px 4px;
		> span { display: block; min-width: 0; text-align: end; }
	}
	:deep(.persona-selector.persona-trigger .persona-label),
	:deep(.model-selector .model-trigger span:first-child) {
		white-space: normal; overflow-wrap: anywhere; line-height: 1.45;
	}
}
.mobile-workspace {
	display: flex; align-items: center; gap: 12px; max-width: 100%;
	div { min-width: 0; text-align: right; }
	strong, small { display: block; overflow-wrap: anywhere; line-height: 1.45; }
	strong { font-size: 13px; font-weight: 600; }
	.el-switch { flex-shrink: 0; }
}
.mobile-config-error { margin: 6px 4px; }
.workspace-project {
	max-inline-size: 144px;
	min-inline-size: 0;
	padding-inline: 4px;
	:deep(> span) { min-inline-size: 0; }
}
.workspace-project-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.workspace-project-status { flex-shrink: 0; margin-inline-start: 4px; color: var(--text-muted); font-size: 12px; }
.workspace-menu-heading {
	padding: 0 4px 8px;
	border-bottom: 1px solid var(--line);
	overflow-wrap: anywhere;
	strong { display: flex; align-items: center; gap: 6px; color: var(--text-primary); }
	.el-icon { flex: none; }
}
.workspace-menu-path { margin: 4px 0 0; color: var(--text-muted); font-size: 12px; }
.workspace-menu-actions { display: grid; padding-top: 6px; .el-button { justify-content: flex-start; margin: 0; } }

.chat-workspace {
	display: flex;
	flex-direction: column;
	width: 100%;
	height: 100%;
	@media (min-width: 768px) {
		--chat-body-font: sans-serif, 'Segoe UI', 'Microsoft YaHei UI', 'Microsoft YaHei';
		--chat-body-size: 14px;
		--chat-body-leading: 1.75;
		--chat-code-font: 'Cascadia Mono', 'Cascadia Code', Consolas, monospace;
	}
}
.chat-header {
	height: 64px;
	flex-shrink: 0;
	display: flex;
	align-items: center;
	gap: 16px;
	padding: 0 28px;
	border-bottom: 1px solid var(--line);
	strong {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		flex: 1;
	}
	.chat-actions {
		display: flex;
		align-items: center;
		gap: 4px;
		.el-button { margin: 0; }
	}
}
.workspace {
	position: relative;
	display: flex;
	flex: 1;
	min-height: 0;
}
.persona-controls {
	display: flex;
	align-items: center;
	gap: 2px;
	min-width: 0;
}
.chat {
	container-type: inline-size;
	flex: 1;
	min-width: 0;
	display: flex;
	flex-direction: column;
	.draft-notice {
		width: min(850px, calc(100% - 60px));
		margin: 4px auto;
		font-size: 12px;
	}
	.notice {
		margin: 10px 30px 0;
		font-size: 13px;
	}
}
</style>
