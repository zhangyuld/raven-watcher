<script setup lang="ts">
import { ref } from 'vue'
import { decideCommand } from '@/api/chat/commandApproval'
import { useAccountStore } from '@/stores/account'
import type { CommandApproval } from '@/types/chat'

/** Proposed command and identity from the waiting task event. */
const props = defineProps<{ approval: CommandApproval; identity: string }>()
const account = useAccountStore()
const pending = ref(false)
const error = ref<string>('')
const scopes: Record<NonNullable<CommandApproval['task_scope']>, string> = {
  git: 'Git 状态、日志、差异和版本查询',
  npm: 'npm 版本和顶层依赖列表查询',
  pwsh: 'PowerShell 当前目录和版本查询',
}

/** Submit a rejection, one-time approval or task-scoped approval. */
async function decide(allow: boolean, reuse = false): Promise<void> {
  if (pending.value) return
  pending.value = true
  error.value = ''
  try {
    await decideCommand({ runId: props.approval.run_id, identity: props.identity, allow, reuse })
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '提交审批失败，请重试'
    pending.value = false
  }
}
</script>

<template>
  <section class="command-approval" aria-label="外部命令审批">
    <strong>外部命令审批</strong>
    <dl>
      <dt>脚本</dt><dd><code>{{ approval.script }}</code></dd>
      <dt>可执行文件</dt><dd><code>{{ approval.executable }}</code></dd>
      <dt>参数</dt><dd><code>{{ JSON.stringify(approval.arguments) }}</code></dd>
      <dt>工作目录</dt><dd><code>{{ approval.cwd }}</code></dd>
      <dt>脚本用途</dt><dd>{{ approval.purpose }}</dd>
    </dl>
    <p>获批命令及其子进程按主机权限运行。</p>
    <p v-if="approval.task_scope">任务内授权覆盖当前执行文件和工作目录下的{{ scopes[approval.task_scope] }}。</p>
    <p v-if="!account.state.account?.admin">请使用管理员账号处理。</p>
    <template v-else>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div class="actions">
        <el-button size="small" type="primary" :disabled="pending" @click="decide(true)">仅批准本次</el-button>
        <el-button v-if="approval.task_scope" size="small" :disabled="pending" @click="decide(true, true)">本任务内允许</el-button>
        <el-button size="small" :disabled="pending" @click="decide(false)">拒绝</el-button>
      </div>
    </template>
  </section>
</template>

<style scoped lang="scss">
.command-approval {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
  dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 12px; margin-block: 8px; }
  dt { color: var(--text-muted); }
  dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
  p { margin: 6px 0; }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; }
  .el-button { margin: 0; }
}
</style>
