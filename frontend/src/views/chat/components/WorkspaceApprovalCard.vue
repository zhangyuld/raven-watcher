<script setup lang="ts">
import { ref } from 'vue'
import { decideWorkspace } from '@/api/chat/workspace'
import { webClient } from '@/api/desktop/browser'
import { useAccountStore } from '@/stores/account'
import { workspaceOperationLabels } from '../utils/workspaceLabels'
import type { WorkspaceApproval, WorkspaceDecision } from '@/types/chat'

/** Live approval bound to a single waiting batch in the current run. */
const props = defineProps<{ approval: WorkspaceApproval; identity: string }>()
const account = useAccountStore()
const selected = ref<number[]>([])
const directories = ref<number[]>([])
const sending = ref(false)
const error = ref('')
/** Select one file without implicitly authorizing its containing directory. */
function toggleTarget(index: number, enabled: boolean): void {
  selected.value = enabled ? [...selected.value, index] : selected.value.filter(value => value !== index)
  if (!enabled) directories.value = directories.value.filter(value => value !== index)
}

/** Opt into a parent directory for this same operation only. */
function toggleDirectory(index: number, enabled: boolean): void {
  directories.value = enabled ? [...directories.value, index] : directories.value.filter(value => value !== index)
}

/** Submit exact paths unless the user explicitly opted into their parent directory. */
async function decide(mode: WorkspaceDecision['mode']): Promise<void> {
  if (sending.value) return
  error.value = ''
  sending.value = true
  try {
    await decideWorkspace({ runId: props.approval.run_id, identity: props.identity, decision: {
      mode, selected: mode === 'deny' ? [] : selected.value,
      directories: mode === 'deny' ? [] : directories.value.filter(index => selected.value.includes(index)),
    } })
  } catch (reason) { error.value = String(reason); sending.value = false }
}
</script>
<template>
  <section class="workspace-approval" aria-label="工作区审批">
    <strong>{{ approval.remote ? '远程任务工作区审批' : '工作区审批' }}</strong>
    <p>{{ approval.reason }}</p>
    <p v-if="!account.state.account?.admin || (webClient && !approval.python_export)">请在主程序用管理员账号打开同一会话处理。</p>
    <template v-else>
      <div>
        <div v-for="(target, index) in approval.targets" :key="index" class="approval-target">
          <el-checkbox :model-value="selected.includes(index)" :disabled="sending" @change="toggleTarget(index, $event === true)">
            {{ workspaceOperationLabels[target.operation] }} · {{ target.path }}
          </el-checkbox>
          <el-checkbox v-if="!approval.python_export" :model-value="directories.includes(index)" :disabled="sending || !selected.includes(index)" @change="toggleDirectory(index, $event === true)">
            同类操作覆盖目录及子目录 · {{ target.directory }}
          </el-checkbox>
        </div>
      </div>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div class="approval-actions">
        <el-button v-if="approval.targets.length" type="primary" size="small" :disabled="sending || !selected.length" @click="decide('task')">{{ approval.python_export ? '仅本次写入' : '仅本次任务' }}</el-button>
        <el-button v-if="approval.targets.length && !approval.python_export" size="small" :disabled="sending || !selected.length" @click="decide('remember')">后续自动同意</el-button>
        <el-button size="small" :disabled="sending" @click="decide('deny')">跳过并继续</el-button>
      </div>
    </template>
  </section>
</template>
<style scoped lang="scss">
.workspace-approval {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
  p { margin: 4px 0 8px; }
  .approval-target {
    display: flex;
    flex-direction: column;
    padding-block: 4px;
    border-top: 1px solid var(--line);
    .el-checkbox { height: auto; min-height: 26px; margin: 0; white-space: normal; overflow-wrap: anywhere; }
    .el-checkbox + .el-checkbox { margin-inline-start: 16px; }
  }
  .approval-actions { display: flex; flex-wrap: wrap; gap: 8px; }
  .el-button { margin: 0; }
}
</style>
