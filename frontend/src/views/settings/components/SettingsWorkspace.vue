<script setup lang="ts">
import { computed, nextTick, onActivated, onDeactivated, onMounted, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { useMobileBackLayer } from '@/layout/useMobileBack'
import { ArrowRight } from '@element-plus/icons-vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAccountStore } from '@/stores/account'
import { useSettingsStore } from '@/stores/settings'
import { settingsTab, settingsTabs } from '@/views/settings/tabs'
import { getApplicationVersion, getSettings } from '@/api/settings'
import type { SettingsTabId, SettingsTabsState } from '@/types/settings'
const preferences = useSettingsStore()
const account = useAccountStore()
const route = useRoute()
const router = useRouter()
const mobile = useMobileLayout()
const basicTabs = computed(() => settingsTabs.slice(0, 6).filter(tab =>
	tab.id !== 'release' || (!webClient && account.state.account?.admin),
))
const groups = computed(() => mobile.value || webClient ? [
	{ label: '基础配置', tabs: basicTabs.value },
	{ label: '知识与记忆', tabs: settingsTabs.filter(tab => tab.id === 'archives' || (remoteDesktop && ['knowledge', 'memory', 'graph'].includes(tab.id))) },
] : [
	{ label: '基础配置', tabs: basicTabs.value },
	{ label: '扩展能力', tabs: settingsTabs.slice(6, 8) },
	{ label: '知识与记忆', tabs: settingsTabs.slice(8) },
])
const visibleTabs = computed(() => groups.value.flatMap(group => group.tabs))
const mobileEditor = ref(Boolean(route.query.tab))
const editorVersion = ref(0)
const active = ref<SettingsTabId>(settingsTab(route.query.tab))
const container = ref<HTMLElement | null>(null)
const version = ref('')
/** Cached phone settings retain their selected tab and independent nested scroll positions. */
interface SettingsScrollPosition { path: number[]; top: number; left: number }
let scrollPositions: SettingsScrollPosition[] = []
let visible = true
let activated = false
const refreshing = ref<boolean>(false)
const refreshError = ref<string>('')
let discarded = false
const state = reactive<SettingsTabsState>({
	dirty: Object.fromEntries(settingsTabs.map((tab) => [tab.id, false])) as Record<SettingsTabId, boolean>,
	busy: Object.fromEntries(settingsTabs.map((tab) => [tab.id, false])) as Record<SettingsTabId, boolean>,
	loading: true,
	error: '',
})
if (!visibleTabs.value.some(tab => tab.id === active.value)) active.value = 'general'
watch(visibleTabs, tabs => {
	if (!tabs.some(tab => tab.id === active.value)) active.value = 'general'
})
const activeLabel = computed(() => visibleTabs.value.find(tab => tab.id === active.value)?.label)
const busy = computed(() => Object.values(state.busy).some(Boolean))
const dirty = computed(() => Object.values(state.dirty).some(Boolean))
/** Load saved configuration before lazily mounting individual module editors. */
async function load(): Promise<void> {
	if (remoteDesktop && preferences.settings) {
		state.loading = false
		state.error = ''
		void getApplicationVersion().then(value => { version.value = value }).catch(() => {})
		void refreshEditors()
		return
	}
	state.loading = true
	state.error = ''
	try {
		const [, currentVersion] = await Promise.all([preferences.load(), getApplicationVersion()])
		version.value = currentVersion
	} catch (error) {
		state.error = String(error)
	} finally {
		state.loading = false
	}
}
/** Reflect tab selection in the URL without discarding any mounted draft. */
async function select(value: string | number): Promise<void> {
	if (!visible || (refreshing.value && !remoteDesktop) || busy.value) return
	active.value = visibleTabs.value.some(tab => tab.id === value) ? settingsTab(value) : 'general'
	if (mobile.value) mobileEditor.value = true
	void router.replace({ name: 'settings', query: { ...route.query, tab: active.value } })
  if (webClient && !remoteDesktop && !dirty.value) {
    refreshing.value = true
    try { await preferences.load(); if (visible && !dirty.value) editorVersion.value++ }
    catch (error) { if (visible) state.error = String(error) }
    finally { refreshing.value = false }
  }
	if (!visible) return
	container.value?.querySelector<HTMLElement>('.el-tabs__content')?.scrollTo({ top: 0, left: 0 })
}
watch(
	() => route.query.tab,
	(value) => {
		if (route.name !== 'settings' && remoteDesktop) return
		if ((mobile.value || remoteDesktop) && value === undefined) return
		active.value = visibleTabs.value.some(tab => tab.id === value) ? settingsTab(value) : 'general'
	}
)
/** Return to the phone settings index while keeping mounted editor drafts. */
function closeMobileEditor(): boolean {
	if (!visible || !mobile.value || !mobileEditor.value || route.name !== 'settings') return false
	if (busy.value || (refreshing.value && !remoteDesktop)) return true
	mobileEditor.value = false
	void router.replace({ name: 'settings', query: { ...route.query, tab: undefined } })
	return true
}
useMobileBackLayer(() => {
	if ([...container.value?.querySelectorAll('[data-settings-subpage]') ?? []].some(element => element.getClientRects().length)) return false
	return closeMobileEditor()
})
/** Follow the same nested navigation order as the phone's Back button. */
function backFromSettings(): void {
	if (window.dispatchEvent(new Event('raven:back-layer', { cancelable: true }))) void router.replace('/')
}
onBeforeRouteLeave(async () => {
	if (busy.value) {
		ElMessage.info('请等待当前设置操作完成')
		return false
	}
	if (!dirty.value || remoteDesktop) { captureScroll(); return true }
	try {
		await ElMessageBox.confirm('设置中有未保存修改，离开后将丢弃这些修改。', '离开设置', { confirmButtonText: '丢弃并离开', cancelButtonText: '继续编辑', type: 'warning' })
		discarded = true; captureScroll()
		return true
	} catch {
		return false
	}
})
/** Capture only containers with a nonzero position before the cached DOM is detached. */
function captureScroll(): void {
  scrollPositions = []
  const root = container.value
  if (!root) return
  for (const element of [root, ...root.querySelectorAll<HTMLElement>('*')]) {
    if (!element.scrollTop && !element.scrollLeft) continue
    const path: number[] = []
    let current: HTMLElement | null = element
    while (current && current !== root) { const parent: HTMLElement | null = current.parentElement; if (!parent) break; path.unshift(Array.from(parent.children).indexOf(current)); current = parent }
    scrollPositions.push({ path, top: element.scrollTop, left: element.scrollLeft })
  }
}
/** Restore independent scroll areas after refreshed editors have mounted. */
function restoreScroll(): void {
  if (!visible) return
  for (const position of scrollPositions) {
    let element: Element | undefined | null = container.value
    for (const index of position.path) element = element?.children[index]
    if (element instanceof HTMLElement) { element.scrollTop = position.top; element.scrollLeft = position.left }
  }
}
/** Refresh saved data without replacing the entire settings screen with a loading state. */
async function refreshEditors(): Promise<void> {
  if (!webClient || state.loading || refreshing.value || busy.value || (dirty.value && !discarded)) return
  refreshing.value = true
  refreshError.value = ''
  try {
    if (remoteDesktop) {
      const baseline = JSON.stringify(preferences.settings)
      const canApply = (): boolean => visible && !busy.value && !dirty.value && baseline === JSON.stringify(preferences.settings)
      const incoming = await getSettings({ acceptRevision: canApply })
      if (!canApply() || baseline === JSON.stringify(incoming)) return
      captureScroll()
      preferences.settings = incoming
    } else await preferences.load()
    if (!visible || (dirty.value && !discarded)) return
    state.error = ''; discarded = false
    for (const tab of settingsTabs) { state.dirty[tab.id] = false; state.busy[tab.id] = false }
    editorVersion.value++
    await nextTick(); requestAnimationFrame(restoreScroll)
  } catch (error) { if (visible) { if (remoteDesktop) refreshError.value = String(error); else state.error = String(error) } }
  finally { refreshing.value = false }
}
/** Refresh only visible pristine settings, leaving the cached chat page untouched. */
function foreground(): void { if (visible && webClient && document.visibilityState === 'visible') { captureScroll(); void refreshEditors() } }
onActivated(() => { visible = true; if (activated) { void nextTick().then(restoreScroll); void refreshEditors() } activated = true })
onDeactivated(() => { visible = false })
onMounted(() => { void load(); document.addEventListener('visibilitychange', foreground) })
onBeforeUnmount(() => document.removeEventListener('visibilitychange', foreground))
</script>

<template>
	<div ref="container" class="page settings-page">
		<header class="settings-heading">
			<el-button v-if="mobile" text :aria-label="mobileEditor ? '返回上一层' : '返回对话'" :disabled="busy || (refreshing && !remoteDesktop)" @click="backFromSettings">←</el-button>
			<h1>{{ mobile && mobileEditor ? activeLabel : '设置' }}</h1>
			<span v-if="version && (!mobile || !mobileEditor)" class="muted app-version">v{{ version }}</span>
		</header>
		<p v-if="state.loading" class="muted">正在读取配置…</p>
		<p v-if="state.error" class="error">{{ state.error }}</p>
		<p v-if="refreshError && !state.error" class="error" role="status">{{ refreshError }} <el-button text @click="refreshEditors">重试同步</el-button></p>
		<el-button v-if="state.error && !state.loading" @click="load">重新加载</el-button>
		<div v-if="!state.loading && !state.error" class="settings-body">
		<nav v-show="!mobile || !mobileEditor" class="settings-index" aria-label="设置分类">
			<section v-for="group in groups" :key="group.label">
				<p>{{ group.label }}</p>
				<button v-for="tab in group.tabs" :key="tab.id" type="button" :aria-current="!mobile && tab.id === active ? 'page' : undefined" :disabled="busy || (refreshing && !remoteDesktop)" @click="select(tab.id)">
					<el-icon class="settings-tab-icon" aria-hidden="true"><component :is="tab.icon" /></el-icon>
					<span class="settings-tab-label">{{ tab.label }}</span>
					<span v-if="state.dirty[tab.id]" class="settings-unsaved">未保存</span>
					<el-icon v-if="mobile" class="settings-tab-chevron" aria-hidden="true"><ArrowRight /></el-icon>
				</button>
			</section>
		</nav>
		<el-tabs v-show="!mobile || mobileEditor" v-loading="refreshing && !remoteDesktop" :inert="refreshing && !remoteDesktop" :aria-busy="refreshing" :model-value="active" class="settings-tabs" @update:model-value="select">
			<el-tab-pane v-for="tab in visibleTabs" :key="tab.id" :class="{ 'persona-pane': tab.id === 'personas' }" :label="tab.label" :name="tab.id" :disabled="busy || (refreshing && !remoteDesktop)" lazy><div class="settings-module" :class="{ 'persona-module': tab.id === 'personas' }"><component :key="`${tab.id}:${editorVersion}`" :is="tab.component" @dirty="state.dirty[tab.id] = $event" @busy="state.busy[tab.id] = $event" /></div></el-tab-pane>
		</el-tabs>
		</div>
	</div>
</template>

<style scoped lang="scss">
.settings-module {
	:deep(.settings-module-title) {
		margin: 0 0 16px;
		font-size: 24px;
		font-weight: 600;
		line-height: 1.25;
		&:has(+ .settings-module-description) { margin-bottom: 8px; }
		&.is-inline { margin: 0; }
	}
	:deep(.settings-module-description) {
		margin: 0 0 16px;
		color: var(--text-muted);
		font-size: 13px;
		line-height: 1.55;
	}
	:deep(.settings-module-description + .actions) { margin-top: 0; }
	@media (max-width: 767px) {
		:deep(.settings-module-title) { display: none; }
	}
}

.settings-body { display: flex; flex: 1; min-height: 0; }
.settings-index {
	--settings-tab-font: 14px;
	--settings-tab-icon: 16px;
	--settings-tab-height: 40px;
	flex: 0 0 150px;
	padding: 4px 12px 16px 0;
	border-inline-end: 1px solid var(--line);
	overflow: auto;
	section + section { margin-top: 18px; }
	p { margin: 0 0 4px; padding: 0 10px; color: var(--text-muted); font-size: 12px; }
	button {
		display: flex; align-items: center; gap: 8px; width: 100%; min-height: var(--settings-tab-height); padding: 6px 10px;
		border: 0; border-radius: 8px; background: transparent; color: var(--text-primary); font: inherit; font-size: var(--settings-tab-font); text-align: start; cursor: pointer;
		&:hover { background: var(--surface-muted); }
		&[aria-current='page'] { background: var(--surface-hover); font-weight: 600; }
		&:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
		&:disabled { cursor: default; opacity: .65; }
	}
	.settings-tab-icon { flex-shrink: 0; font-size: var(--settings-tab-icon); color: var(--text-muted); }
	[aria-current='page'] .settings-tab-icon { color: var(--text-primary); }
	.settings-tab-label { flex: 1; min-width: 0; }
	.settings-unsaved { flex-shrink: 0; color: var(--text-muted); font-size: 11px; }
	.settings-tab-chevron { flex-shrink: 0; font-size: 12px; color: var(--text-muted); }
}
.settings-heading {
	display: flex;
	align-items: baseline;
	gap: 12px;
	flex-shrink: 0;
	margin-bottom: 18px;
	h1 {
		margin-bottom: 0;
	}
	.app-version {
		font-size: 13px;
	}
}
.settings-page {
	height: 100%;
	min-height: 0;
	max-width: none;
	padding: 28px 0 0 24px;
	display: flex;
	flex-direction: column;
	overflow: hidden;
	.settings-tabs {
		flex: 1;
		min-height: 0;
		display: flex;
		overflow: hidden;
		min-width: 0;
		:deep(> .el-tabs__header) { display: none !important; }
		:deep(> .el-tabs__content) {
			flex: 1;
			min-width: 0;
			min-height: 0;
			height: 100%;
			overflow-y: auto;
			overflow-x: auto;
			overscroll-behavior: contain;
		}
        :deep(> .el-tabs__content > .el-tab-pane) {
            min-width: 1028px;
            padding: 0 24px 28px;
        }
        :deep(.persona-pane) {
            height: 100%;
            min-height: 0;
            overflow: hidden;
            padding: 0 24px;
		}
        :deep(.settings-module) {
            width: 100%;
            min-width: 980px;
            max-width: 1440px;
            margin: 0 auto;
        }
        :deep(.settings-module > *) {
            width: 100%;
            min-width: 0;
            max-width: none;
            margin-left: 0;
            margin-right: 0;
        }
		:deep(.settings-module > .page > .actions) { flex-wrap: wrap; gap: 8px; }
        :deep(.persona-module) { height: 100%; min-height: 0; overflow: hidden; }
		:deep(.settings-module > .page) {
			padding: 0;
			max-width: none;
			margin: 0;
		}
	}
	@media (max-width: 767px) {
		.settings-heading { align-items: center; padding-top: env(safe-area-inset-top); min-height: 42px; margin-bottom: 8px; border-bottom: 1px solid var(--line); h1 { font-size: 18px; } .el-button { min-width: 32px; padding-inline: 0; } }
		.settings-index {
			--settings-tab-font: 16px;
			--settings-tab-icon: 18px;
			--settings-tab-height: 52px;
			flex: 1; padding: 8px 16px; border: 0;
			button { border-radius: 0; border-bottom: 1px solid var(--line); }
		}
		@media (prefers-reduced-motion: no-preference) {
			.settings-index { animation: settings-panel-in 180ms ease-out; }
			.settings-tabs { animation: settings-panel-in 180ms ease-out; --settings-panel-offset: 8px; }
		}
	}
	@media (max-width: 1100px) {
		padding: 24px 0 0 18px;
	}
}
@keyframes settings-panel-in {
	from { opacity: 0; transform: translateX(var(--settings-panel-offset, -8px)); }
	to { opacity: 1; transform: translateX(0); }
}
</style>
