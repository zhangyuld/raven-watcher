<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { ElMessageBox } from 'element-plus'
import { useSettingsStore } from '@/stores/settings'
import { getCredentialStatus, listModels, verifyPreferredConnection } from '@/api/settings'
import type { ConnectionEditorState, ConnectionProfile, ModelGroup, ModelMode } from '@/types/settings'
import ConnectionForm from '@/views/settings/components/ConnectionForm.vue'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { useMobileBackLayer } from '@/layout/useMobileBack'
/** Lock connection actions while global settings are being saved. */
const props = withDefaults(defineProps<{ disabled?: boolean }>(), { disabled: false })
/** Report connection operations so unrelated settings cannot be saved concurrently. */
const emit = defineEmits<{ busy: [value: boolean]; dirty: [value: boolean] }>()
const preferences = useSettingsStore()
const mobile = useMobileLayout()
const editingMobile = ref(false)
const workspace = ref<HTMLElement | null>(null)
const { settings } = storeToRefs(preferences)
const state = reactive<ConnectionEditorState>({ selectedId: '', draft: null, apiKey: '', hasKey: false, saving: false, testing: false, modelsLoading: false, error: '', result: '', verification: null })
const makeDefault = ref(true)
const groups = ref<ModelGroup[]>([])
/** Credential recovery warning stays visible while editing or testing this profile. */
const credentialWarning = ref('')
const profiles = computed(() => settings.value?.connections ?? [])
const saved = computed(() => profiles.value.find((profile) => profile.id === state.selectedId))
const dirty = computed(() => !!state.draft && (!!state.apiKey || JSON.stringify(state.draft) !== JSON.stringify(saved.value)))
const canSave = computed(() => !!state.verification && !state.draft?.image_only)
const busy = computed(() => state.saving || state.testing || state.modelsLoading || props.disabled)
/** Resolve the draft model mode. */
function draftMode(draft: ConnectionProfile): ModelMode {
	return draft.model_mode ?? draft.model_configurations?.[draft.model.trim()]?.mode ?? 'chat_completions'
}

/** Return to the profile list without dropping the current draft. */
function closeEditor(): boolean {
	if (!mobile.value || !editingMobile.value || !workspace.value?.getClientRects().length) return false
	if (!busy.value) editingMobile.value = false
	return true
}
useMobileBackLayer(closeEditor)
watch(dirty, (value) => emit('dirty', value), { immediate: true })
watch(
	() => [state.draft?.id, state.draft?.base_url, state.apiKey],
	() => {
		groups.value = []
	}
)

/** Read a draft's catalog without saving it or exposing its key to other profiles. */
async function fetchModels(): Promise<void> {
	if (!state.draft || busy.value) return
	state.modelsLoading = true
	emit('busy', true)
	state.error = ''
	state.result = ''
	try {
		groups.value = await listModels({ connection: { ...state.draft }, apiKey: state.apiKey || undefined })
		if (!groups.value.length) state.result = '服务未返回模型，可手动输入模型 ID。'
	} catch (error) {
		state.error = `${String(error)}；也可手动输入模型 ID。`
	} finally {
		state.modelsLoading = false
		emit('busy', false)
	}
}

