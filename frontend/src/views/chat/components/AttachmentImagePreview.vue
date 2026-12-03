<script setup lang="ts">
import { ref, watch } from 'vue'
import { Download, FullScreen, Minus, Plus, ScaleToOriginal } from '@element-plus/icons-vue'

/** The attachment card supplies the authenticated image and download state. */
const props = defineProps<{ open: boolean; name: string; src: string; error: string; downloading: boolean }>()
/** Visibility and downloading are handled by the owning card. */
const emit = defineEmits<{ close: []; download: [] }>()
interface Point { x: number; y: number }
interface ImageTransform extends Point { scale: number }
const transform = ref<ImageTransform>({ x: 0, y: 0, scale: 1 })
const stage = ref<HTMLElement | null>(null)
const image = ref<HTMLImageElement | null>(null)
const pointers = new Map<number, Point>()
let initial = 0
let fitted = true
let dragTravel = 0

/** Return the image to the largest size that fits the available viewport. */
function fit(): void {
  fitted = true
  transform.value = { x: 0, y: 0, scale: 1 }
}
watch(() => props.open, () => { fit(); pointers.clear(); initial = 0 })

/** Change the zoom within a bounded range while retaining the current position. */
function zoom(scale: number): void {
  fitted = false
  transform.value.scale = Math.max(0.2, Math.min(10, scale))
}

/** Restore one source pixel per CSS pixel. */
function original(): void {
  if (!image.value?.clientWidth) return
  transform.value = { x: 0, y: 0, scale: image.value.naturalWidth / image.value.clientWidth }
  fitted = false
}

/** Measure the gap between the two active touch points. */
function distance(): number {
  const [first, second] = [...pointers.values()]
  return first && second ? Math.hypot(second.x - first.x, second.y - first.y) : 0
}

/** Capture pointer input for mouse drag, touch drag or pinch. */
function start(event: PointerEvent): void {
  if (event.button !== 0 || !stage.value || pointers.size >= 2 || !props.src) return
  stage.value.setPointerCapture(event.pointerId)
  pointers.set(event.pointerId, { x: event.clientX, y: event.clientY })
  initial = distance()
  dragTravel = 0
}

/** Track displacement or relative pinch zoom without scrolling the chat behind the dialog. */
function move(event: PointerEvent): void {
  const previous = pointers.get(event.pointerId)
  if (!previous) return
  const dx = event.clientX - previous.x
  const dy = event.clientY - previous.y
  pointers.set(event.pointerId, { x: event.clientX, y: event.clientY })
  const next = distance()
  if (initial && next) zoom(transform.value.scale * next / initial)
  else if (!fitted) {
    dragTravel += Math.abs(dx) + Math.abs(dy)
    if (dragTravel > 2) {
      transform.value.x += dx
      transform.value.y += dy
    }
  }
  initial = next
}

/** Clear the released pointer, including cancelled touch gestures. */
function stop(event: PointerEvent): void { pointers.delete(event.pointerId); initial = distance() }
</script>

<template>
  <el-dialog :model-value="open" :title="name" class="attachment-image-dialog" width="min(960px, 94vw)" top="4dvh" append-to-body @close="emit('close')">
    <div ref="stage" class="image-stage" @pointerdown="start" @pointermove="move" @pointerup="stop" @pointercancel="stop" @lostpointercapture="stop">
      <img v-if="src" ref="image" class="attachment-preview" :src="src" :alt="name" draggable="false" :style="{ transform: `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})` }" />
      <p v-else-if="!error" role="status">正在读取图片…</p>
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
    <template #footer>
      <div class="image-toolbar" role="group" aria-label="图片预览操作">
        <el-button text circle :icon="Minus" :disabled="!src" aria-label="缩小图片" @click="zoom(transform.scale / 1.25)" />
        <el-button text circle :icon="Plus" :disabled="!src" aria-label="放大图片" @click="zoom(transform.scale * 1.25)" />
        <el-button text circle :icon="FullScreen" :disabled="!src" aria-label="适应窗口" @click="fit" />
        <el-button text circle :icon="ScaleToOriginal" :disabled="!src" aria-label="原始大小" @click="original" />
        <el-button text circle :icon="Download" :loading="downloading" aria-label="下载原图" @click="emit('download')" />
      </div>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
:global(.attachment-image-dialog.el-dialog) {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  height: min(calc(64dvh + 108px), 788px, 92dvh);
  margin-bottom: 4dvh;
  --el-dialog-padding-primary: clamp(8px, 3vw, 16px);
}

:global(.attachment-image-dialog .el-dialog__header) {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 767px) {
  :global(.attachment-image-dialog .el-dialog__title) { font-size: 12px; line-height: 1.35; }
}

:global(.attachment-image-dialog .el-dialog__body) {
  display: grid;
  min-height: 0;
}

.image-stage {
  position: relative; display: grid; place-items: center; grid-template: minmax(0, 1fr) / minmax(0, 1fr);
  overflow: hidden; touch-action: none; background: var(--surface-muted); border-radius: 8px;
  img { display: block; max-width: 100%; max-height: 100%; user-select: none; cursor: grab; }
  img:active { cursor: grabbing; }
  [role='alert'] { position: absolute; bottom: 0; padding: 4px 8px; background: var(--surface); color: var(--el-color-danger); }
}
.image-toolbar {
  display: flex;
  justify-content: flex-end;
  gap: 4px;

  @media (max-width: 767px) { justify-content: center; }

  .el-button {
    position: relative;
    flex: 0 1 44px;
    min-width: 0;
    height: 44px;
    margin: 0;
    font-size: 18px;

    &::after {
      content: attr(aria-label);
      position: absolute;
      bottom: calc(100% + 4px);
      left: 50%;
      z-index: 1;
      transform: translateX(-50%);
      padding: 6px 8px;
      border-radius: 6px;
      background: var(--el-color-black);
      color: var(--el-color-white);
      font-size: 12px;
      line-height: 1.25;
      white-space: nowrap;
      pointer-events: none;
      visibility: hidden;
    }

    @media (hover: hover) and (pointer: fine) {
      &:enabled:hover::after { visibility: visible; transition: visibility 0s 1s; }
    }

    &:focus-visible::after { visibility: visible; transition: none; }
  }
}
</style>
