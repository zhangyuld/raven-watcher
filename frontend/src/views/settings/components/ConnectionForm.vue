<script setup lang="ts">
import { computed } from 'vue'
import type { ConnectionProfile, ModelGroup, ModelVerification } from '@/types/settings'
import ModelSelect from '@/components/model/ModelSelect.vue'
/** Editable connection draft; updates are emitted as new values. */
const props = defineProps<{ modelValue: ConnectionProfile; apiKey: string; hasKey: boolean; disabled: boolean; saving: boolean; testing: boolean; dirty: boolean; saved: boolean; active: boolean; groups: ModelGroup[]; modelsLoading: boolean; makeDefault: boolean; verification: ModelVerification | null; canSave: boolean }>()
/** Form updates keep saved configuration and transient credentials separate. */
const emit = defineEmits<{ 'update:modelValue': [value: ConnectionProfile]; 'update:apiKey': [value: string]; 'update:makeDefault': [value: boolean]; save: []; test: []; activate: []; remove: []; models: [] }>()
const mode = computed(() => props.modelValue.model_mode ?? props.modelValue.model_configurations?.[props.modelValue.model]?.mode ?? 'chat_completions')
/** Update one connection field without mutating the parent's props. */
function update<K extends keyof ConnectionProfile>(key: K, value: ConnectionProfile[K]): void {
	emit('update:modelValue', { ...props.modelValue, [key]: value })
}
/** Save the context window against the selected model and retain its verified metadata. */
function updateContextWindow(value: number | undefined): void {
	const model = props.modelValue.model.trim()
	if (!model) return
	const configurations = props.modelValue.model_configurations
	update('model_configurations', {
		...configurations,
		[model]: { mode: mode.value, capabilities: [], ...configurations?.[model], context_window_tokens: value ?? null },
	})
}
</script>

<template>
	<div class="connection-form">
		<h3>
			{{ modelValue.name }}
			<el-tag v-if="active" size="small" type="primary">当前激活</el-tag>
			<el-tag v-else-if="!saved" size="small" type="info">未保存</el-tag>
		</h3>
		<el-form v-if="!modelValue.image_only" class="connection-fields" label-position="top" :disabled="disabled">
			<el-form-item label="连接名称"><el-input :model-value="modelValue.name" maxlength="80" placeholder="例如：日常助理、开发模型" @update:model-value="update('name', $event)" /></el-form-item>
			<el-form-item label="Base URL">
				<el-input :model-value="modelValue.base_url" placeholder="https://api.example.com/v1" @update:model-value="update('base_url', $event)" />
				<div class="muted">填写 API 根地址，例如以 /v1 结尾。</div>
			</el-form-item>
			<el-form-item label="API Key"><el-input :model-value="apiKey" type="password" show-password autocomplete="off" :placeholder="hasKey ? '已安全保存；留空沿用当前密钥' : '填写模型服务密钥'" @update:model-value="emit('update:apiKey', $event)" /></el-form-item>
			<el-form-item label="模型">
				<div class="model-field">
					<ModelSelect :model-value="modelValue.model" :groups="groups" :loading="modelsLoading" :disabled="disabled" @update:model-value="update('model', $event)" />
					<el-button type="primary" plain :loading="modelsLoading" :disabled="disabled && !modelsLoading" @click="emit('models')">获取模型</el-button>
				</div>
				<span class="muted">按模型名称前缀分组，可搜索或输入模型 ID 后按 Enter。</span>
				<el-checkbox :model-value="makeDefault" @update:model-value="emit('update:makeDefault', $event === true)">设为方案默认模型</el-checkbox>
			</el-form-item>
			<el-form-item label="模型模式">
				<span>{{ mode === 'responses' ? 'Responses' : 'Chat Completions（兜底）' }}</span>
			</el-form-item>
			<el-form-item label="上下文窗口（Token）">
				<el-input-number :model-value="modelValue.model_configurations?.[modelValue.model.trim()]?.context_window_tokens ?? undefined"
					:min="1024" :precision="0" :disabled="disabled || !modelValue.model.trim()" placeholder="留空使用默认预算" @update:model-value="updateContextWindow" />
			</el-form-item>
			<el-form-item label="响应超时（秒）"><el-input-number :model-value="modelValue.timeout" :min="5" :max="600" @update:model-value="update('timeout', $event ?? 120)" /></el-form-item>
		</el-form>
		<p class="muted">测试不保存、不激活；留空密钥仅沿用此方案的已存密钥。保存后可激活；删除当前方案前需先激活其他连接。</p>
		<div class="actions">
			<el-button v-if="!modelValue.image_only" :loading="testing" :disabled="(disabled && !testing) || !modelValue.model.trim() || (!hasKey && !apiKey.trim())" @click="emit('test')">验证聊天连接</el-button>
			<el-button type="primary" :loading="saving" :disabled="(disabled && !saving) || !canSave" @click="emit('save')">保存连接</el-button>
			<el-button v-if="saved && !active && !modelValue.image_only" :disabled="disabled || dirty || !hasKey || !modelValue.model.trim()" @click="emit('activate')">激活此方案</el-button>
			<el-button v-if="saved" type="danger" plain :disabled="disabled || active" @click="emit('remove')">删除方案</el-button>
		</div>
	</div>
</template>

<style scoped lang="scss">
@use '../styles/inlineForm' as form;
.connection-fields { @include form.inline-form; }
@media (max-width: 767px) { .connection-form .model-field { flex-wrap: wrap; .el-select { flex: 1 1 180px; } .el-button { margin: 0; } } }
.connection-form {
	min-width: 0;
	flex: 1;
	h3 {
		margin: 0 0 20px;
		font-size: 16px;
	}
	.actions {
		flex-wrap: wrap;
		position: sticky;
		bottom: 0;
		z-index: 2;
		padding: 10px 0 max(10px, env(safe-area-inset-bottom));
		background: var(--surface);
	}
	.model-field {
		display: flex;
		gap: 8px;
		width: 100%;
		.el-select {
			flex: 1;
			min-width: 0;
		}
	}
}
</style>
