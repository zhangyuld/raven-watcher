<script setup lang="ts">
import type { CognitionQuality } from '@/types/cognition'
/** Display the computed score and confidence for a record. */
defineProps<{ quality?: CognitionQuality }>()
</script>
<template>
	<el-tooltip v-if="quality?.score !== undefined" placement="top" :content="`重要程度 ${quality.importance} / 证据支持 ${quality.factuality} / 时效 ${quality.freshness}；${quality.reason}`">
		<span class="muted quality-controls">评分 {{ quality.score }} · 置信 {{ Math.round(quality.confidence * 100) }}%</span>
	</el-tooltip>
</template>
<style scoped lang="scss">
.quality-controls {
	font-size: 12px;
	white-space: nowrap;
}
</style>
