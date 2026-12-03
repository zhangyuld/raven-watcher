<script setup lang="ts">
import { ref } from 'vue'
import type { KnowledgeDocument } from '@/types/knowledge'
/** Files in the active collection; task state is displayed separately. */
defineProps<{ documents: KnowledgeDocument[]; busy: boolean; highlightedId?: string }>()
/** File actions target explicit document IDs rather than ambient filesystem paths. */
const emit = defineEmits<{ upload: [files: File[], documentId?: string]; preview: [id: string]; rebuild: [id: string]; remove: [id: string] }>()
const input = ref<HTMLInputElement>(),
	updateId = ref('')
/** Reuse one native picker for new imports and explicit source updates. */
function pick(identity = ''): void {
	updateId.value = identity
	input.value?.click()
}
/** Reset the native field so selecting the same corrected file triggers change again. */
function filesChanged(event: Event): void {
	const target = event.target as HTMLInputElement
	if (target.files?.length) emit('upload', Array.from(target.files), updateId.value || undefined)
	target.value = ''
}
</script>
<template>
	<section class="document-list">
		<div class="heading">
			<h2>资料</h2>
			<el-button type="primary" :disabled="busy" @click="pick()">导入资料</el-button>
		</div>
		<p class="muted">MD、TXT、PDF、DOCX、XLSX、XLS、CSV、TSV，单文件 ≤ 20 MB，正文 ≤ 200 万字符。扫描 PDF 暂不支持 OCR。</p>
		<input ref="input" hidden type="file" :multiple="!updateId" accept=".md,.markdown,.txt,.pdf,.docx,.xlsx,.xls,.csv,.tsv" @change="filesChanged" />
		<el-empty v-if="!documents.length" description="暂无资料，导入后即可建立检索索引" :image-size="64" />
		<div v-for="document in documents" :key="document.id" class="document-row" :class="{ highlighted: highlightedId === document.id }" :data-document-id="document.id" tabindex="-1">
			<div class="summary">
				<strong>{{ document.name }}</strong>
				<span class="muted">{{ document.source_missing ? '源文件已移除，不参与检索；历史来源保留' : document.needs_rebuild ? '向量配置已变化，需重建' : document.active_version ? `${document.chunk_count} 个片段 · 可检索` : '等待入库或配置 Embedding，请查看索引任务' }}</span>
			</div>
			<div class="actions">
				<el-button text :disabled="busy || !document.active_version" @click="emit('preview', document.id)">原文</el-button>
				<el-button text :disabled="busy" @click="pick(document.id)">更新</el-button>
				<el-button text :disabled="busy || !document.active_version || !!document.source_missing" @click="emit('rebuild', document.id)">重建</el-button>
				<el-button text :disabled="busy" @click="emit('remove', document.id)">删除</el-button>
			</div>
		</div>
	</section>
</template>
<style scoped lang="scss">
.document-list {
	.heading {
		display: flex;
		justify-content: space-between;
		align-items: center;
	}
	.muted {
		font-size: 12px;
	}
	.document-row {
        &.highlighted { background: var(--el-color-primary-light-9); outline: 1px solid var(--el-color-primary-light-5); border-radius: 6px; }
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		padding: 14px 0;
		border-bottom: 1px solid var(--line);
		.summary {
			display: flex;
			flex-direction: column;
			gap: 7px;
			min-width: 0;
			strong {
				font-size: 13px;
				overflow-wrap: anywhere;
			}
		}
		.actions {
			display: flex;
			flex-shrink: 0;
			.el-button {
				margin: 0;
				padding: 6px;
			}
		}
	}
}
</style>
