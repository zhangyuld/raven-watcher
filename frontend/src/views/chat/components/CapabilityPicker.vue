<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { FolderOpened } from '@element-plus/icons-vue'
import type { CapabilityReference } from '@/types/chat'
import CapabilityOption from '@/views/chat/components/CapabilityOption.vue'
import { useMobileBackLayer } from '@/layout/useMobileBack'
/** Capability candidates, the active dollar query and optional actions for the plus menu. */
const props = defineProps<{ candidates: CapabilityReference[]; selected: CapabilityReference[]; query: string; allowFiles?: boolean; workspaceActionLabel?: string }>()
/** Report selected references and direct file or workspace actions separately. */
const emit = defineEmits<{ select: [reference: CapabilityReference]; close: [restoreFocus: boolean]; files: []; chooseWorkspace: [] }>()
useMobileBackLayer(() => { emit('close', false); return true })
const highlighted = ref(0)
const area = ref<HTMLElement | null>(null)
const matches = computed(() => props.candidates.filter((item) => `${item.name} ${item.description}`.toLowerCase().includes(props.query.trim().toLowerCase())))
watch(matches, () => {
	highlighted.value = 0
})
/** Both entry points show the same current selection. */
function isSelected(reference: CapabilityReference): boolean {
	return props.selected.some((item) => item.kind === reference.kind && item.id === reference.id)
}
/** Handle keyboard navigation without moving focus out of the composer. */
function handleKey(event: KeyboardEvent): boolean {
	if (event.key === 'Escape') {
		emit('close', true)
		return true
	}
	if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
		highlighted.value = (highlighted.value + (event.key === 'ArrowDown' ? 1 : -1) + Math.max(1, matches.value.length)) % Math.max(1, matches.value.length)
		return true
	}
	if (event.key === 'Enter' && !event.ctrlKey && !event.metaKey && matches.value[highlighted.value]) {
		emit('select', matches.value[highlighted.value]!)
		return true
	}
	return false
}
/** Navigate the browse list without introducing a separate search field or opening the mobile keyboard. */
function listKey(event: KeyboardEvent): void {
	if (event.target instanceof HTMLButtonElement && (event.key === 'Enter' || event.key === ' ')) return
	if (!event.isComposing && handleKey(event)) event.preventDefault()
}
/** Close when interacting outside the composer without stealing the new focus. */
function outside(event: PointerEvent): void {
	if (event.target instanceof Node && !area.value?.closest('[data-capability-editor]')?.contains(event.target)) emit('close', false)
}
/** Allow Escape dismissal even when focus stays on the plus button. */
function escape(event: KeyboardEvent): void {
	if (event.key === 'Escape') emit('close', true)
}
onMounted(() => {
	if (props.allowFiles || props.workspaceActionLabel) area.value?.focus({ preventScroll: true })
	document.addEventListener('pointerdown', outside)
	document.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
	document.removeEventListener('pointerdown', outside)
	document.removeEventListener('keydown', escape)
})
defineExpose({ handleKey })
</script>

<template>
	<div ref="area" class="capability-picker" tabindex="-1" @keydown="listKey">
		<el-button v-if="allowFiles" class="add-file" text @click="emit('files')">＋ 添加文件</el-button>
		<el-button v-if="workspaceActionLabel" text :icon="FolderOpened" @click="emit('chooseWorkspace')">{{ workspaceActionLabel }}</el-button>
		<div v-if="allowFiles || !workspaceActionLabel" class="candidate-list" role="listbox" aria-label="工具、技能、知识库、记忆与图谱候选" aria-multiselectable="true">
			<CapabilityOption v-for="(item, index) in matches" :key="`${item.kind}:${item.id}`" :reference="item" :selected="isSelected(item)" :highlighted="index === highlighted" multiple @select="emit('select', $event)" />
			<p v-if="!matches.length" class="muted">{{ candidates.length ? '没有匹配的候选。' : '暂无候选，可在设置中启用对应能力。' }}</p>
		</div>
	</div>
</template>

<style scoped lang="scss">
.capability-picker {
	position: absolute;
	z-index: 10;
	bottom: calc(100% - 8px);
	left: 16px;
	right: 16px;
	background: var(--surface);
	border: 1px solid var(--line);
	border-radius: 8px;
	box-shadow: 0 8px 32px #00000010;
	padding: 8px;
	.candidate-list {
		max-height: min(240px, 32vh);
		overflow: auto;
		margin-top: 8px;
	}
}
</style>
