<script setup lang="ts">
import { DEFAULT_WELCOME } from '@/views/settings/defaults'
/** Presentation text in the enclosing unsaved general-settings draft. */
defineProps<{ modelValue: string; disabled: boolean }>()
/** Publish edits without mutating saved preferences. */
defineEmits<{ 'update:modelValue': [text: string] }>()
</script>

<template>
	<section class="general-section">
		<h3>新对话欢迎语</h3>
		<el-input :model-value="modelValue" aria-label="新对话欢迎语" type="textarea" :rows="5" :maxlength="8000" :disabled="disabled" @update:model-value="$emit('update:modelValue', $event)" />
		<div class="welcome-actions">
			<p class="muted">仅在空白新对话展示，不会写入聊天记录或模型提示词。留空可隐藏文字。</p>
			<el-button text type="primary" :disabled="disabled" @click="$emit('update:modelValue', DEFAULT_WELCOME)">恢复默认欢迎语</el-button>
		</div>
	</section>
</template>

<style scoped lang="scss">
.welcome-actions {
	display: flex;
	align-items: flex-start;
	justify-content: space-between;
	gap: 12px;
	p {
		margin-bottom: 0;
	}
}
</style>
