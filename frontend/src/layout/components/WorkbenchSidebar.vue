<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useSettingsStore } from '@/stores/settings'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { ArrowLeft, ArrowRight, Expand, Fold, MoreFilled, Plus, Setting } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import { useAccountStore } from '@/stores/account'
import { useChatStore } from '@/stores/chat'
import { useNotificationsStore } from '@/stores/notifications'
import type { TaskNotification } from '@/types/chat'
import WorkbenchMore from './WorkbenchMore.vue'
import ConversationList from '@/views/chat/components/ConversationList.vue'
import { confirmConversationDeletion } from '@/views/chat/confirmConversationDeletion'
import TaskInbox from '@/views/chat/components/TaskInbox.vue'
import ravenLogo from '@/assets/branding/raven.png'
import ravenDarkLogo from '@/assets/branding/raven-dark.png'
import { useWorkbenchNavigation } from '@/layout/useWorkbenchNavigation'
const chat = useChatStore()
const account = useAccountStore()
const inbox = useNotificationsStore()
const router = useRouter()
const { navigate } = useWorkbenchNavigation()
/** Publish successful navigation and let the layout own authenticated browser logout. */
const emit = defineEmits<{ navigate: []; logout: []; toggle: []; service: [action: 'address' | 'reconnect'] }>()
/** Route the three fixed remote menu commands through the layout. */
function remoteCommand(command: 'address' | 'reconnect' | 'logout'): void {
	if (command === 'logout') emit('logout')
	else emit('service', command)
}
/** The desktop workbench owns the saved layout preference. */
defineProps<{ collapsed?: boolean; compacted?: boolean }>()
const mobile = useMobileLayout()
const disabled = computed(() => chat.state.loading || chat.state.selectionSaving)
/** Open a conversation in the shared workspace, including from settings. */
async function select(id: string): Promise<boolean> {
	if (chat.state.selectionSaving || (chat.state.loading && !chat.state.switching && !remoteDesktop)) return false
	const selection = chat.select(id)
	emit('navigate')
	if (router.currentRoute.value.name !== 'chat') await navigate('/')
	if (webClient && !remoteDesktop) void useSettingsStore().load().catch(error => { if (chat.state.activeId === id || chat.state.pendingConversationId === id) chat.state.error = String(error) })
	await selection
	return !chat.state.error && chat.state.activeId === id
}
/** Create a conversation and return from configuration pages. */
async function create(): Promise<void> {
	if (disabled.value) return
	if (router.currentRoute.value.name !== 'chat' && (await navigate('/'))) return
	await chat.newConversation(); emit('navigate')
}
/** Confirm deletion from the persistent sidebar on any page. */
async function remove(id: string): Promise<void> {
	const title = chat.state.conversations.find((item) => item.id === id)?.title ?? '此对话'
	try {
		const token = await confirmConversationDeletion(id, `删除“${title}”及全部聊天记录和回复任务？删除后无法恢复，正在生成的聊天回复将停止。仅由此对话支持的记忆和图谱记录也将清理，有其他独立来源的事实会保留。`, '删除对话')
		await chat.remove(id, token)
	} catch (error) {
		if (error !== 'cancel' && error !== 'close') chat.state.error = String(error)
	}
}
/** Prefill the existing name and validate before saving the user's edit. */
async function rename(id: string): Promise<void> {
	if (disabled.value) return
	const conversation = chat.state.conversations.find((item) => item.id === id)
	if (!conversation) return
	try {
		const result = await ElMessageBox.prompt('请输入对话名称', '重命名对话', {
			inputValue: conversation.title,
			confirmButtonText: '保存',
			cancelButtonText: '取消',
			inputValidator: (value: string) => (!value.trim() ? '对话名称不能为空' : value.length > 100 ? '对话名称不能超过 100 个字符' : true),
		})
		if (result.value.trim() !== conversation.title) await chat.rename(id, result.value.trim())
	} catch {
		return
	}
}
/** Move a chat to the archive and surface failures in the chat workspace. */
async function archive(id: string): Promise<void> {
	try { await chat.setArchived(id, true) }
	catch (error) { chat.state.error = String(error) }
}
/** Mark a reminder read only when its conversation has loaded successfully. */
async function openNotification(notification: TaskNotification): Promise<void> {
	if (disabled.value) return
	if (await select(notification.conversation_id)) await inbox.read(notification.id)
}
onMounted(async () => {
	if (router.currentRoute.value.name !== 'chat') await chat.initialize()
})
</script>

