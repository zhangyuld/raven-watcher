<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import type { ToolDraft } from '@/types/tools'
/** Candidate save progress controlled by the containing feature. */
defineProps<{ saving: boolean }>()
/** Validated local editor output to persist as a disabled candidate. */
const emit = defineEmits<{ save: [draft: ToolDraft]; dirty: [value: boolean] }>()
/** Candidate editor state; source is never executed by this form. */
interface EditorState {
	name: string
	description: string
	code: string
	schema: string
}
const state = reactive<EditorState>({ name: '', description: '', code: 'def main(params):\n    """Return a reusable tool result."""\n    return {"message": params.get("message", "Hello")}\n', schema: '{\n  "type": "object",\n  "properties": {"message": {"type": "string"}},\n  "additionalProperties": false\n}' })
const error = ref('')
const baseline = ref(JSON.stringify(state))
const dirty = computed(() => JSON.stringify(state) !== baseline.value)
watch(dirty, (value) => emit('dirty', value), { immediate: true })
/** Retain saved source while starting a new unsaved-change baseline. */
function markSaved(): void {
	baseline.value = JSON.stringify(state)
}
defineExpose({ markSaved })
/** Parse the parameter schema before emitting a candidate. */
function submit(): void {
	error.value = ''
	try {
		emit('save', { name: state.name, description: state.description, code: state.code, parameters: JSON.parse(state.schema) as Record<string, unknown> })
	} catch {
		error.value = '参数 Schema 必须是有效 JSON'
	}
}
</script>

<template>
	<section class="panel">
		<h2>定制 Python 工具</h2>
		<el-form label-position="top" :disabled="saving">
			<el-form-item label="工具标识（小写字母、数字、下划线，至少两位）"><el-input v-model="state.name" /></el-form-item>
			<el-form-item label="用途"><el-input v-model="state.description" /></el-form-item>
			<el-form-item label="Python 源码（标准库，同步 main(params) 返回可序列化结果）"><el-input v-model="state.code" type="textarea" :rows="7" /></el-form-item>
			<el-form-item label="参数 JSON Schema"><el-input v-model="state.schema" type="textarea" :rows="6" /></el-form-item>
		</el-form>
		<p v-if="error" class="error">{{ error }}</p>
		<el-button :loading="saving" :disabled="!state.name || !state.description" @click="submit">校验并保存候选</el-button>
	</section>
</template>
