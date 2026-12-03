<script setup lang="ts">
import type { KnowledgeFolders, KnowledgeScanItem } from '@/types/knowledge'
import KnowledgeScanReport from './KnowledgeScanReport.vue'
/** Saved roots and background work, separate from the unsaved embedding editor. */
defineProps<{ folders: KnowledgeFolders; busy: boolean; hidePaths?: boolean }>()
/** Directory management and explicit batch operations are owned by the workspace hook. */
defineEmits<{ locate: [item: KnowledgeScanItem]; open: [identity: string]; scan: []; rebuild: []; cancel: []; toggle: [enabled: boolean] }>()
const labels = { idle: '未开始', running: '更新中', completed: '已完成', failed: '部分失败', cancelled: '已取消', interrupted: '上次运行中断' }
</script>
<template>
  <section class="folder-controls panel" aria-label="知识目录">
    <h2>知识目录</h2>
    <template v-if="!hidePaths">
      <div class="folder-path"><strong>系统内置</strong><code>{{ folders.system_path }}</code><el-button text :disabled="busy" @click="$emit('open', 'system')">打开文件夹</el-button></div>
      <div class="folder-path"><strong>用户自定义</strong><code>{{ folders.user_path }}</code><el-button text :disabled="busy" @click="$emit('open', 'user')">打开文件夹</el-button></div>
      <p v-if="folders.development_user_path" class="muted development-source">开发源：<code>{{ folders.development_user_path }}</code>，扫描时同步至用户目录；目标文件缺失会恢复，本地独立修改会保留，冲突见扫描提示。</p>
    </template>
    <p class="muted">两类目录均递归扫描子文件夹；上传会复制到所选知识库目录。支持文档、Markdown、表格及文字型 PDF，跳过图片、音视频。</p>
    <div class="controls"><el-switch :model-value="folders.enabled" :disabled="busy" aria-label="自动扫描知识目录" @update:model-value="$emit('toggle', !!$event)" /><span>自动扫描</span><el-button :disabled="busy" @click="$emit('scan')">立即扫描</el-button><el-button type="primary" :disabled="busy || !folders.ready || folders.batch.status === 'running'" @click="$emit('rebuild')">更新全部知识库</el-button><el-button v-if="folders.batch.status === 'running'" :disabled="busy" @click="$emit('cancel')">取消全部更新</el-button></div>
    <p v-if="!folders.ready" class="muted">等待有效的 Embedding 配置和授权；文件仍会扫描保存，不发送向量请求。</p>
    <p v-else-if="folders.rebuild_required" class="muted">向量空间已更换或全部更新尚未完成，自动向量化暂停，请点击更新全部知识库。</p>
    <p class="muted">待入库 {{ folders.pending }} 份<span v-if="folders.scanned_at"> · 最近扫描 {{ new Date(folders.scanned_at).toLocaleString() }}</span></p>
    <KnowledgeScanReport v-if="folders.last_manual?.scanned_at || folders.scan?.scanned_at" :report="(folders.last_manual ?? folders.scan)!" :title="folders.last_manual ? '最近手动扫描' : '最近扫描结果'" :busy="busy" @locate="$emit('locate', $event)" />
    <KnowledgeScanReport v-if="folders.last_change?.scanned_at" :report="folders.last_change" title="最近文件变化" :busy="busy" changes-only @locate="$emit('locate', $event)" />
    <p v-if="folders.batch.status !== 'idle'" class="muted">全部更新：{{ labels[folders.batch.status] }} · 完成 {{ folders.batch.completed }}/{{ folders.batch.total }} · 失败 {{ folders.batch.failed }}</p>
    <el-progress v-if="folders.batch.status === 'running'" :percentage="folders.batch.total ? Math.round((folders.batch.completed + folders.batch.failed) / folders.batch.total * 100) : 0" />
    <p v-if="folders.error || folders.batch.error" class="error">{{ folders.error || folders.batch.error }}</p>
    <details v-if="folders.issues.length" open><summary class="muted">扫描提示（{{ folders.issues.length }}）</summary><p v-for="(issue, index) in folders.issues" :key="index" class="muted">{{ issue.path }}：{{ issue.reason }}</p></details>
  </section>
</template>
<style scoped lang="scss">
.folder-controls { .folder-path { display: flex; align-items: center; gap: 12px; margin: 8px 0; strong { flex-shrink: 0; font-size: 13px; } code { flex: 1; min-width: 0; overflow-wrap: anywhere; font-size: 12px; } } .controls { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; :deep(.el-button) { margin: 0; } } }
</style>
