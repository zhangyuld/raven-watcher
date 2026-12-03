<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { cancelSiteBackup, cleanRollbackBackups, exportSiteBackup, importSiteBackup, openRollbackBackups, previewSiteBackup } from '@/api/desktop/backup'
import type { SiteBackupPreview, SiteBackupSelection } from '@/api/desktop/siteBackupTypes'
import SiteBackupImportDialog from './SiteBackupImportDialog.vue'

/** Notify the enclosing settings panel while a native operation is in progress. */
const emit = defineEmits<{ busy: [value: boolean] }>()
/** Available administrator actions, serialized across the panel. */
type BackupAction = 'export' | 'preview' | 'import' | 'open' | 'clean'
const busy = ref<BackupAction | null>(null)
const error = ref('')
const result = ref('')
const failed = ref<string[]>([])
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
async function run(action: BackupAction, selection?: SiteBackupSelection): Promise<void> {
  if (busy.value) return
  busy.value = action
  emit('busy', true)
  error.value = ''
  result.value = ''
  failed.value = []
  try {
    if (action === 'open') {
      await openRollbackBackups()
    } else if (action === 'clean') {
      const value = await cleanRollbackBackups()
      failed.value = value.failed
      result.value = value.deleted || value.failed.length
        ? `已清理 ${value.deleted} 份回滚备份，${value.failed.length} 份清理失败。`
        : '没有超过 30 天的回滚备份。'
    } else if (action === 'preview') {
      const value = await previewSiteBackup()
      if (disposed && value) await cancelSiteBackup(value.token)
      else preview.value = value
    } else {
      const value = action === 'export' ? await exportSiteBackup() : selection && await importSiteBackup(selection)
      result.value = value?.message ?? ''
    }
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : String(failure)
  } finally {
    busy.value = null
    emit('busy', false)
  }
}

/** Close the dialog before the service begins the confirmed restore. */
function restore(selection: SiteBackupSelection): void {
  preview.value = null
  void run('import', selection)
}
</script>

<template>
  <section class="general-section" aria-label="数据备份">
    <h3>数据备份</h3>
    <p class="muted">备份包含所有账号、聊天、模型密钥和业务文件。备份与恢复期间服务会短暂停止，请先完成正在运行的任务。</p>
    <div class="backup-actions">
      <el-button type="primary" :loading="busy === 'export'" :disabled="busy !== null" @click="run('export')">全量导出</el-button>
      <el-button :loading="busy === 'preview' || busy === 'import'" :disabled="busy !== null" @click="run('preview')">导入备份</el-button>
      <el-button :loading="busy === 'open'" :disabled="busy !== null" @click="run('open')">打开回滚备份文件夹</el-button>
      <el-button :loading="busy === 'clean'" :disabled="busy !== null" @click="run('clean')">清理备份</el-button>
    </div>
    <p class="muted">清理备份会删除超过 30 天的本地回滚副本。</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="result" role="status">{{ result }}</p>
    <ul v-if="failed.length" class="error">
      <li v-for="item in failed" :key="item">{{ item }}</li>
    </ul>
    <SiteBackupImportDialog v-if="preview" :preview="preview" @confirm="restore" @cancel="discardPreview" />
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
