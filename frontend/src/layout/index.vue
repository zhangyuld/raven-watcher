<script setup lang="ts">
import type { VNode } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import WorkbenchSidebar from '@/layout/components/WorkbenchSidebar.vue'
import WindowControls from '@/layout/components/WindowControls.vue'
import { ref, computed, onMounted, onBeforeUnmount, provide, watch } from 'vue'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { useChatDraftsStore } from '@/stores/chatDrafts'
import { useChatStore } from '@/stores/chat'
import { Check, MoreFilled, Refresh, Warning } from '@element-plus/icons-vue'
import { logoutAccount } from '@/api/accounts'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import { useRouter } from 'vue-router'
import { useWorkbenchNavigation } from './useWorkbenchNavigation'
import { useMobileBack } from './useMobileBack'
import { observeTaskNotice } from '@/api/desktop/window'
import { workbenchSidebarCompactKey } from './workbenchSidebarContext'
/** Settings use the full window; conversation state remains owned by the chat store. */
defineSlots<{ default(): VNode[] }>()
const route = useRoute()
const router = useRouter()
const mobile = useMobileLayout()
const drawer = ref(false)
const sidebarCollapsed = ref<boolean>(localStorage.getItem('raven:sidebar-collapsed') === 'true')
const sidebarCompacted = ref(false)
provide(workbenchSidebarCompactKey, sidebarCompacted)
/** Persist the desktop rail independently of mobile drawer visibility. */
function toggleSidebar(): void {
  sidebarCollapsed.value = !sidebarCollapsed.value
  localStorage.setItem('raven:sidebar-collapsed', String(sidebarCollapsed.value))
}
const { navigate } = useWorkbenchNavigation()
useMobileBack(mobile, drawer)
const sessionError = ref('')
type RefreshFeedback = 'idle' | 'loading' | 'done' | 'failed'
const refreshFeedback = ref<RefreshFeedback>('idle')
const refreshLabel = computed(() => ({ idle: '刷新聊天记录', loading: '正在刷新', done: '刷新完成', failed: '刷新失败' })[refreshFeedback.value])
let refreshTimer: ReturnType<typeof setTimeout> | undefined
let refreshGeneration = 0
/** Keep network failures visible while leaving the authenticated workspace intact. */
async function exitBrowser(): Promise<void> { try { await useChatDraftsStore().flush(); await logoutAccount() } catch (error) { sessionError.value = String(error) } }
/** Save the active draft before a service action replaces the remote page. */
async function changeService(action: 'address' | 'reconnect'): Promise<void> {
  sessionError.value = ''
  try {
    const reconnectInPlace = action === 'reconnect' && window.ravenRemoteDesktop?.mode === 'local'
    if (!reconnectInPlace) await useChatDraftsStore().flush()
    const reused = await window.ravenRemoteDesktop?.serviceAction(action)
    if (reused) await chat.refreshCurrent()
  } catch (error) { sessionError.value = String(error) }
}
const chat = useChatStore()
/** Discard feedback belonging to a conversation that the user has left. */
function resetRefresh(): void {
  refreshGeneration++
  clearTimeout(refreshTimer)
  refreshFeedback.value = 'idle'
}
watch(() => chat.state.activeId, resetRefresh)
onBeforeUnmount(resetRefresh)
/** Open the conversation selected by the host desktop notification. */
function openTaskNotice(conversationId: string): void {
  void router.replace({ name: 'chat', query: { taskConversation: conversationId } })
    .catch(error => { sessionError.value = String(error) })
}
let stopTaskNotices: (() => void) | undefined
onMounted(() => { stopTaskNotices = observeTaskNotice(openTaskNotice) })
onBeforeUnmount(() => stopTaskNotices?.())
/** Reconcile persisted messages while retaining the active conversation and unsent draft. */
async function refreshChat(): Promise<void> {
  if (refreshFeedback.value === 'loading') return
  const generation = ++refreshGeneration
  clearTimeout(refreshTimer)
  refreshFeedback.value = 'loading'
  const refreshed = await chat.refreshCurrent().catch(() => false)
  if (generation !== refreshGeneration) return
  refreshFeedback.value = refreshed === undefined ? 'idle' : refreshed ? 'done' : 'failed'
  refreshTimer = setTimeout(resetRefresh, 1150)
}
/** Acknowledge an Android menu request synchronously, then use the existing authenticated logout API. */
function shellLogout(event: Event): void { if (webClient) { event.preventDefault(); void exitBrowser() } }
/** Track the visual viewport so the composer remains above the phone keyboard. */
function resizeViewport(): void { document.documentElement.style.setProperty('--app-height', `${mobile.value ? window.visualViewport?.height ?? window.innerHeight : window.innerHeight}px`) }
onMounted(() => { resizeViewport(); window.visualViewport?.addEventListener('resize', resizeViewport); window.addEventListener('resize', resizeViewport); window.addEventListener('raven:logout', shellLogout) })
onBeforeUnmount(() => { window.visualViewport?.removeEventListener('resize', resizeViewport); window.removeEventListener('resize', resizeViewport); window.removeEventListener('raven:logout', shellLogout) })
const title = computed(() => chat.state.conversations.find(item => item.id === chat.state.pendingConversationId)?.title ?? chat.viewedConversation?.title ?? '渡鸦')
</script>

