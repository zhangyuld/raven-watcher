<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { listModels, responsesUnsupported, testConnection } from '@/api/settings'
import { verifyResponses } from '@/api/chat/modelMode'
import type { ConnectionProfile, ModelGroup, ModelMode } from '@/types/settings'
import type { ModelSelection } from '@/types/chat'
import ModelSelect from '@/components/model/ModelSelect.vue'
/** Saved profiles, conversation override and compact trigger display for desktop shells. */
const props = defineProps<{ profiles: ConnectionProfile[]; activeId: string; selection: ModelSelection; disabled: boolean; compactModelName?: boolean }>()
/** Save a choice for subsequent turns without changing global configuration. */
const emit = defineEmits<{ change: [selection: ModelSelection, feedback: string]; notice: [text: string] }>()
/** Catalog and local model selector lifecycle. */
interface SelectorState {
	connectionId: string
	model: string
	groups: ModelGroup[]
	loading: boolean
	error: string
	mode: ModelMode
	validating: boolean
	modeNotice: string
	modeError: string
}
const state = reactive<SelectorState>({ connectionId: '', model: '', groups: [], loading: false, error: '', mode: 'chat_completions', validating: false, modeNotice: '', modeError: '' })
const open = ref(false)
const chatProfiles = computed(() => props.profiles.filter(item => !item.image_only))
const profile = computed(() => chatProfiles.value.find((item) => item.id === state.connectionId))
const savedProfile = computed(() => chatProfiles.value.find(item => item.id === (props.selection.connection_id || props.activeId)))
const label = computed(() => props.selection.model || savedProfile.value?.model || '选择模型')
const displayLabel = computed(() => props.compactModelName ? label.value.split('/').filter(Boolean).at(-1) || label.value : label.value)
const options = computed(() => {
	const fallback = profile.value?.model
	if (!fallback || state.groups.some(group => group.models.some(model => model.id === fallback))) return state.groups
	return [{ label: '方案默认模型', models: [{ id: fallback }] }, ...state.groups]
})
let generation = 0
let validation = 0
/** Read the saved profile catalog, ignoring responses from an earlier selected endpoint. */
async function fetchModels(): Promise<void> {
	const current = profile.value
	const ticket = ++generation
	state.groups = []
	state.error = ''
	if (!current) {
		state.loading = false
		return
	}
	state.loading = true
	try {
		const groups = await listModels({ connection: { ...current } })
		if (ticket === generation) {
			state.groups = groups
			if (!groups.length) state.error = '模型列表为空，可手动输入 ID。'
		}
	} catch {
		if (ticket === generation) state.error = '模型列表获取失败，可刷新或手动输入 ID。'
	} finally {
		if (ticket === generation) {
			state.loading = false
			if (state.error) emit('notice', state.error)
		}
	}
}
/** Publish a complete model choice rather than persisting an empty intermediate state. */
function publish(): void {
	if (!profile.value || !state.model.trim() || state.validating || state.modeError || !state.modeNotice) return
	emit('change', { connection_id: state.connectionId, model: state.model.trim(), model_mode: state.mode }, state.modeNotice)
	open.value = false
}
/** Verify Responses first and allow Chat Completions only after an explicit protocol rejection. */
async function validateMode(refresh = true): Promise<void> {
	const ticket = ++validation
	const current = profile.value
	const model = state.model.trim()
	state.modeNotice = ''
	state.modeError = ''
	state.validating = !!current && !!model
	if (!current || !model) return
	try {
		let mode: ModelMode = 'responses'
		try {
			await verifyResponses({ connection: current, model, refresh })
		} catch (error) {
			if (ticket !== validation || !responsesUnsupported(error)) throw error
			mode = 'chat_completions'
			await testConnection({ connection: { ...current, model, model_mode: mode } })
		}
		if (ticket !== validation) return
		state.mode = mode
		state.modeNotice = mode === 'responses' ? '当前模式：Responses' :
			'Responses 不受支持，已切换到 Chat Completions'
	} catch (error) {
		if (ticket === validation) state.modeError = String(error)
	} finally {
		if (ticket === validation) state.validating = false
	}
}
/** Stage a model and validate its preferred protocol. */
function selectModel(model: string): void {
	state.model = model
	void validateMode()
}
/** Stage the connection with its saved default, without committing the change. */
function selectConnection(id: string): void {
	if (id === state.connectionId) return
	state.connectionId = id
	selectModel(profile.value?.model ?? '')
}
/** Restore the committed selection when reopening after dismissing an unfinished choice. */
function resetSelection(): void {
	state.connectionId = props.selection.connection_id || props.activeId
	state.model = props.selection.model || savedProfile.value?.model || ''
	state.mode = props.selection.model_mode ?? savedProfile.value?.model_configurations?.[state.model]?.mode ?? 'responses'
	if (open.value) void validateMode(false)
}
watch(
	() => [props.selection.connection_id, props.selection.model, props.selection.model_mode, props.activeId, props.profiles],
	resetSelection,
	{ immediate: true }
)
watch(() => [state.connectionId, profile.value?.base_url], fetchModels, { immediate: true })
</script>

