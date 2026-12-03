<script setup lang="ts">
import type { GraphMarkAction } from '@/api/cognition/retrievalTest'

/** Current mark and the controls available for this candidate. */
defineProps<{ action?: Exclude<GraphMarkAction, 'clear'>; disabled: boolean; vertical?: boolean; adoptOnly?: boolean }>()
/** Request a new correction or restore system ranking. */
defineEmits<{ change: [action: GraphMarkAction] }>()
</script>

<template>
  <div class="mark-actions" :class="{ vertical }" role="group" aria-label="检索标记">
    <template v-if="action">
      <span class="mark-status" :class="action">{{ action === 'prefer' ? '已优先' : action === 'demote' ? '已降权' : '已排除' }}</span>
      <button type="button" :disabled="disabled" @click="$emit('change', 'clear')">撤销</button>
    </template>
    <button v-else-if="adoptOnly" type="button" :disabled="disabled" @click="$emit('change', 'prefer')">采用</button>
    <template v-else>
      <button type="button" :disabled="disabled" @click="$emit('change', 'prefer')">优先</button>
      <button type="button" :disabled="disabled" title="排在普通候选后，有剩余名额时补位" @click="$emit('change', 'demote')">降权</button>
      <button type="button" :disabled="disabled" @click="$emit('change', 'exclude')">排除</button>
    </template>
  </div>
</template>

<style scoped lang="scss">
.mark-actions {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  white-space: nowrap;
  flex-shrink: 0;
  &.vertical { flex-direction: column; align-items: flex-end; }
  button, .mark-status {
    padding: 4px 8px;
    border: 1px solid transparent;
    border-radius: 6px;
    color: var(--text-muted);
    background: var(--surface-hover);
  }
  button {
    border-color: var(--line);
    background: var(--surface);
    &:hover:not(:disabled) { color: var(--el-color-primary); border-color: var(--el-color-primary-light-5); }
    &:focus-visible { outline: 2px solid var(--el-color-primary); }
    &:disabled { opacity: .55; cursor: default; }
  }
  .mark-status.prefer { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
}
</style>
