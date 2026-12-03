<script setup lang="ts">
import type { CapabilityReference } from '@/types/chat'
/** Single-line capability row shared by the dialog and dollar suggestions. */
defineProps<{ reference: CapabilityReference; selected?: boolean; highlighted?: boolean; multiple?: boolean }>()
/** Select a reference without executing the underlying tool or skill. */
defineEmits<{ select: [reference: CapabilityReference] }>()
</script>

<template>
	<button class="capability-option" role="option" :aria-selected="multiple ? !!selected : !!highlighted" :class="{ selected, highlighted }" :title="reference.description" @mousedown.prevent @click="$emit('select', reference)">
		<span class="kind">{{ reference.kind === 'tool' ? '工具' : reference.kind === 'skill' ? '技能' : reference.kind === 'knowledge' ? '知识库' : '记忆与图谱' }}</span>
		<strong class="name" :title="reference.name">{{ reference.name }}</strong>
		<span class="description">{{ reference.description }}</span>
		<span v-if="multiple" class="check" aria-hidden="true">{{ selected ? '✓' : '' }}</span>
	</button>
</template>

<style scoped lang="scss">
.capability-option {
	display: flex;
	align-items: center;
	gap: 10px;
	width: 100%;
	min-width: 0;
	text-align: left;
	background: transparent;
	border: 0;
	padding: 11px 10px;
	border-radius: 6px;
	cursor: pointer;
	&:hover,
	&.highlighted,
	&.selected {
		background: var(--el-color-primary-light-9);
	}
	&:focus-visible {
		outline: 2px solid var(--el-color-primary);
		outline-offset: -2px;
	}
	.kind {
		flex-shrink: 0;
		color: var(--text-muted);
		font-size: 10px;
	}
	.name {
		flex-shrink: 0;
		max-width: 42%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 13px;
		font-weight: 500;
		color: var(--el-text-color-primary);
	}
	.description {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--text-muted);
		font-size: 12px;
	}
	.check {
		flex-shrink: 0;
		width: 14px;
		color: var(--el-color-primary);
	}
}
</style>