<template>
	<div class="model-selector">
		<el-popover v-model:visible="open" placement="top-end" trigger="click" :width="320" popper-class="chat-model-popover" @before-enter="resetSelection">
			<template #reference>
				<el-button class="model-trigger" text :title="label" :disabled="disabled" aria-label="切换对话模型">
					<span>{{ displayLabel }}</span>
				</el-button>
			</template>
			<div class="model-options" aria-label="对话模型选择">
				<label class="field-label">连接方案</label>
				<el-select :model-value="state.connectionId" :teleported="false" placeholder="选择连接方案" aria-label="对话连接方案" :disabled="disabled" @update:model-value="selectConnection"><el-option v-for="item in chatProfiles" :key="item.id" :label="item.name" :value="item.id" /></el-select>
				<label class="field-label">模型名称</label>
				<ModelSelect :model-value="state.model" :groups="options" :teleported="false" :loading="state.loading" :disabled="disabled || !profile" @update:model-value="selectModel" />
				<span v-if="state.validating" class="muted" role="status">正在验证 Responses 能力…</span>
				<span v-if="state.modeError" class="muted" role="alert">{{ state.modeError }}</span>
				<div class="model-actions">
					<el-button text type="primary" :loading="state.loading" :disabled="disabled || !profile" aria-label="刷新对话模型列表" @click="fetchModels">刷新模型列表</el-button>
					<el-button type="primary" size="small" :disabled="disabled || !profile || !state.model.trim() || state.validating || !!state.modeError || !state.modeNotice" @click="publish">使用此模型</el-button>
				</div>
			</div>
		</el-popover>
	</div>
</template>

<style scoped lang="scss">
.model-selector {
	display: flex;
	align-items: center;
	min-width: 0;
	max-width: 220px;
	flex: 0 1 auto;
	.model-trigger {
		max-width: 100%;
		margin: 0;
		height: 26px;
		padding: 4px;
		font-size: 12px;
		line-height: 18px;
		:deep(> span) {
			min-width: 0;
			display: flex;
			gap: 4px;
		}
		span:first-child {
			min-width: 0;
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}
	}
}
@container (max-width: 600px) {
	.model-selector { max-width: 160px; }
}
.model-options {
	display: flex;
	flex-direction: column;
	align-items: stretch;
	gap: 10px;
	.field-label {
		color: var(--text-muted);
		font-size: 12px;
	}
	.el-select {
		width: 100%;
	}
	.model-actions {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		align-items: center;
		gap: 8px;
		.el-button { margin: 0; }
	}
	.muted {
		font-size: 12px;
		line-height: 1.6;
	}
}
</style>
