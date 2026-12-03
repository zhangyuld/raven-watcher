<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Delete, EditPen, FolderOpened, Top } from '@element-plus/icons-vue'
import type { ConversationMenuAction } from '@/types/chat'
/** Viewport coordinates and the originating conversation’s current pin state. */
const props = defineProps<{ x: number; y: number; pinned: boolean }>()
/** Emit actions separately from dismissal so outside clicks retain their focus. */
const emit = defineEmits<{ action: [action: ConversationMenuAction]; close: [restoreFocus: boolean] }>()
const menu = ref<HTMLElement | null>(null)
const position = ref({ x: props.x, y: props.y })
/** Keep the measured menu inside the viewport while starting at the click location. */
async function positionMenu(): Promise<void> {
	await nextTick()
	if (!menu.value) return
	const bounds = menu.value.getBoundingClientRect()
	position.value = { x: Math.max(8, Math.min(props.x, window.innerWidth - bounds.width - 8)), y: Math.max(8, Math.min(props.y, window.innerHeight - bounds.height - 8)) }
}
/** Dismiss without stealing focus from the clicked control. */
function outside(event: PointerEvent): void {
	if (event.target instanceof Node && !menu.value?.contains(event.target)) emit('close', false)
}
/** Close on scroll, resize or loss of window focus. */
function dismiss(): void {
	emit('close', false)
}
/** Support keyboard dismissal and navigation between the menu actions. */
function keydown(event: KeyboardEvent): void {
	if (event.key === 'Escape' || event.key === 'Tab') {
		event.preventDefault()
		emit('close', true)
		return
	}
	const items = Array.from(menu.value?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])
	const index = items.findIndex((item) => item === document.activeElement)
	const next = event.key === 'ArrowDown' ? (index + 1) % items.length : event.key === 'ArrowUp' ? (index - 1 + items.length) % items.length : event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : -1
	if (next >= 0) {
		event.preventDefault()
		items[next]?.focus()
	}
}
watch(() => [props.x, props.y], positionMenu)
onMounted(async () => {
	await positionMenu()
	if (!menu.value) return
	menu.value.querySelector<HTMLButtonElement>('button')?.focus({ preventScroll: true })
	document.addEventListener('pointerdown', outside)
	document.addEventListener('scroll', dismiss, true)
	window.addEventListener('resize', dismiss)
	window.addEventListener('blur', dismiss)
})
onBeforeUnmount(() => {
	document.removeEventListener('pointerdown', outside)
	document.removeEventListener('scroll', dismiss, true)
	window.removeEventListener('resize', dismiss)
	window.removeEventListener('blur', dismiss)
})
</script>

<template>
	<Teleport to="body">
		<div ref="menu" class="conversation-context-menu" role="menu" aria-label="对话操作" :style="{ left: `${position.x}px`, top: `${position.y}px` }" @keydown="keydown" @contextmenu.prevent>
			<button role="menuitem" @click="emit('action', 'pin')"><el-icon><Top /></el-icon><span>{{ pinned ? '取消置顶' : '置顶' }}</span></button>
			<button role="menuitem" @click="emit('action', 'rename')">
				<el-icon><EditPen /></el-icon>
				<span>重命名</span>
			</button>
			<button role="menuitem" @click="emit('action', 'archive')"><el-icon><FolderOpened /></el-icon><span>归档</span></button>
			<button role="menuitem" class="remove" @click="emit('action', 'remove')">
				<el-icon><Delete /></el-icon>
				<span>删除</span>
			</button>
		</div>
	</Teleport>
</template>

<style scoped lang="scss">
.conversation-context-menu {
	position: fixed;
	z-index: 3000;
	width: 160px;
	padding: 5px;
	border: 1px solid var(--line);
	border-radius: 8px;
	background: var(--surface);
	box-shadow: 0 6px 24px #00000018;
	button {
		display: flex;
		align-items: center;
		gap: 10px;
		width: 100%;
		padding: 10px 12px;
		background: transparent;
		border: 0;
		border-radius: 4px;
		text-align: left;
		color: var(--el-text-color-primary);
		font-size: 13px;
		&:hover,
		&:focus-visible {
			background: var(--el-color-primary-light-9);
			outline: none;
		}
		&.remove {
			border-top: 1px solid var(--line);
			border-radius: 0 0 4px 4px;
			color: var(--el-color-danger);
		}
	}
}
</style>
