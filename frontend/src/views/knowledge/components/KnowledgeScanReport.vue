<script setup lang="ts">
import type { KnowledgeScanItem, KnowledgeScanReport } from '@/types/knowledge'
/** One retained scan summary; file indexing states are refreshed without replacing the snapshot. */
defineProps<{ report: KnowledgeScanReport; title: string; busy: boolean; changesOnly?: boolean }>()
/** Ask the workspace to select the containing library and reveal its document row. */
defineEmits<{ locate: [item: KnowledgeScanItem] }>()
const actions: Record<KnowledgeScanItem['action'], string> = { added: '新增', updated: '更新', unchanged: '未变化', removed: '已移除', skipped: '跳过', deferred: '等待稳定' }
const states: Record<KnowledgeScanItem['index_status'], string> = { waiting: '等待入库', waiting_configuration: '等待 Embedding 配置', needs_rebuild: '需要重建', pending: '排队中', running: '索引中', completed: '索引完成', failed: '索引失败', cancelled: '已取消', interrupted: '索引中断', missing: '源文件已移除', deleted: '资料已删除', skipped: '未导入' }
</script>
<template>
  <section class="scan-report" :aria-label="title">
    <p class="scan-summary" role="status"><strong>{{ title }}</strong><span v-if="!changesOnly"> · 发现 {{ report.counts.found ?? 0 }} 份</span> · 新增 {{ report.counts.added ?? 0 }} · 更新 {{ report.counts.updated ?? 0 }}<span v-if="!changesOnly"> · 未变化 {{ report.counts.unchanged ?? 0 }} · 跳过 {{ report.counts.skipped ?? 0 }} · 等待稳定 {{ report.counts.deferred ?? 0 }}</span> · 移除 {{ report.counts.removed ?? 0 }}</p>
    <p class="muted">{{ new Date(report.scanned_at).toLocaleString() }}<span v-if="changesOnly"> · 保留最近一次文件变化，不被无变化扫描覆盖</span></p>
    <details>
      <summary>查看{{ changesOnly ? '变化' : '扫描' }}文件（{{ report.detail_total }}）</summary>
      <p v-if="!report.items.length" class="muted">本次未发现文件。</p>
      <p v-if="report.detail_total > report.items.length" class="muted">统计包含全部文件，明细显示前 {{ report.items.length }} 项。</p>
      <div v-for="(item, index) in report.items" :key="`${item.library_id}:${item.path}:${index}`" class="scan-file">
        <div class="file-info"><strong>{{ item.path }}</strong><span class="muted">{{ item.library_name }} · {{ actions[item.action] }} · {{ states[item.index_status] }}</span><span v-if="item.reason || item.index_error" class="muted">{{ item.reason || item.index_error }}</span></div>
        <el-button text :disabled="busy || !item.locatable" @click="$emit('locate', item)">查看文件</el-button>
      </div>
    </details>
  </section>
</template>
<style scoped lang="scss">
.scan-report { border-top: 1px solid var(--line); margin-top: 16px; padding-top: 12px;
  .scan-summary { font-size: 13px; line-height: 1.8; margin: 0; }
  > .muted { margin: 4px 0 8px; }
  summary { font-size: 13px; color: var(--el-color-primary); cursor: pointer; }
  .scan-file { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--line); .file-info { display: flex; flex-direction: column; gap: 4px; min-width: 0; strong { font-size: 13px; overflow-wrap: anywhere; } } :deep(.el-button) { flex-shrink: 0; } }
}
</style>
