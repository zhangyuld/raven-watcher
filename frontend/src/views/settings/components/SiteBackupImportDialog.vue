<script setup lang="ts">
import { computed, reactive } from 'vue'
import type { SiteBackupModule, SiteBackupPreview, SiteBackupSelection } from '@/api/desktop/siteBackupTypes'

/** The authenticated preview belongs to the backup panel. */
const props = defineProps<{ preview: SiteBackupPreview }>()
/** The panel owns confirmation, dismissal and native calls. */
const emit = defineEmits<{ confirm: [selection: SiteBackupSelection]; cancel: [] }>()

/** Restore choices remain local to the open dialog. */
interface ImportForm { mode: 'whole' | 'modules'; source: string; target: string; modules: SiteBackupModule[] }
const form = reactive<ImportForm>({ mode: 'whole', source: '', target: '', modules: [] })
const sources = computed(() => props.preview.accounts.filter(account => account.ready))
const canSubmit = computed(() => form.mode === 'whole' || Boolean(form.source && form.target && form.modules.length))
const modules: { id: SiteBackupModule; label: string; includes: SiteBackupModule[] }[] = [
  { id: 'settings', label: '模型与业务设置（含人格、模型密钥）', includes: ['settings'] },
  { id: 'chat', label: '对话与附件、记忆与认知图谱', includes: ['chat', 'memory'] },
  { id: 'knowledge', label: '知识库（含文件与索引）', includes: ['knowledge'] },
  { id: 'tools', label: '工具与技能（含技能开关）', includes: ['tools'] },
  { id: 'workspaces', label: '应用管理的工作区文件', includes: ['workspaces'] },
]

/** Submit the selected scope with the authenticated preview token. */
function confirm(): void {
  if (!canSubmit.value) return
  const token = props.preview.token
  emit('confirm', form.mode === 'whole' ? { token, mode: 'whole' } : {
    token, mode: 'modules', source: form.source, target: form.target,
    modules: modules.filter(module => form.modules.includes(module.id)).flatMap(module => module.includes),
  })
}

/** Treat all native dialog dismissals as a cancellation. */
function updateVisible(visible: boolean): void {
  if (!visible) emit('cancel')
}
</script>

<template>
  <el-dialog :model-value="true" title="导入数据备份" width="min(600px, 94vw)" append-to-body
    :close-on-click-modal="false" @update:model-value="updateVisible">
    <p>来源版本 {{ preview.version }} · {{ new Date(preview.createdAt).toLocaleString() }}</p>
    <p class="accounts">备份账号：{{ preview.accounts.map(account => account.username).join('、') }}</p>
    <el-form label-position="top" @submit.prevent="confirm">
      <el-form-item label="恢复方式">
        <el-radio-group v-model="form.mode">
          <el-radio value="whole">整站恢复</el-radio>
          <el-radio value="modules" :disabled="!preview.targets.length || !sources.length">按模块恢复</el-radio>
        </el-radio-group>
      </el-form-item>
      <p v-if="!preview.targets.length">请先登录目标账号初始化数据，再按模块恢复。</p>
      <p v-if="form.mode === 'whole'">将覆盖本机全部账号和业务数据。恢复后请使用备份中的账号重新登录。</p>
      <template v-else>
        <el-form-item label="来源账号">
          <el-select v-model="form.source" placeholder="选择备份中的账号" aria-label="来源账号">
            <el-option v-for="account in sources" :key="account.id" :value="account.id" :label="account.username" />
          </el-select>
        </el-form-item>
        <el-form-item label="目标账号">
          <el-select v-model="form.target" placeholder="选择本机账号" aria-label="目标账号">
            <el-option v-for="account in preview.targets" :key="account.id" :value="account.id" :label="account.username" />
          </el-select>
        </el-form-item>
        <el-form-item label="覆盖模块">
          <el-checkbox-group v-model="form.modules" class="modules">
            <el-checkbox v-for="module in modules" :key="module.id" :value="module.id">{{ module.label }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <p v-if="form.modules.includes('chat')">对话、记忆和认知图谱共用消息记录，将一并恢复。</p>
        <p>只覆盖目标账号所选模块，保留目标账号和登录凭据。</p>
      </template>
      <p>恢复前会保留回滚副本。</p>
      <el-button @click="emit('cancel')">取消</el-button>
      <el-button type="danger" native-type="submit" :disabled="!canSubmit">确认覆盖并恢复</el-button>
    </el-form>
  </el-dialog>
</template>

<style scoped lang="scss">
.accounts { overflow-wrap: anywhere; }
.modules {
  display: grid;
  .el-checkbox { margin-right: 0; }
}
</style>