<template>
	<div class="application">
		<WorkbenchSidebar v-if="route.name === 'chat' && !mobile" :collapsed="sidebarCollapsed || sidebarCompacted" :compacted="sidebarCompacted"
			@toggle="toggleSidebar" @logout="exitBrowser" @service="changeService" />
    <el-drawer v-if="mobile" v-model="drawer" direction="ltr" :size="'min(280px, 80vw)'" :with-header="false" class="mobile-conversations" modal-class="mobile-glass-scrim"><WorkbenchSidebar @toggle="drawer = false" @navigate="drawer = false" @logout="exitBrowser" @service="changeService" /></el-drawer>
		<div class="workbench-main">
			<WindowControls v-if="remoteDesktop || (!webClient && !mobile)" />
      <header v-if="mobile ? route.name === 'chat' : webClient && !remoteDesktop" class="mobile-heading">
        <el-button v-if="route.name === 'chat' && mobile" text aria-label="打开对话列表" :aria-expanded="drawer" @click="drawer = true">☰</el-button>
        <div v-if="mobile" class="mobile-heading-title">
          <strong>{{ title }}</strong>
          <div id="mobile-chat-configuration" />
        </div>
        <strong v-else>{{ route.name === 'chat' ? title : '设置' }}</strong>
        <div v-if="route.name === 'chat' && mobile" class="mobile-heading-controls">
          <div id="mobile-chat-search-action" class="mobile-chat-actions" />
          <el-button text circle class="compact-heading-action refresh-current" :class="refreshFeedback"
            :icon="refreshFeedback === 'done' ? Check : refreshFeedback === 'failed' ? Warning : Refresh"
            :loading="refreshFeedback === 'loading'" :disabled="chat.state.loading || chat.state.selectionSaving || chat.state.submitting"
            aria-label="刷新当前对话" :aria-busy="refreshFeedback === 'loading'" :title="refreshLabel" @click="refreshChat" />
          <span class="refresh-announcement" role="status">{{ refreshFeedback === 'idle' ? '' : refreshLabel }}</span>
        </div>
        <el-button v-if="route.name === 'chat' && !mobile" text aria-label="设置" @click="router.push('/settings')">设置</el-button>
        <el-dropdown v-if="webClient && !mobile" trigger="click" @command="exitBrowser"><el-button text circle :icon="MoreFilled" aria-label="更多" /><template #dropdown><el-dropdown-menu><el-dropdown-item command="logout">退出登录</el-dropdown-item></el-dropdown-menu></template></el-dropdown>
      </header>
			<nav v-if="route.name !== 'chat' && !mobile" class="settings-navigation" aria-label="设置页面导航"><RouterLink to="/">← 返回对话</RouterLink></nav>
			<p v-if="sessionError" class="error" role="alert">{{ sessionError }}</p><main class="main"><slot /></main>
		</div>
	</div>
</template>

<style scoped lang="scss">
.mobile-heading-controls {
  display: flex; flex: none; align-items: center; margin-inline-end: 6px;
  :deep(.el-button.compact-heading-action) {
    flex: 0 0 32px; width: 32px; min-width: 32px; height: 40px;
    display: grid; place-items: center; padding: 0;
    -webkit-tap-highlight-color: transparent;
    &:hover, &:active, &.is-loading::before { background-color: transparent; }
    .el-icon { margin: 0; }
  }
}
.mobile-chat-actions { display: flex; align-items: center; gap: 4px; :deep(.el-button) { margin: 0; } }
.mobile-heading { display: flex; align-items: center; flex-shrink: 0; gap: 8px; min-height: var(--mobile-heading-height, 48px); padding: env(safe-area-inset-top) 8px 0; border-bottom: 1px solid var(--line); strong { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 14px; } .el-button { margin: 0; } }
.mobile-heading-title {
  flex: 1; min-width: 0; text-align: left;
  strong { display: block; line-height: 18px; }
}
.refresh-current {
  &.done { color: var(--el-color-primary); }
  &.failed { color: var(--el-color-danger); }
}
.refresh-announcement { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.application {
	display: flex;
	height: var(--app-height, 100dvh);
}
.workbench-main {
	flex: 1;
	min-width: 0;
	display: flex;
	flex-direction: column;
	.settings-navigation {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 16px 32px;
		border-bottom: 1px solid var(--line);
		gap: 20px;
		div {
			display: flex;
			gap: 20px;
		}
		a {
			user-select: none;
			color: var(--text-muted);
			text-decoration: none;
			font-size: 13px;
			&.router-link-exact-active {
				color: var(--el-color-primary);
			}
		}
	}
	.main {
		flex: 1;
		min-width: 0;
		min-height: 0;
		overflow: auto;
	}
}
</style>
