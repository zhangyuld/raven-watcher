<script setup lang="ts">
import { computed } from 'vue'
import type { MessageTokenUsage } from '@/types/chat'

/** The completed reply's provider-reported token usage. */
const props = defineProps<{ usage?: MessageTokenUsage | null }>()
const number = new Intl.NumberFormat('zh-CN')
const fields = {
  prompt_tokens: '输入',
  completion_tokens: '输出',
  cached_tokens: '缓存命中',
  prompt_cache_miss_tokens: '缓存未命中',
  reasoning_tokens: '推理',
} as const
const details = computed(() => Object.entries(fields).flatMap(([key, label]) => {
  const value = props.usage?.[key as keyof typeof fields]
  return typeof value === 'number' ? [{ label, value: number.format(value) }] : []
}))
const summary = computed(() => {
  const total = props.usage?.total_tokens
  if (total === undefined) return '本轮用量未知'
  return `${props.usage?.partial ? '本轮已统计' : '本轮'} ${number.format(total)} tokens`
})
</script>

<template>
  <el-tooltip v-if="details.length" effect="dark" popper-class="message-token-popper" :trigger="['hover', 'focus', 'click']" placement="top">
    <template #content>
      <dl class="token-usage-list" aria-label="Token 用量明细">
        <div v-for="item in details" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }} tokens</dd>
        </div>
      </dl>
    </template>
    <button class="token-details" type="button">{{ summary }}</button>
  </el-tooltip>
  <span v-else>{{ summary }}</span>
</template>

<style scoped lang="scss">
:global(.el-popper.is-dark.message-token-popper) {
  background: #171717;
  border-color: #171717;
  color: #fff;
}

:global(.el-popper.is-dark.message-token-popper .el-popper__arrow::before) {
  background: #171717;
  border-color: #171717;
}

.token-usage-list {
  margin: 0;
  display: grid;
  gap: 4px;

  > div { display: flex; justify-content: space-between; gap: 20px; }
  dd { margin: 0; font-variant-numeric: tabular-nums; white-space: nowrap; }
}

.token-details {
  border: 0;
  padding: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;

  &:hover, &:focus-visible { color: var(--el-color-primary); }
}
</style>
