<script setup lang="ts">
import type { Persona } from '@/types/settings'
/** Editable global persona draft. */
const props = defineProps<{ modelValue: Persona; disabled: boolean }>()
/** Publish an updated persona without changing saved settings in place. */
const emit = defineEmits<{ 'update:modelValue': [value: Persona] }>()
/** Update one persona preference. */
function update(key: keyof Persona, value: string): void {
	emit('update:modelValue', { ...props.modelValue, [key]: value })
}
</script>

<template>
	<section class="panel">
		<h2>回复风格</h2>
		<el-form label-position="top" :disabled="disabled">
			<el-form-item label="助手名称"><el-input :model-value="modelValue.assistant_name" maxlength="80" @update:model-value="update('assistant_name', $event)" /></el-form-item>
			<el-form-item label="对你的称呼"><el-input :model-value="modelValue.user_name" maxlength="80" @update:model-value="update('user_name', $event)" /></el-form-item>
			<el-form-item label="角色定位"><el-input :model-value="modelValue.role" type="textarea" :rows="8" maxlength="8000" placeholder="你是一个优秀的 Vue 开发工程师…" @update:model-value="update('role', $event)" /></el-form-item>
			<el-form-item label="补充偏好"><el-input :model-value="modelValue.instructions" type="textarea" :rows="8" maxlength="8000" @update:model-value="update('instructions', $event)" /></el-form-item>
		</el-form>
		<p class="muted">保存后应用于后续任务；正在运行的任务使用创建时的配置。</p>
	</section>
</template>