/** Ask before discarding edited connection metadata or an unsaved credential. */
async function canLeave(): Promise<boolean> {
	if (!state.draft || !dirty.value) return true
	try {
		await ElMessageBox.confirm('当前方案有未保存修改，切换后将丢弃这些修改。', '切换连接', { confirmButtonText: '丢弃并切换', cancelButtonText: '继续编辑' })
		return true
	} catch {
		return false
	}
}
/** Load an independent profile draft and only the presence of its saved key. */
async function select(profile: ConnectionProfile, confirm = true): Promise<void> {
	if (confirm && mobile.value && state.draft?.id === profile.id) { editingMobile.value = true; return }
	if (busy.value || (confirm && !(await canLeave()))) return
	if (confirm && mobile.value) editingMobile.value = true
	state.selectedId = profile.id
	state.draft = { ...profile }
	state.apiKey = ''
	state.hasKey = false
	state.error = ''
	state.result = ''
	credentialWarning.value = ''
	state.verification = null

	makeDefault.value = true
	try {
		const status = await getCredentialStatus({ connectionId: profile.id })
		if (state.selectedId === profile.id) {
			state.hasKey = status.has_key
			credentialWarning.value = status.warning
		}
	} catch (error) {
		if (state.selectedId === profile.id) state.error = String(error)
	}
}
/** Start a separate unsaved scheme without changing the active connection. */
async function create(): Promise<void> {
	if (busy.value || !(await canLeave())) return
	if (mobile.value) editingMobile.value = true
	await select({ id: crypto.randomUUID(), name: '新连接', base_url: 'https://api.openai.com/v1', model: '', timeout: 120, model_mode: 'responses' }, false)
}
/** Change the selected model or protocol and test Responses with the current credentials. */
function updateDraft(draft: ConnectionProfile): void {
	const before = state.draft
	const switchedModel = draft.model !== before?.model
	if (switchedModel) {
		draft.model_mode = 'responses'
		makeDefault.value = !saved.value?.model || saved.value.model === draft.model
	}
	state.draft = draft
	if (switchedModel || before?.model_mode !== draft.model_mode || before?.base_url !== draft.base_url || before?.timeout !== draft.timeout) {
		invalidateVerification()
	}
	if (!draft.image_only && (switchedModel || before?.model_mode !== draft.model_mode) && draft.model_mode === 'responses' && draft.model.trim() && (state.hasKey || state.apiKey.trim())) void test()
}
/** Drop the previous validation outcome when request inputs change. */
function invalidateVerification(): void {
	state.verification = null
	state.error = ''
	state.result = ''
}
/** Update the draft key and require a fresh verification before saving. */
function updateKey(value: string): void {
	state.apiKey = value
	invalidateVerification()

}
/** Save just this profile and its optional new credential. */
async function save(): Promise<void> {
	if (!state.draft || busy.value || !canSave.value) return
	state.saving = true
	emit('busy', true)
	state.error = ''
	state.result = ''
	try {
		const draft = state.draft
		const model = draft.model.trim()
		const mode = draftMode(draft)
		const configurations = state.apiKey || draft.base_url !== saved.value?.base_url ? {} : draft.model_configurations
		await preferences.saveProfile({ ...draft, model: makeDefault.value ? model : saved.value?.model || model, model_mode: null,
			model_configurations: !draft.image_only && state.verification ? { ...configurations, [model]: {
				mode, capabilities: state.verification.capabilities,
				context_window_tokens: draft.model_configurations?.[model]?.context_window_tokens ?? null,
			} } : {} }, state.apiKey || undefined)
		state.draft = { ...profiles.value.find((profile) => profile.id === state.selectedId)! }
		state.apiKey = ''
		state.verification = null

		const status = await getCredentialStatus({ connectionId: state.selectedId })
		state.hasKey = status.has_key
		credentialWarning.value = status.warning
		state.result = '连接方案已保存，激活状态保持不变。'
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
		emit('busy', false)
	}
}
/** Test edited metadata and an ephemeral key without mutating saved configuration. */
async function test(): Promise<void> {
	if (!state.draft || busy.value) return
	state.testing = true
	emit('busy', true)
	state.error = ''
	state.result = ''
	state.verification = null
	try {
		const { mode, result } = await verifyPreferredConnection({ connection: { ...state.draft, model: state.draft.model.trim() }, apiKey: state.apiKey || undefined })
		state.draft = { ...state.draft, model_mode: mode }
		state.verification = result
		state.result = mode === 'responses' ? result.message : 'Responses 不受支持，已验证 Chat Completions。'
	} catch (error) {
		state.error = String(error)
	} finally {
		state.testing = false
		emit('busy', false)
	}
}
/** Activate saved metadata only; unsaved edits must be saved first. */
async function activate(): Promise<void> {
	if (busy.value || dirty.value || !saved.value) return
	state.saving = true
	emit('busy', true)
	state.error = ''
	state.result = ''
	try {
		await preferences.activate(state.selectedId)
		state.result = '已激活，将用于后续任务。'
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
		emit('busy', false)
	}
}
/** Remove an inactive saved scheme after a concrete deletion confirmation. */
async function remove(): Promise<void> {
	if (busy.value || !saved.value || state.selectedId === settings.value?.active_connection_id) return
	try {
		await ElMessageBox.confirm(`删除“${saved.value.name}”及其保存的密钥？`, '删除连接方案', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' })
	} catch {
		return
	}
	state.saving = true
	emit('busy', true)
	state.error = ''
	try {
		await preferences.remove(state.selectedId)
		state.draft = null
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
		emit('busy', false)
	}
	const next = profiles.value.find((profile) => profile.id === settings.value?.active_connection_id) ?? profiles.value[0]
	if (!state.draft && next) await select(next, false)
}
onMounted(async () => {
	const initial = profiles.value.find((profile) => profile.id === settings.value?.active_connection_id) ?? profiles.value[0]
	if (initial) await select(initial, false)
})
</script>

<template>
	<section ref="workspace" class="connections-panel" :data-settings-subpage="mobile && editingMobile ? '' : undefined">
		<div v-show="!mobile || !editingMobile" class="heading">
			<h2 class="settings-module-title is-inline">模型设置</h2>
			<el-button type="primary" plain :disabled="busy || profiles.length >= 50" @click="create">＋ 新增连接方案</el-button>
		</div>
		<p v-if="credentialWarning" class="credential-warning error" role="alert">{{ credentialWarning }}</p>
		<div class="connections-layout">
			<aside v-show="!mobile || !editingMobile" aria-label="连接方案列表">
				<button v-for="profile in profiles" :key="profile.id" class="profile" :class="{ selected: profile.id === state.selectedId }" :disabled="busy" @click="select(profile)">
					<strong>{{ profile.name }}</strong>
					<small>{{ profile.image_only ? '旧生图连接（已停用）' : profile.model || '尚未设置模型' }}</small>
					<el-tag v-if="profile.id === settings?.active_connection_id" size="small" type="primary">当前激活</el-tag>
				</button>
				<p v-if="!profiles.length" class="muted">暂无连接方案</p>
			</aside>
			<div v-show="!mobile || editingMobile" class="editor">
				<el-button v-if="mobile" text :disabled="busy" @click="closeEditor">← 连接方案</el-button>
				<ConnectionForm v-if="state.draft" :model-value="state.draft" :api-key="state.apiKey" v-model:make-default="makeDefault"
					:verification="state.verification" :has-key="state.hasKey" :disabled="busy" :saving="state.saving" :testing="state.testing"
					:dirty="dirty" :saved="!!saved" :active="state.selectedId === settings?.active_connection_id" :groups="groups" :models-loading="state.modelsLoading"
					:can-save="canSave"
					@update:model-value="updateDraft" @update:api-key="updateKey" @models="fetchModels" @save="save" @test="test" @activate="activate" @remove="remove" />
				<p v-else class="muted">新增或选择一个连接方案。</p>
				<p v-if="state.error" class="error" role="alert">{{ state.error }}</p>
				<p v-if="state.result" role="status">{{ state.result }}</p>
			</div>
		</div>
		<p class="muted">测试连接会发起少量模型调用；当前运行的任务继续使用启动时的连接快照。</p>
	</section>
</template>

<style scoped lang="scss">
.connections-panel {
	.heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		margin-bottom: 16px;
		h2 {
			margin: 0;
		}
	}
	.connections-layout {
		display: grid;
		grid-template-columns: minmax(170px, 235px) minmax(0, 1fr);
		gap: 24px;
		aside {
			display: flex;
			flex-direction: column;
			gap: 8px;
			max-height: 65vh;
			overflow: auto;
			border-inline-end: 1px solid var(--line);
			padding-inline-end: 12px;
		}
	}
	.profile {
		display: flex;
		flex-direction: column;
		gap: 6px;
		min-width: 130px;
		width: 100%;
		cursor: pointer;
		text-align: left;
		border: 1px solid var(--line);
		background: var(--surface);
		border-radius: 6px;
		padding: 10px;
		color: inherit;
		overflow-wrap: anywhere;
		&.selected {
			background: var(--el-color-primary-light-9);
			border-color: var(--el-color-primary);
			color: var(--el-color-primary);
		}
		small {
			color: var(--text-muted);
		}
		.el-tag {
			align-self: flex-start;
		}
	}
	.editor {
		flex: 1;
		min-width: 0;
	}
	@media (max-width: 767px) {
		.connections-layout { display: block; aside { max-height: none; border: 0; padding: 0; } }
	}
}
</style>
