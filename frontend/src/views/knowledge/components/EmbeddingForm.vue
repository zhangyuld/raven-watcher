<script setup lang="ts">
import type { EmbeddingSettings } from '@/types/knowledge'
import type { ConnectionProfile, ModelGroup } from '@/types/settings'
/** Module-owned draft and saved model connections; no credential passes through this form. */
defineProps<{ draft: EmbeddingSettings; profiles: ConnectionProfile[]; groups: ModelGroup[]; busy: boolean }>()
/** Replace an immutable draft or request a provider action. */
const emit = defineEmits<{ change: [value: Partial<EmbeddingSettings>]; test: []; save: []; models: [] }>()
</script>
<template>
	<section class="embedding-form">
		<h2>Embedding 配置</h2>
		<p class="muted">资料保存在本机。建立索引和检索时，会将资料片段或查询词发送到所选服务。聊天模型与向量模型分别配置。</p>
		<el-form label-position="top" :disabled="busy">
			<div class="fields">
				<el-form-item label="连接方案">
					<el-select :model-value="draft.connection_id" placeholder="选择已保存连接" @update:model-value="emit('change', { connection_id: $event })"><el-option v-for="profile in profiles" :key="profile.id" :label="profile.name" :value="profile.id" /></el-select>
				</el-form-item>
				<el-form-item label="向量模型">
					<el-select :model-value="draft.model" filterable allow-create default-first-option placeholder="选择或输入 Embedding 模型 ID" @update:model-value="emit('change', { model: $event })">
						<el-option-group v-for="group in groups" :key="group.label" :label="group.label"><el-option v-for="model in group.models" :key="model.id" :value="model.id" :label="model.id" /></el-option-group>
					</el-select>
				</el-form-item>
			</div>
			<el-checkbox :model-value="draft.consent" @update:model-value="emit('change', { consent: !!$event })">允许将资料片段与查询词发送到上述 Embedding 服务</el-checkbox>
			<div class="actions">
				<el-button @click="emit('models')">获取模型</el-button>
				<el-button :disabled="!draft.consent || !draft.model.trim() || !draft.connection_id" @click="emit('test')">测试连接</el-button>
				<el-button type="primary" :disabled="!draft.model.trim() || !draft.connection_id" @click="emit('save')">保存向量配置</el-button>
				<span v-if="draft.dimension" class="muted">已保存维度 {{ draft.dimension }}</span>
			</div>
		</el-form>
		<p class="muted">更换地址、模型或维度后需重建索引。模型列表不代表该模型支持 Embedding，请先测试。</p>
	</section>
</template>
<style scoped lang="scss">
.embedding-form {
	border-bottom: 1px solid var(--line);
	padding-bottom: 20px;
	margin-bottom: 24px;
	.fields {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 16px;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		margin-top: 16px;
		.el-button {
			margin: 0;
		}
	}
	.muted {
		font-size: 12px;
		line-height: 1.7;
	}
	.el-checkbox {
		white-space: normal;
		height: auto;
	}
}
</style>
