<script setup lang="ts">
import { ref } from 'vue'
import type { KnowledgeCitation } from '@/types/knowledge'
import SourcePreview from './SourcePreview.vue'
/** Only backend-observed retrieval evidence is clickable. */
defineProps<{ citations: KnowledgeCitation[] }>()
/** Evidence identity selected within the current message. */
const selected = ref('')
</script>
<template>
	<div v-if="citations.length" class="message-citations">
        <div class="muted">参考证据</div>
		<button v-for="citation in citations" :key="citation.id" type="button" @click="selected = citation.id">[{{ citation.label }}] {{ citation.name }} · {{ citation.locator }}</button>
        <SourcePreview :citation-id="selected || undefined" :citation-kind="citations.find(item => item.id === selected)?.kind" @close="selected = ''" />
	</div>
</template>
<style scoped lang="scss">
.message-citations {
	border-top: 1px solid var(--line);
	margin-top: 16px;
	padding-top: 12px;
	font-size: 12px;
	button {
		display: block;
		text-align: left;
		color: var(--el-color-primary);
		border: 0;
		background: transparent;
		cursor: pointer;
		padding: 7px 0;
		overflow-wrap: anywhere;
		font-size: inherit;
	}
}
</style>
