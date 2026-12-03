<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Bell } from '@element-plus/icons-vue'
import { useNotificationsStore } from '@/stores/notifications'
import type { TaskNotification } from '@/types/chat'
/** Lock conversation navigation while another task or history request owns it. */
defineProps<{ disabled: boolean }>()
/** Open a reminder's conversation before persisting its read status. */
defineEmits<{ open: [notification: TaskNotification] }>()
const inbox = useNotificationsStore()
const visible = ref(false)
onMounted(inbox.load)
</script>

<template>
	<el-popover v-model:visible="visible" placement="bottom-start" :width="320" trigger="click" popper-class="task-inbox-popover" @show="inbox.load">
		<template #reference>
			<el-button class="inbox-trigger" text circle aria-label="消息" :title="inbox.unread ? '有未读完成提醒' : '消息'">
				<el-icon><Bell /></el-icon>
				<span v-if="inbox.unread" class="unread-dot" aria-label="有未读消息" />
			</el-button>
		</template>
		<section class="task-inbox" aria-label="消息提醒">
			<header>
				<strong>消息</strong>
				<el-button text type="primary" :disabled="!inbox.unread || inbox.state.saving" @click="inbox.read()">全部已读</el-button>
			</header>
			<p v-if="inbox.state.loading" class="muted">正在读取消息…</p>
			<div v-if="inbox.state.error" class="error">
				{{ inbox.state.error }}
				<el-button text type="primary" @click="inbox.load">重试</el-button>
			</div>
			<p v-if="!inbox.state.loading && !inbox.state.error && !inbox.state.items.length" class="muted empty">暂无消息，任务完成后会在这里提醒。</p>
			<div class="inbox-items">
				<button v-for="item in inbox.state.items" :key="item.id" class="inbox-item" :class="{ unread: !item.is_read }" :disabled="disabled || inbox.state.saving" @click="((visible = false), $emit('open', item))">
					<span class="item-title">{{ item.title }}</span>
					<span class="item-description">
						对话已完成
						<span v-if="!item.is_read">· 未读</span>
					</span>
				</button>
			</div>
			<p v-if="disabled && inbox.state.items.length" class="muted">当前任务结束后可进入对应对话。</p>
		</section>
	</el-popover>
</template>

<style scoped lang="scss">
.inbox-trigger {
	position: relative;
	.unread-dot {
		position: absolute;
		right: 5px;
		top: 4px;
		width: 7px;
		height: 7px;
		border-radius: 50%;
		background: #f04438;
		border: 1px solid var(--surface);
	}
}
.task-inbox {
	header {
		display: flex;
		justify-content: space-between;
		align-items: center;
	}
	.empty {
		padding: 16px 0;
		line-height: 1.8;
	}
	.inbox-items {
		max-height: 360px;
		overflow: auto;
	}
	.inbox-item {
		width: 100%;
		border: 0;
		border-radius: 6px;
		background: transparent;
		text-align: left;
		padding: 12px;
		cursor: pointer;
		display: flex;
		flex-direction: column;
		gap: 6px;
		&:hover {
			background: var(--surface-hover);
		}
		&.unread {
			background: var(--el-color-primary-light-9);
		}
		&:disabled {
			cursor: default;
		}
		.item-title {
			overflow: hidden;
			white-space: nowrap;
			text-overflow: ellipsis;
			max-width: 100%;
			color: var(--el-text-color-primary);
		}
		.item-description {
			color: var(--text-muted);
			font-size: 12px;
		}
	}
}
</style>
