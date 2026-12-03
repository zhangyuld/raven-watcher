<script setup lang="ts">
import { ref, type VNode } from 'vue'
import { Close } from '@element-plus/icons-vue'

/** Shared layout and controls for the mounted search and file tabs. */
defineProps<{ tabs: { id: string; label: string }[]; activeId: string; open: boolean; mobile: boolean }>()
/** The workspace owns tab selection, removal and sidebar visibility. */
const emit = defineEmits<{ select: [id: string]; close: [id: string]; collapse: [] }>()
/** Persistent tab bodies rendered by the workspace. */
defineSlots<{ default(): VNode[] }>()
const width = ref(420)

/** Keep the panel within its adjustable desktop width. */
function setWidth(value: number): void { width.value = Math.round(Math.min(860, Math.max(280, value))) }

/** Resize from the panel's left edge. */
function resize(event: PointerEvent): void {
  const handle = event.currentTarget
  if (!(handle instanceof HTMLElement) || !handle.hasPointerCapture(event.pointerId)) return
  const panel = handle.parentElement
  if (panel) setWidth(panel.getBoundingClientRect().right - event.clientX)
}
</script>

<template>
  <aside v-show="open && tabs.length" class="chat-side-panel" :class="{ mobile }"
    :style="{ '--panel-width': width + 'px' }" aria-label="聊天侧栏" @keydown.esc.stop="emit('collapse')">
    <div v-if="!mobile" class="resize-handle" role="separator" aria-label="调整侧栏宽度" aria-orientation="vertical"
      :aria-valuenow="width" :aria-valuemin="280" :aria-valuemax="860" tabindex="0"
      @pointerdown.prevent="($event.currentTarget as HTMLElement).setPointerCapture($event.pointerId)"
      @pointermove="resize" @keydown.left.prevent="setWidth(width + 24)" @keydown.right.prevent="setWidth(width - 24)" />
    <div class="side-tabs" role="group" aria-label="侧栏标签">
      <div v-for="tab in tabs" :key="tab.id" class="side-tab" :class="{ active: tab.id === activeId, 'file-tab': tab.id !== 'search' }">
        <button type="button" :aria-pressed="tab.id === activeId" :title="tab.label" @click="emit('select', tab.id)">{{ tab.label }}</button>
        <button type="button" class="close-tab" :aria-label="`关闭 ${tab.label}`" @click="emit('close', tab.id)">
          <el-icon><Close /></el-icon>
        </button>
      </div>
    </div>
    <div class="side-content"><slot /></div>
  </aside>
</template>

<style scoped lang="scss">
.chat-side-panel {
  position: relative; display: flex; flex-direction: column; flex: 0 0 auto;
  width: min(var(--panel-width), 62%); min-height: 0;
  background: var(--surface); border-left: 1px solid var(--line);
  &.mobile {
    position: absolute; inset: 0; z-index: 5; width: 100%; border: 0;
    .file-tab button:first-child { font-size: 12px; }
  }
  .resize-handle {
    position: absolute; z-index: 1; inset: 0 auto 0 -4px; width: 8px; cursor: col-resize; touch-action: none;
    &:hover, &:focus-visible { background: var(--el-color-primary-light-7); }
  }
  .side-tabs {
    display: flex; flex-shrink: 0; gap: 4px; min-height: 42px; overflow-x: auto;
    padding: 6px 8px; border-bottom: 1px solid var(--line);
  }
  .side-tab {
    display: flex; flex: 0 0 auto; align-items: center; max-width: min(190px, 70%); border-radius: 6px;
    &.active, &:hover { background: var(--surface-hover); }
    button {
      min-width: 0; padding: 5px 8px; border: 0; background: transparent; color: var(--text-primary);
      cursor: pointer; font: inherit; font-size: 13px;
      overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
    }
    .close-tab { display: grid; place-items: center; flex: 0 0 26px; padding: 5px; }
  }
  .side-content { flex: 1; min-height: 0; }
}
</style>
