<script setup lang="ts">
import type { FactBatchAction } from '@/types/cognition'
import { factBatchLabels } from '@/hooks/cognition/useFactBatch'
/** Counts and allowed operations describe only the currently loaded page. */
defineProps<{ selected: number; total: number; all: boolean; indeterminate: boolean; disabled: boolean; allowed: FactBatchAction[] }>()
/** Selection is local; the parent confirms every emitted mutation. */
defineEmits<{ all: [enabled: boolean]; clear: []; action: [action: FactBatchAction] }>()
/** Render operations specific to the current record type. */
defineSlots<{ actions?: () => unknown }>()
const actions: FactBatchAction[] = ['confirm', 'reject', 'pin', 'unpin', 'retain', 'release', 'delete']
</script>
<template>
  <div class="fact-batch-toolbar" role="group" aria-label="当前页批量操作">
    <el-checkbox :model-value="all" :indeterminate="indeterminate" :disabled="disabled || !total" @change="$emit('all', !!$event)">全选本页</el-checkbox>
    <span class="muted">已选 {{ selected }} / {{ total }} 条 · 仅当前页</span>
    <template v-if="selected">
      <el-button v-for="action in actions.filter(item => allowed.includes(item))" :key="action" size="small" :type="action === 'delete' ? 'danger' : 'primary'" plain :disabled="disabled" @click="$emit('action', action)">{{ factBatchLabels[action] }}</el-button>
      <slot name="actions" />
      <el-button text size="small" :disabled="disabled" @click="$emit('clear')">取消选择</el-button>
    </template>
  </div>
</template>
<style scoped lang="scss">
.fact-batch-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; padding: 8px 0; font-size: 12px; .el-button { margin: 0; } }
</style>
