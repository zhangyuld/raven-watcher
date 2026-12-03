<script setup lang="ts">
import type { EvidenceSource } from '@/types/cognition'
/** Original supporting text is displayed as text, never executable Markdown or HTML. */
defineProps<{ sources: EvidenceSource[]; expanded?: boolean; sticky?: boolean }>()
</script>
<template>
	<details class="evidence" :class="{ 'sticky-heading': sticky }" :open="expanded">
		<summary>来源证据（{{ sources.length }}）</summary>
		<section v-for="source in sources" :key="source.id">
			<strong>{{ source.title }}</strong>
			<span class="muted">· {{ source.kind }} · {{ source.locator }}</span>
			<pre>{{ source.text }}</pre>
		</section>
	</details>
</template>
<style scoped lang="scss">
.evidence {
	margin: 12px 0;
	font-size: 12px;
	summary {
		cursor: pointer;
		color: var(--el-color-primary);
	}
	section {
		padding: 12px 0;
	}
	pre {
		max-height: 240px;
		overflow: auto;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		font-family: inherit;
		user-select: text;
	}
}
.sticky-heading > summary {
	position: sticky;
	top: 0;
	z-index: 2;
	padding: 8px 0;
	background: var(--surface);
}
</style>
