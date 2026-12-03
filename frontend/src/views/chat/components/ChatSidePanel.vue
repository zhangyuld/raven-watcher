<script setup lang="ts">
import { computed, ref, type VNode } from 'vue'
import { Close, Fold } from '@element-plus/icons-vue'
import type { SidePanelSizing } from '../hooks/useChatSidePanelLayout'

/** Shared layout and controls for the mounted search and file tabs. */
const props = defineProps<{ tabs: { id: string; label: string }[]; activeId: string; open: boolean; mobile: boolean; overlay: boolean; sizing?: SidePanelSizing }>()
/** The workspace owns tab selection, removal and sidebar visibility. */
const emit = defineEmits<{ select: [id: string]; close: [id: string]; collapse: []; resize: [width: number] }>()
/** Persistent tab bodies rendered by the workspace. */
defineSlots<{ default(): VNode[] }>()
const browserWidth = ref(420)
const bounds = computed(() => props.sizing ?? { width: browserWidth.value, minimum: 280, maximum: 860 })

/** Keep the panel within its adjustable desktop width. */
function setWidth(value: number): void {
  const width = Math.round(Math.min(bounds.value.maximum, Math.max(bounds.value.minimum, value)))
  if (props.sizing) emit('resize', width)
  else browserWidth.value = width
}

/** Resize from the panel's left edge. */
function resize(event: PointerEvent): void {
  const handle = event.currentTarget
  if (!(handle instanceof HTMLElement) || !handle.hasPointerCapture(event.pointerId)) return
  const panel = handle.parentElement
  if (panel) setWidth(panel.getBoundingClientRect().right - event.clientX)
}
</script>

<template>
  <aside v-show="open && tabs.length" class="chat-side-panel" :class="{ mobile, overlay, sized: sizing }"
    :style="{ '--panel-width': bounds.width + 'px' }" aria-label="聊天侧栏" @keydown.esc.stop="emit('collapse')">
    <div v-if="!mobile && !overlay" class="resize-handle" role="separator" aria-label="调整侧栏宽度" aria-orientation="vertical"
      :aria-valuenow="bounds.width" :aria-valuemin="bounds.minimum" :aria-valuemax="bounds.maximum" tabindex="0"
      @pointerdown.prevent="($event.currentTarget as HTMLElement).setPointerCapture($event.pointerId)"
      @pointermove="resize" @keydown.left.prevent="setWidth(bounds.width + 24)" @keydown.right.prevent="setWidth(bounds.width - 24)" />
    <div class="side-tabs" role="group" aria-label="侧栏标签">
      <div v-for="tab in tabs" :key="tab.id" class="side-tab" :class="{ active: tab.id === activeId, 'file-tab': tab.id !== 'search' }">
        <button type="button" :aria-pressed="tab.id === activeId" :title="tab.label" @click="emit('select', tab.id)">{{ tab.label }}</button>
        <button type="button" class="close-tab" :aria-label="`关闭 ${tab.label}`" @click="emit('close', tab.id)">
          <el-icon><Close /></el-icon>
        </button>
      </div>
    </div>
    <el-button v-if="overlay" class="overlay-collapse" text circle :icon="Fold" aria-label="收起侧栏" @click="emit('collapse')" />
    <div class="side-content"><slot /></div>
  </aside>
</template>

<style scoped lang="scss">
.chat-side-panel {
  position: relative; display: flex; flex-direction: column; flex: 0 0 auto;
  width: min(var(--panel-width), 62%); min-height: 0;
  background: var(--surface); border-left: 1px solid var(--line);
  &.sized { width: var(--panel-width); min-width: 0; border-left: 0; box-shadow: inset 1px 0 var(--line); }
  &.mobile, &.overlay {
    position: absolute; inset: 0; z-index: 5; width: 100%; border: 0;
    .file-tab button:first-child { font-size: 12px; }
  }
  &.overlay .side-tabs { padding-inline-end: 44px; }
  .overlay-collapse { position: absolute; inset-block-start: 4px; inset-inline-end: 8px; }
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
