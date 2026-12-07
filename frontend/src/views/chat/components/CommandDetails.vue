<script setup lang="ts">
import type { CommandDetail } from '@/types/chat'

/** Display metadata from the task's original external command event. */
defineProps<{ command: CommandDetail }>()
</script>

<template>
  <dl class="command-details">
    <dt>脚本</dt><dd><code>{{ command.script }}</code></dd>
    <dt>可执行文件</dt><dd><code>{{ command.executable }}</code></dd>
    <dt>参数</dt><dd><code>{{ JSON.stringify(command.arguments) }}</code></dd>
    <dt>工作目录</dt><dd><code>{{ command.cwd }}</code></dd>
    <dt>脚本用途</dt><dd>{{ command.purpose }}</dd>
  </dl>
</template>

<style scoped lang="scss">
.command-details {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 6px 12px;
  margin-block: 8px;

  dt { color: var(--text-muted); }
  dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
}
</style>
