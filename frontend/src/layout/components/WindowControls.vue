<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Minus, FullScreen, CopyDocument, Close } from '@element-plus/icons-vue'
import { controlWindow } from '@/api/desktop/window'
import type { WindowAction } from '@/types/desktop'
import { useWindowState } from '@/hooks/desktop/useWindowState'
const state = useWindowState()
const error = ref('')
/** Button most recently reached by a mouse movement in this window. */
const hoveredAction = ref<WindowAction | null>(null)
const closesApplication: boolean = window.desktop?.wailsHost === true

/** Show hover feedback only after mouse movement reaches the button. */
function hover(action: WindowAction, event: PointerEvent): void {
	if (event.pointerType === 'mouse') hoveredAction.value = action
}

/** Clear hover when the pointer leaves or Windows deactivates the window. */
function clearHover(): void {
	hoveredAction.value = null
}

onMounted(() => window.addEventListener('blur', clearHover))
onBeforeUnmount(() => window.removeEventListener('blur', clearHover))

/** Keep window operation failures visible without closing the application. */
async function act(action: WindowAction): Promise<void> {
	if (action === 'minimize' || action === 'hide') clearHover()
	try {
		error.value = ''
		await controlWindow(action)
	} catch (reason) {
		error.value = String(reason)
	}
}
</script>

<template>
	<div class="window-bar" @dblclick.self="act('maximize')">
		<div class="drag-region" @dblclick="act('maximize')" />
		<span v-if="error" role="alert">{{ error }}</span>
		<div class="window-buttons">
			<button aria-label="最小化窗口" title="最小化" :class="{ 'is-hovered': hoveredAction === 'minimize' }"
				@pointermove="hover('minimize', $event)" @pointerleave="clearHover" @click="act('minimize')">
				<el-icon><Minus /></el-icon>
			</button>
			<button :aria-label="state.maximized ? '还原窗口' : '最大化窗口'" :title="state.maximized ? '还原' : '最大化'"
				:class="{ 'is-hovered': hoveredAction === 'maximize' }" @pointermove="hover('maximize', $event)"
				@pointerleave="clearHover" @click="act('maximize')">
				<el-icon>
					<CopyDocument v-if="state.maximized" />
					<FullScreen v-else />
				</el-icon>
			</button>
			<button class="close" :aria-label="closesApplication ? '退出应用' : '隐藏到系统托盘'"
				:title="closesApplication ? '退出应用' : '隐藏到系统托盘，后台任务继续运行'"
				:class="{ 'is-hovered': hoveredAction === 'hide' }" @pointermove="hover('hide', $event)"
				@pointerleave="clearHover" @click="act('hide')">
				<el-icon><Close /></el-icon>
			</button>
		</div>
	</div>
</template>

<style scoped lang="scss">
.window-bar {
	display: flex;
	height: var(--workbench-window-bar-height);
	flex-shrink: 0;
	align-items: center;
	.drag-region {
		flex: 1;
		height: 100%;
		-webkit-app-region: drag;
		--wails-draggable: drag;
	}
	.window-buttons {
		display: flex;
		height: 100%;
		-webkit-app-region: no-drag;
		--wails-draggable: no-drag;
	}
	button {
		display: grid;
		place-items: center;
		width: 46px;
		border: 0;
		background: transparent;
		color: var(--text-muted);
		cursor: pointer;
		&.is-hovered {
			background: #eee;
		}
		&.close.is-hovered {
			background: #e5484d;
			color: var(--surface);
		}
	}
	span {
		font-size: 12px;
		color: #e5484d;
	}
}
</style>
