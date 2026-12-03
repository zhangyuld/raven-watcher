<script setup lang="ts">
import { useAccountStore } from '@/stores/account'
import RemoteAccessSettings from './RemoteAccessSettings.vue'
import SiteBackupSettings from './SiteBackupSettings.vue'
import { webClient } from '@/api/desktop/browser'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useSettingsStore } from '@/stores/settings'
import type { AppTheme, GlobalSettings, SettingsPageState } from '@/types/settings'
import WelcomeForm from '@/views/settings/components/WelcomeForm.vue'
import DiscussionSettingsForm from './DiscussionSettingsForm.vue'
import { MULTI_PERSONA_DISCUSSION_ENABLED } from '@/config/features'
const preferences = useSettingsStore()
const account = useAccountStore()
/** Automatic command approvals apply to the local administrator's tasks. */
const canManageAutomaticApproval = computed(() => !webClient && !!account.state.account?.admin)
/** Unsaved global preferences are local to this tab. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
const draft = ref<GlobalSettings | null>(null)
const baseline = ref('')
const dirty = computed(() => !!draft.value && JSON.stringify(draft.value) !== baseline.value)
watch(
	() => dirty.value,
	(value) => emit('dirty', value),
	{ immediate: true }
)
const state = reactive<SettingsPageState>({ loading: true, saving: false, error: '', result: '' })
const backupBusy = ref(false)
watch(
	() => state.saving || backupBusy.value,
	(value) => emit('busy', value),
	{ immediate: true }
)
/** Restore a local copy of the saved global preferences. */
async function load(): Promise<void> {
	state.loading = true
	state.error = ''
	try {
		if (!preferences.settings) await preferences.load()
		const saved = preferences.settings
		draft.value = saved ? structuredClone({
			normalize_input: saved.normalize_input, cross_session_memory_enabled: saved.cross_session_memory_enabled ?? true,
			...(canManageAutomaticApproval.value ? { auto_approve_safe_operations: saved.auto_approve_safe_operations ?? false } : {}),
			tools_enabled: saved.tools_enabled, welcome_message: saved.welcome_message, general_prompt: saved.general_prompt ?? '',
			discussion: { ...saved.discussion },
		}) : null
		baseline.value = JSON.stringify(draft.value)
	} catch (error) {
		state.error = String(error)
	} finally {
		state.loading = false
	}
}
/** Persist general capabilities and welcome text without replacing personality profiles. */
async function save(): Promise<void> {
	if (!draft.value) return
	state.saving = true
	state.error = ''
	state.result = ''
	try {
		await preferences.save(draft.value)
		baseline.value = JSON.stringify(draft.value)
		state.result = '全局设置已保存，将用于后续任务。'
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Save and preview only the theme; other local drafts remain unsaved. */
async function changeTheme(value: AppTheme): Promise<void> {
	state.saving = true
	state.error = ''
	try {
		await preferences.changeTheme(value)
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
onMounted(load)
</script>

<template>
	<section class="general-settings" aria-label="通用设置">
		<h2 class="settings-module-title">通用设置</h2>
		<p v-if="state.loading" class="muted">正在读取通用设置…</p>
		<p v-if="state.error" class="error">{{ state.error }}</p>
		<el-button v-if="!draft && !state.loading" @click="load">重新加载</el-button>
		<div v-if="draft">
			<section class="general-section">
				<div class="appearance-row">
					<h3>外观</h3>
					<el-radio-group :model-value="preferences.settings?.theme ?? 'light'" :disabled="state.saving" aria-label="主题配色" @change="changeTheme($event as AppTheme)">
						<el-radio-button value="light">浅色</el-radio-button>
						<el-radio-button value="dark">深色</el-radio-button>
					</el-radio-group>
				</div>
			</section>
			<WelcomeForm v-model="draft.welcome_message" :disabled="state.saving" />
			<section class="general-section">
				<h3>通用提示词</h3>
				<el-input v-model="draft.general_prompt" type="textarea" :rows="4" maxlength="8000"
					aria-label="通用提示词" placeholder="例如：表达流畅，避免机械复述" :disabled="state.saving" />
				<p class="muted">保存到当前账号，下一轮对话生效。人格的明确要求优先，留空时停用。</p>
			</section>
			<section class="general-section">
				<h3>输入和输出</h3>
				<div class="option">
					<el-switch v-model="draft.normalize_input" :disabled="state.saving" />
					基础输入整理：清除异常控制字符，保留代码缩进
				</div>
				<div class="option">
					<el-switch v-model="draft.tools_enabled" :disabled="state.saving" />
					启用工具调用（模型需支持 function calling）
				</div>
				<template v-if="canManageAutomaticApproval">
					<div class="option">
						<el-switch v-model="draft.auto_approve_safe_operations" :disabled="state.saving" aria-label="帮我审批" />
						帮我审批
					</div>
					<p class="muted">自动放行可核验的常规操作，无需确认或通知。敏感操作和无法核验的命令仍需审批。</p>
				</template>
				<div class="option">
					<el-switch v-model="draft.cross_session_memory_enabled" :disabled="state.saving" aria-label="跨会话记忆" />
					跨会话记忆
				</div>
				<p class="muted">关闭后，后续消息停止读取和提取跨会话记忆与知识图谱，已保存的记忆和聊天记录会保留。</p>
				<p class="muted">首期使用规则整理和上下文预算控制；模型语义改写后续接入。</p>
			</section>
			<DiscussionSettingsForm v-if="MULTI_PERSONA_DISCUSSION_ENABLED && draft.discussion" v-model="draft.discussion" :connections="preferences.settings?.connections ?? []" :disabled="state.saving" />
			<p v-if="state.result" role="status">{{ state.result }}</p>
			<div class="actions"><el-button type="primary" :loading="state.saving" @click="save">保存全局设置</el-button></div>
		</div>
		<RemoteAccessSettings v-if="!webClient && useAccountStore().state.account?.admin" />
		<SiteBackupSettings v-if="!webClient && useAccountStore().state.account?.admin" @busy="backupBusy = $event" />
	</section>
</template>

<style scoped lang="scss">
.appearance-row {
	display: flex;
	align-items: center;
	flex-wrap: wrap;
	gap: 8px 16px;
	h3 { flex: 0 1 112px; margin: 0; }
}
.option {
	display: flex;
	align-items: center;
	gap: 12px;
	margin-bottom: 16px;
	font-size: 14px;
}
.general-settings {
	:deep(.general-section) {
		border-top: 1px solid var(--line);
		padding-block: 16px;
		h3 { font-size: 16px; font-weight: 600; line-height: 1.4; }
		> h3 { margin: 0 0 8px; }
		> .muted { margin: 8px 0 0; }
	}
	.actions { margin: 0 0 24px; }
}
</style>
