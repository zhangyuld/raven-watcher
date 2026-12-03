<script setup lang="ts">
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { useMobileBackLayer } from '@/layout/useMobileBack'
import { ref } from 'vue'
const mobile = useMobileLayout()
const editingMobile = ref(false)
const workspace = ref<HTMLElement | null>(null)
useMobileBackLayer(() => { if (!mobile.value || !editingMobile.value || !workspace.value?.getClientRects().length) return false; editingMobile.value = false; return true })
import { computed, onMounted, reactive, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { useSettingsStore } from '@/stores/settings'
import type { PersonaProfile, PersonaSettings } from '@/types/settings'
import PersonaForm from '../PersonaForm.vue'
import PersonaModelBinding from '../PersonaModelBinding.vue'
import PersonaList from './PersonaList.vue'
/** Local editable collection; saving publishes one atomic update. */
interface PersonaWorkspaceState {
	draft: PersonaSettings | null
	selectedId: string
	baseline: string
	loading: boolean
	saving: boolean
	error: string
	result: string
}
/** Participate in the settings page's unsaved-change and navigation protection. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
const preferences = useSettingsStore()
const state = reactive<PersonaWorkspaceState>({ draft: null, selectedId: '', baseline: '', loading: true, saving: false, error: '', result: '' })
const selected = computed(() => state.draft?.personas.find((item) => item.id === state.selectedId))
const dirty = computed(() => !!state.draft && JSON.stringify(state.draft) !== state.baseline)
watch(dirty, (value) => emit('dirty', value), { immediate: true })
watch(
	() => state.saving,
	(value) => emit('busy', value),
	{ immediate: true }
)
/** Restore only saved persona data, preserving the model configuration. */
async function load(): Promise<void> {
	state.loading = true
	state.error = ''
	try {
		await preferences.load()
		const settings = preferences.settings!
		state.draft = { personas: settings.personas.map((item) => ({ ...item })), default_persona_id: settings.default_persona_id }
		state.selectedId = state.draft.default_persona_id
		state.baseline = JSON.stringify(state.draft)
	} catch (error) {
		state.error = String(error)
	} finally {
		state.loading = false
	}
}
/** Add a fresh personality or copy the currently selected style. */
function add(copy = false): void {
	if (!state.draft || state.draft.personas.length >= 50) return
	const profile: PersonaProfile = { assistant_name: '渡鸦', user_name: '你', role: '你是一个优秀的个人助理。', instructions: '使用中文，清晰、准确地回答。', ...(copy ? selected.value : {}), id: crypto.randomUUID(), name: copy ? `${selected.value?.name ?? '人格'} 副本`.slice(0, 80) : '新人格' }
	state.draft.personas.push(profile)
	state.selectedId = profile.id
	state.result = ''
}
/** Confirm deletion; existing conversations will use the saved default afterward. */
async function remove(): Promise<void> {
	if (!state.draft || state.draft.personas.length <= 1 || !selected.value) return
	try {
		await ElMessageBox.confirm(`删除「${selected.value.name}」后，使用它的对话将跟随默认人格；历史回复保留原名称。保存后生效。`, '删除人格', { confirmButtonText: '删除', cancelButtonText: '取消' })
		state.draft.personas = state.draft.personas.filter((item) => item.id !== state.selectedId)
		if (state.draft.default_persona_id === state.selectedId) state.draft.default_persona_id = state.draft.personas[0]!.id
		state.selectedId = state.draft.default_persona_id
	} catch (error) {
		if (error !== 'cancel' && error !== 'close') state.error = String(error)
	}
}
/** Save all validated styles without touching general preferences or active tasks. */
async function save(): Promise<void> {
	if (!state.draft) return
	state.saving = true
	state.error = ''
	state.result = ''
	try {
		await preferences.saveStyles(state.draft)
		state.draft = { personas: preferences.settings!.personas.map((item) => ({ ...item })), default_persona_id: preferences.settings!.default_persona_id }
		state.baseline = JSON.stringify(state.draft)
		state.result = '人格已保存，将用于后续回复。'
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
onMounted(load)
</script>

<template>
	<section ref="workspace" class="personas-workspace" aria-label="人格设置">
		<h2 class="settings-module-title">人格</h2>
		<p class="muted settings-module-description">人格可绑定独立模型或跟随对话模型；专属记忆按人格保存，通用记忆共享。</p>
		<p v-if="state.loading" class="muted">正在读取人格…</p>
		<p v-if="state.error" class="error" role="alert">{{ state.error }}</p>
		<el-button v-if="!state.draft && !state.loading" @click="load">重新加载</el-button>
		<div v-if="state.draft" class="persona-columns">
			<PersonaList v-show="!mobile || !editingMobile" :profiles="state.draft.personas" :selected-id="state.selectedId" :default-id="state.draft.default_persona_id" :disabled="state.saving" :saving="state.saving" :result="state.result" @select="state.selectedId = $event; editingMobile = true" @add="add(); editingMobile = true" @copy="add(true); editingMobile = true" @save="save" />
			<div v-if="selected" v-show="!mobile || editingMobile" class="editor" :data-settings-subpage="mobile && editingMobile ? '' : undefined">
				<el-form class="persona-identity-form" label-position="top">
					<el-form-item label="人格名称">
                        <div class="persona-name-row">
                            <el-input v-model="selected.name" maxlength="80" :disabled="state.saving" />
                            <el-button :disabled="state.saving || selected.id === state.draft.default_persona_id" @click="state.draft.default_persona_id = selected.id">{{ selected.id === state.draft.default_persona_id ? '已是默认' : '设为默认' }}</el-button>
                            <el-button :disabled="state.saving || state.draft.personas.length <= 1" @click="remove">删除</el-button>
                        </div>
                    </el-form-item>
				</el-form>
				<PersonaModelBinding :key="selected.id" :connection-id="selected.connection_id || ''" :model="selected.model || ''" :connections="preferences.settings?.connections ?? []" :disabled="state.saving" @update:connection-id="selected!.connection_id = $event; selected!.model = ''" @update:model="selected!.model = $event" />
                <PersonaForm :model-value="selected" :disabled="state.saving" @update:model-value="Object.assign(selected!, $event)" />
				<div v-if="mobile" class="mobile-persona-actions"><el-button text :disabled="state.saving" @click="editingMobile = false">← 人格列表</el-button><el-button type="primary" :loading="state.saving" @click="save">保存全部人格</el-button></div>
			</div>
		</div>
	</section>
</template>

<style scoped lang="scss">
@use '../../styles/inlineForm' as form;
.persona-identity-form { @include form.inline-form(100px); }
.personas-workspace {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    overflow: hidden;
    > h2, > p, > .el-button { flex-shrink: 0; margin-right: 24px; }
	.persona-columns {
		flex: 1;
		min-height: 0;
		display: grid;
		grid-template-columns: 190px minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr);
		gap: 24px;
	}
	.editor {
		min-width: 0;
        min-height: 0;
        overflow-y: auto;
        overscroll-behavior: contain;
        padding: 0 24px 28px 0;
	}
	.persona-name-row {
		width: 100%;
		display: flex;
		align-items: center;
		gap: 8px;
		.el-input { flex: 1; min-width: 0; }
		:deep(.el-button) {
			margin: 0;
            flex-shrink: 0;
		}
	}
}
@media (max-width: 1000px) {
	.personas-workspace .persona-columns {
		grid-template-columns: 160px minmax(0, 1fr);
        gap: 16px;
	}
}
@media (max-width: 767px) {
    .personas-workspace {
        height: auto;
        overflow: visible;
        .persona-columns { flex: none; height: auto; display: block; }
        .editor { height: auto; max-height: none; overflow: visible; padding: 0 0 24px; overscroll-behavior: auto; }
        :deep(.persona-list) { max-height: none; overflow: visible; padding-right: 0; }
    }
}
</style>
