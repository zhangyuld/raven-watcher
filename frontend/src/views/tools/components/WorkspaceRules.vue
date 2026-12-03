<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { listWorkspaceRules, revokeWorkspaceRule } from '@/api/chat/workspace'
import { workspaceOperationLabels } from '@/views/chat/utils/workspaceLabels'
import type { WorkspaceRule } from '@/types/chat'

const rules = ref<WorkspaceRule[]>([])
const busy = ref(false)
const error = ref('')

/** Refresh saved permissions from the current account. */
async function load(): Promise<void> {
  busy.value = true
  error.value = ''
  try { rules.value = await listWorkspaceRules() }
  catch (reason) { error.value = String(reason) }
  finally { busy.value = false }
}

/** Revoke one operation and path scope independently. */
async function revoke(id: string): Promise<void> {
  busy.value = true
  error.value = ''
  try {
    await revokeWorkspaceRule(id)
    rules.value = rules.value.filter(item => item.id !== id)
  } catch (reason) { error.value = String(reason) }
  finally { busy.value = false }
}
onMounted(load)
</script>
<template>
  <details class="workspace-rules">
    <summary>工作区审批规则<span v-if="rules.length"> · {{ rules.length }}</span></summary>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="!rules.length" class="muted">{{ busy ? '读取中…' : '暂无已保存的审批规则。' }}</p>
    <ul v-else>
      <li v-for="rule in rules" :key="rule.id">
        <span>{{ workspaceOperationLabels[rule.operation] }} · {{ rule.path }}<small v-if="rule.recursive">（含子目录）</small><small v-if="rule.remote"> · 远程任务</small></span>
        <el-button text size="small" :disabled="busy" @click="revoke(rule.id)">撤销</el-button>
      </li>
    </ul>
    <el-button text size="small" :disabled="busy" @click="load">刷新规则</el-button>
  </details>
</template>
<style scoped lang="scss">
.workspace-rules {
  padding-block: 12px;
  margin-block: 12px;
  border-block: 1px solid var(--line);
  summary { cursor: pointer; font-weight: 600; }
  ul { list-style: none; padding: 0; margin: 8px 0; }
  li { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding-block: 4px; overflow-wrap: anywhere; }
}
</style>