<template>
	<aside class="workbench-sidebar" :class="{ collapsed }" aria-label="工作空间">
		<header class="sidebar-heading">
			<div class="brand" title="渡鸦 Raven-Watcher">
				<img class="raven-logo-light" :src="ravenLogo" alt="渡鸦 Raven-Watcher" />
				<img class="raven-logo-dark" :src="ravenDarkLogo" alt="渡鸦 Raven-Watcher" />
				<strong><span>渡鸦</span></strong>
			</div>
			<div class="sidebar-actions">
				<el-button text circle aria-label="设置" title="设置" @click="navigate('/settings'); emit('navigate')">
					<el-icon><Setting /></el-icon>
				</el-button>
				<TaskInbox v-if="!webClient && !mobile" :disabled="disabled" @open="openNotification" />
				<el-button text circle :icon="collapsed ? Expand : Fold" :disabled="compacted" :aria-expanded="mobile || !collapsed" :aria-label="collapsed ? '展开对话侧栏' : '收起对话侧栏'" :title="collapsed ? '展开对话侧栏' : '收起对话侧栏'" @click="emit('toggle')" />
        <WorkbenchMore v-if="webClient && mobile" />
			</div>
		</header>
		<button v-if="!mobile && !compacted" class="sidebar-edge-toggle" type="button" :aria-expanded="!collapsed" :aria-label="collapsed ? '从边缘展开对话侧栏' : '从边缘收起对话侧栏'" @click="emit('toggle')">
			<el-icon><ArrowRight v-if="collapsed" /><ArrowLeft v-else /></el-icon>
		</button>
		<el-button v-if="collapsed" text circle :icon="Plus" :disabled="disabled" aria-label="新建对话" title="新建对话" @click="create" />
		<ConversationList v-else :conversations="chat.state.conversations" :active-id="chat.state.pendingConversationId || chat.state.activeId" :disabled="disabled" :select-disabled="chat.state.selectionSaving || (chat.state.loading && !chat.state.switching && !remoteDesktop)" @create="create" @select="select" @remove="remove" @rename="rename" @pin="chat.setPinned" @archive="archive" />
		<div v-if="!collapsed || remoteDesktop" class="sidebar-footer">
			<div class="account-summary">
				<span v-if="!collapsed" class="account-nickname" :title="account.state.account?.name">{{ account.state.account?.name }}</span>
				<el-dropdown v-if="remoteDesktop" trigger="click" placement="top-end" @command="remoteCommand">
					<el-button text circle :icon="MoreFilled" aria-label="更多" />
					<template #dropdown>
						<el-dropdown-menu>
							<el-dropdown-item command="address">修改服务地址</el-dropdown-item>
							<el-dropdown-item command="reconnect">重新连接</el-dropdown-item>
							<el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
						</el-dropdown-menu>
					</template>
				</el-dropdown>
				<el-button v-else text size="small" @click="emit('logout')">{{ mobile ? '退出登录' : '切换登录' }}</el-button>
			</div>
		</div>
	</aside>
</template>

<style scoped lang="scss">
.workbench-sidebar {
	position: relative;
	width: 220px;
	flex-shrink: 0;
	background: var(--surface-muted);
	border-right: 1px solid var(--line);
	display: flex;
	flex-direction: column;
	padding: 22px 16px;
	&.collapsed {
		width: 52px;
		align-items: center;
		padding-inline: 6px;
		.sidebar-heading, .sidebar-actions { flex-direction: column; }
		.sidebar-heading { gap: 10px; margin-bottom: 4px; }
		.brand strong { display: none; }
	}
	.sidebar-heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 6px;
		margin-bottom: 20px;
		.brand {
			display: flex;
			align-items: center;
			gap: 8px;
			min-width: 0;
			-webkit-app-region: drag;
			--wails-draggable: drag;
			img {
				width: 32px;
				height: 32px;
			}
		}
		strong {
			font-size: 12px;
			letter-spacing: 0.2px;
			white-space: nowrap;
			line-height: 1.8;
			span {
				display: block;
			}
		}
		.sidebar-actions {
			display: flex;
			align-items: center;
			flex-shrink: 0;
			gap: 4px;
			-webkit-app-region: no-drag;
			--wails-draggable: no-drag;
			> .el-button,
			> :deep(.inbox-trigger) {
				display: inline-flex;
				align-items: center;
				justify-content: center;
				flex: 0 0 auto;
				width: 32px;
				height: 32px;
				margin: 0;
				padding: 0;
			}
		}
	}
	.sidebar-edge-toggle {
		position: absolute;
		z-index: 1;
		inset-block-start: 50%;
		inset-inline-end: 0;
		transform: translateY(-50%);
		display: grid;
		place-items: center;
		width: 18px;
		height: 54px;
		padding: 0;
		border: 1px solid var(--line);
		border-inline-end: 0;
		border-radius: 8px 0 0 8px;
		background: var(--surface);
		color: var(--text-muted);
		font-size: 12px;
		opacity: 0;
		cursor: pointer;
		-webkit-app-region: no-drag;
		--wails-draggable: no-drag;
		&:hover, &:focus-visible {
			opacity: 1;
			color: var(--text-primary);
		}
		&:focus-visible {
			outline: 2px solid var(--el-color-primary);
			outline-offset: -2px;
		}
	}
	.sidebar-error {
		font-size: 12px;
		overflow-wrap: anywhere;
	}
	.sidebar-footer {
    .account-summary { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; .account-nickname { flex: 1; min-width: 0; text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; } .el-button { flex-shrink: 0; margin: 0; padding-right: 0; } }
		font-weight: 600;
		font-size: 12px;
		color: var(--text-3);
		margin-top: auto;
		text-align: center;
	}
}
</style>
