<script setup lang="ts">
import { ref, watch } from 'vue'
import { getPreview } from '@/api/knowledge'
import { getCognitionPreview } from '@/api/cognition'
import type { KnowledgePreview } from '@/types/knowledge'
/** Exactly one source/citation identity opens an authenticated plain-text preview. */
const props = defineProps<{ documentId?: string; citationId?: string; citationKind?: 'knowledge' | 'memory' | 'graph' }>()
/** The host clears its selected identity when the preview closes. */
const emit = defineEmits<{ close: [] }>()
const preview = ref<KnowledgePreview | null>(null),
	loading = ref(false),
	error = ref('')
let generation = 0
/** Ignore stale requests when the user switches between evidence records. */
async function load(offset = 0): Promise<void> {
	const current = ++generation
	loading.value = true
	error.value = ''
	try {
        const value = props.citationId && props.citationKind && props.citationKind !== 'knowledge' ? await getCognitionPreview(props.citationId) : await getPreview({ documentId: props.documentId, citationId: props.citationId, offset })
		if (current === generation) preview.value = value
	} catch (reason) {
		if (current === generation) error.value = String(reason)
	} finally {
		if (current === generation) loading.value = false
	}
}
watch(
	() => [props.documentId, props.citationId],
	() => {
		preview.value = null
		if (props.documentId || props.citationId) void load()
		else {
			generation++
			loading.value = false
		}
	},
	{ immediate: true }
)
</script>
<template>
	<el-drawer :model-value="!!(documentId || citationId)" :title="preview?.name || '原文预览'" size="min(680px, 90vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false" @update:model-value="!$event && emit('close')">
		<p v-if="loading" class="muted">正在读取原文…</p>
		<div v-if="error" class="error">
			{{ error }}
			<el-button text @click="load()">重试</el-button>
		</div>
		<p v-if="preview && !preview.available && !loading" class="muted">来源已删除或尚未成功入库，当前引用不可用。</p>
		<section v-for="(section, index) in preview?.sections || []" :key="index" class="source-section">
			<h3>{{ section.locator }}</h3>
			<pre>{{ section.text }}</pre>
		</section>
		<div v-if="preview && !citationId && preview.total > 10" class="pagination">
			<el-button :disabled="loading || !preview.offset" @click="load(Math.max(0, preview!.offset - 10))">上一页</el-button>
			<span>{{ preview.offset + 1 }}–{{ Math.min(preview.offset + 10, preview.total) }} / {{ preview.total }}</span>
			<el-button :disabled="loading || preview.offset + 10 >= preview.total" @click="load(preview!.offset + 10)">下一页</el-button>
		</div>
		<template #footer>
			<div class="management-drawer-footer"><el-button @click="emit('close')">关闭</el-button></div>
		</template>
	</el-drawer>
</template>
<style scoped lang="scss">
.source-section {
	margin-bottom: 24px;
	h3 {
		font-size: 12px;
		color: var(--text-muted);
	}
	pre {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		line-height: 1.8;
		font-family: inherit;
		user-select: text;
	}
}
.pagination {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	font-size: 12px;
}
</style>
