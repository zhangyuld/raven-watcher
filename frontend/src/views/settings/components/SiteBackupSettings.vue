<script setup lang="ts">
import { onBeforeUnmount, reactive, ref } from 'vue'
import { cancelSiteBackup, exportSiteBackup, importSiteBackup, previewSiteBackup } from '@/api/desktop/backup'
import type { SiteBackupPreview, SiteBackupSelection } from '@/api/desktop/siteBackupTypes'
import SiteBackupImportDialog from './SiteBackupImportDialog.vue'

/** Notify the enclosing settings panel while a native operation is in progress. */
const emit = defineEmits<{ busy: [value: boolean] }>()
/** Available administrator actions, serialized across the panel. */
type BackupAction = 'export' | 'preview' | 'import'
/** Wails keeps migration passwords in an ephemeral form. */
interface BackupPasswordState { action: Exclude<BackupAction, 'import'>; password: string; confirmation: string; error: string }
const passwordOpen = ref(false)
const passwordForm = reactive<BackupPasswordState>({ action: 'export', password: '', confirmation: '', error: '' })
const busy = ref<BackupAction | null>(null)
const error = ref('')
const result = ref('')
const preview = ref<SiteBackupPreview | null>(null)
let disposed = false

/** Drop a cancelled preview in both the panel and the native host. */
function discardPreview(): void {
  const token = preview.value?.token
  preview.value = null
  if (token) void cancelSiteBackup(token).catch(() => {})
}

onBeforeUnmount(() => { disposed = true; discardPreview() })

/** Keep export and restore mutually exclusive until the native workflow finishes. */
async function run(action: 'export' | 'preview', password: string): Promise<void>
async function run(action: 'import', selection: SiteBackupSelection): Promise<void>
async function run(action: BackupAction, input: string | SiteBackupSelection): Promise<void> {
  if (busy.value) return
  busy.value = action
  emit('busy', true)
  error.value = ''
  result.value = ''
  try {
    if (action === 'import' && typeof input !== 'string') {
      result.value = (await importSiteBackup(input))?.message ?? ''
    } else if (typeof input === 'string' && action === 'export') {
      result.value = (await exportSiteBackup(input))?.message ?? ''
    } else if (typeof input === 'string') {
      const value = await previewSiteBackup(input)
      if (disposed && value) await cancelSiteBackup(value.token)
      else preview.value = value
    }
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : String(failure)
  } finally {
    busy.value = null
    emit('busy', false)
  }
}

/** Open the selected backup action's password form. */
function begin(action: BackupPasswordState['action']): void {
  passwordForm.action = action
  resetPassword()
  passwordOpen.value = true
}

/** Close the dialog before the service begins the confirmed restore. */
function restore(selection: SiteBackupSelection): void {
  preview.value = null
  void run('import', selection)
}

/** Clear migration passwords when the form closes. */
function resetPassword(): void {
  passwordForm.password = ''
  passwordForm.confirmation = ''
  passwordForm.error = ''
}

/** Check length and confirmation before passing the password to the desktop. */
function submitPassword(): void {
  const { action, password, confirmation } = passwordForm
  if (password.length < 12 || password.length > 1024) {
    passwordForm.error = '迁移密码需为 12–1024 个字符'
    return
  }
  if (action === 'export' && password !== confirmation) {
    passwordForm.error = '两次输入的密码不一致'
    return
  }
  passwordOpen.value = false
  resetPassword()
  void run(action, password)
}
</script>

<template>
  <section class="general-section" aria-label="数据备份">
    <h3>数据备份</h3>
    <p class="muted">备份包含所有账号、聊天、模型密钥和业务文件。备份与恢复期间服务会短暂停止，请先完成正在运行的任务。</p>
    <div class="backup-actions">
      <el-button type="primary" :loading="busy === 'export'" :disabled="busy !== null" @click="begin('export')">全量导出</el-button>
      <el-button :loading="busy === 'preview' || busy === 'import'" :disabled="busy !== null" @click="begin('preview')">导入备份</el-button>
    </div>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="result" role="status">{{ result }}</p>
    <SiteBackupImportDialog v-if="preview" :preview="preview" @confirm="restore" @cancel="discardPreview" />
    <el-dialog v-model="passwordOpen" width="min(460px, 92vw)" append-to-body
      :title="passwordForm.action === 'export' ? '设置迁移密码' : '输入迁移密码'" @closed="resetPassword">
      <el-form label-position="top" @submit.prevent="submitPassword">
        <el-form-item label="迁移密码">
          <el-input v-model="passwordForm.password" aria-label="迁移密码" type="password" maxlength="1024"
            :autocomplete="passwordForm.action === 'export' ? 'new-password' : 'current-password'" />
        </el-form-item>
        <el-form-item v-if="passwordForm.action === 'export'" label="确认迁移密码">
          <el-input v-model="passwordForm.confirmation" aria-label="确认迁移密码" type="password" maxlength="1024" autocomplete="new-password" />
        </el-form-item>
        <p v-if="passwordForm.error" role="alert" class="error">{{ passwordForm.error }}</p>
        <el-button @click="passwordOpen = false">取消</el-button>
        <el-button type="primary" native-type="submit">继续</el-button>
      </el-form>
    </el-dialog>
  </section>
</template>

<style scoped lang="scss">
.backup-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  .el-button { margin: 0; }
}
</style>
