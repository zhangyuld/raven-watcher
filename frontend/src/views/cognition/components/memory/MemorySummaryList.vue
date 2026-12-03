<script setup lang="ts">
import type { MemorySummary, MemoryOwner } from '@/types/memory'
/** Compact synopses with explicit persona ownership and independent maintenance. */
defineProps<{ items: MemorySummary[]; owners: MemoryOwner[]; busy: boolean }>()
/** The parent confirms and persists edits/deletions. */
const emit = defineEmits<{ edit: [item: MemorySummary]; remove: [item: MemorySummary] }>()
</script>
<template>
  <details open class="summary-list">
    <summary>会话摘要 · {{ items.length }}（最多展示最近200条）</summary>
    <p class="muted">自动保留用户原话节选，累计4条新消息或1500字符后更新，不额外调用模型。人工修改后停止自动覆盖。</p>
    <div v-for="item in items" :key="item.id" class="summary-row">
      <details><summary>{{ owners.find(p => p.id === item.persona_id)?.name || item.persona_id || '用户通用记忆' }} · {{ item.text.slice(0, 70) }}</summary><p>{{ item.text }}</p></details>
      <div><el-button size="small" :disabled="busy" @click="emit('edit', item)">编辑</el-button><el-button size="small" :disabled="busy" @click="emit('remove', item)">删除</el-button></div>
    </div>
    <p v-if="!items.length" class="muted">暂无摘要；少量稳定信息仍可通过长期记忆提取保存。</p>
  </details>
</template>
<style scoped lang="scss">
.summary-list { margin-top: 12px; summary { cursor: pointer; } .summary-row { display: flex; align-items: center; gap: 12px; border-bottom: 1px solid var(--line); padding: 8px 0; > details { flex: 1; min-width: 0; summary { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; } p { white-space: pre-wrap; overflow-wrap: anywhere; } } > div { flex-shrink: 0; } } }
</style>
