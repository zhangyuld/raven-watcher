<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { Top } from '@element-plus/icons-vue'
import type { Conversation, ConversationMenuAction, ConversationMenuState } from '@/types/chat'
import ConversationContextMenu from '@/views/chat/components/ConversationContextMenu.vue'
import { useMobileBackLayer } from '@/layout/useMobileBack'
/** Sidebar data and navigation lock while a task is active. */
const props = defineProps<{ conversations: Conversation[]; activeId: string; disabled: boolean; selectDisabled: boolean }>()
/** User requests to create or select a conversation. */
const emit = defineEmits<{ create: []; select: [id: string]; remove: [id: string]; rename: [id: string]; pin: [id: string, pinned: boolean]; archive: [id: string] }>()
const mobile = useMobileLayout()
const menu = ref<ConversationMenuState | null>(null)
useMobileBackLayer(() => { if (!menu.value) return false; close(); return true })
const menuConversation = computed(() => props.conversations.find(item => item.id === menu.value?.id))
let trigger: HTMLButtonElement | null = null
/** Open at the actual pointer location without changing the selected conversation. */
function open(event: MouseEvent, id: string): void {
	if (props.disabled) return
	trigger = event.currentTarget as HTMLButtonElement
	menu.value = { id, x: event.clientX, y: event.clientY }
}
/** Restore the triggering row only for keyboard dismissal. */
function close(restoreFocus = false): void {
	menu.value = null
	if (restoreFocus) trigger?.focus({ preventScroll: true })
}
/** Provide the same actions through the keyboard context-menu shortcut. */
function openKeyboard(event: KeyboardEvent, id: string): void {
	if (props.disabled || !(event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))) return
	event.preventDefault()
	trigger = event.currentTarget as HTMLButtonElement
	const bounds = trigger.getBoundingClientRect()
	menu.value = { id, x: bounds.left + 20, y: bounds.bottom }
}
/** Forward an action for the menu's originating conversation. */
function action(command: ConversationMenuAction): void {
	const id = menu.value?.id
	close()
	if (!id || props.disabled) return
	if (command === 'rename') emit('rename', id)
	if (command === 'remove') emit('remove', id)
	if (command === 'archive') emit('archive', id)
	if (command === 'pin') emit('pin', id, !props.conversations.find(item => item.id === id)?.is_pinned)
}
watch(
	() => props.disabled,
	(disabled) => {
		if (disabled) close()
	}
)
watch(
	() => props.conversations.map((item) => item.id),
	(ids) => {
		if (menu.value && !ids.includes(menu.value.id)) close()
	}
)
</script>

<template>
	<div class="conversations">
		<el-button class="create" :disabled="disabled" @click="$emit('create')">＋ 新建对话</el-button>
		<p class="muted">最近的对话</p>
		<div v-for="item in conversations" :key="item.id" class="conversation-row" :class="{ active: activeId === item.id, 'menu-open': menu?.id === item.id }">
			<button class="item" :disabled="selectDisabled" :title="item.title" :aria-current="activeId === item.id ? 'true' : undefined" @click="$emit('select', item.id)" @contextmenu.prevent="open($event, item.id)" @keydown="openKeyboard($event, item.id)"><span class="conversation-title">{{ item.title }}</span><el-icon v-if="item.is_pinned" class="pin-marker" title="已置顶" aria-label="已置顶"><Top /></el-icon></button>
      <el-button v-if="mobile" text class="conversation-more" aria-label="对话更多操作" aria-haspopup="menu" :aria-expanded="menu?.id === item.id" :disabled="disabled" @click="open($event, item.id)">•••</el-button>
    </div>
		<ConversationContextMenu v-if="menu" :key="menu.id" :x="menu.x" :y="menu.y" :pinned="!!menuConversation?.is_pinned" @action="action" @close="close" />
		<p v-if="!conversations.length" class="muted">从一个想法开始。</p>
	</div>
</template>

<style scoped lang="scss">
.conversations {
	min-height: 0;
	overflow: auto;
	flex: 1;
	.create {
		width: 100%;
		justify-content: flex-start;
		margin-bottom: 12px;
		border: 0;
		border-radius: 8px;
		height: 36px;
		background: var(--surface-muted);
		color: var(--text-primary);
		&:hover:not(:disabled) { background: var(--surface-hover); color: var(--text-primary); }
		&:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
		@media (max-width: 767px) { height: 44px; }
	}
	.conversation-row {
		display: flex;
		align-items: center;
		border-radius: 6px;
		&:hover {
			background: var(--surface-hover);
		}
		&.active {
			background: var(--surface-hover);
			.item {
				color: var(--text-primary);
				font-weight: 600;
			}
		}
	}
	.item {
		display: flex;
		align-items: center;
		gap: 6px;
		.conversation-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
		.pin-marker { flex-shrink: 0; color: var(--el-color-primary); font-size: 12px; }
		width: 100%;
		min-width: 0;
		background: transparent;
		border: 0;
		text-align: left;
		padding: 10px 12px;
		font-size: 14px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--text-muted);
		&:disabled {
			cursor: default;
		}
	}
}
</style>
