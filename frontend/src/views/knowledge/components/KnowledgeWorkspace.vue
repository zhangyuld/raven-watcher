<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import type { KnowledgeScanItem } from '@/types/knowledge'
import { useKnowledgeWorkspace } from '@/hooks/knowledge/useKnowledgeWorkspace'
import EmbeddingForm from './EmbeddingForm.vue'
import KnowledgeFolderControls from './KnowledgeFolderControls.vue'
import { remoteDesktop } from '@/api/desktop/browser'
import DocumentList from './DocumentList.vue'
import IndexJobs from './IndexJobs.vue'
import SourcePreview from './SourcePreview.vue'
import RecallScopeManager from '@/views/cognition/components/RecallScopeManager.vue'
import RetrievalTestPanel from '@/views/cognition/components/RetrievalTestPanel.vue'
/** Settings host uses these events to protect unsaved drafts and in-flight actions. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
const scopeBusy = ref(false)
const workspace = useKnowledgeWorkspace({ dirty: (value) => emit('dirty', value), busy: (value) => emit('busy', value || scopeBusy.value) })
const { state, selected, settings } = workspace
const embeddingOpen = ref(false)
const foldersOpen = ref(false)
const jobsOpen = ref(false)
const failedJobs = computed(() => state.jobs.filter(job => job.status === 'failed' || job.status === 'interrupted').length)
const libraryGroups = computed(() => (['system', 'user'] as const).map(kind => ({
  kind,
  label: kind === 'system' ? '系统内置' : '用户自定义',
  items: state.libraries.filter(library => library.kind === kind),
})))
/** Source identity selected solely for the preview drawer. */
const previewId = ref('')
/** Wait for the selected collection to render, then focus the exact observed document row. */
async function locateFile(item: KnowledgeScanItem): Promise<void> {
    await workspace.locateFile(item)
    if (state.highlightedId === item.document_id) foldersOpen.value = false
    await nextTick()
    if (state.highlightedId !== item.document_id) return
    const row = document.querySelector<HTMLElement>(`[data-document-id="${CSS.escape(item.document_id)}"]`)
    row?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    row?.focus({ preventScroll: true })
}
</script>
<template>
  <div class="knowledge-workspace">
    <header class="library-header">
      <h2 class="settings-module-title is-inline">知识库</h2>
      <div class="library-controls">
        <RetrievalTestPanel domain="knowledge" :libraries="state.libraries" />
        <el-button @click="embeddingOpen = true">向量模型设置</el-button>
        <el-button :disabled="!state.folders" @click="foldersOpen = true">扫描与重建</el-button>
        <el-button @click="jobsOpen = true">索引任务<span v-if="failedJobs"> · {{ failedJobs }} 项失败</span></el-button>
        <RecallScopeManager domain="knowledge" :disabled="state.busy" @busy="scopeBusy = $event; emit('busy', $event || state.busy)" @changed="workspace.refreshSources" />
      </div>
    </header>
    <p v-if="state.loading" class="muted" role="status">正在加载…</p>
    <p v-if="state.error" class="error" role="alert">{{ state.error }} <el-button text :disabled="state.busy" @click="workspace.load">重新加载</el-button></p>
    <p v-if="state.result" class="result" role="status">{{ state.result }}</p>
    <div class="library-layout">
      <nav class="library-list" aria-label="知识库列表">
        <section v-for="group in libraryGroups" :key="group.kind">
          <h3>{{ group.label }}</h3>
          <button v-for="library in group.items" :key="library.id" type="button" :disabled="state.busy"
            :aria-current="state.selectedId === library.id ? 'true' : undefined" @click="state.selectedId = library.id">
            <span>{{ library.name }}</span><small>{{ library.document_count }}</small>
          </button>
          <p v-if="!group.items.length" class="muted">暂无知识库</p>
        </section>
        <el-button :disabled="state.busy" @click="workspace.editLibrary()">新建知识库</el-button>
      </nav>
      <section v-if="selected" class="library-documents" aria-label="当前知识库文档">
        <header class="library-header">
          <h3>{{ selected.name }} <small>{{ selected.document_count }} 份资料</small></h3>
          <div class="library-controls">
            <el-button v-if="selected?.kind === 'user'" text :disabled="state.busy" @click="workspace.editLibrary(selected)">重命名</el-button>
            <el-button v-if="!remoteDesktop" text :disabled="state.busy" @click="workspace.openFolder(selected.id)">打开文件夹</el-button>
            <el-button v-if="selected && !['system', 'user'].includes(selected.id)" text :disabled="state.busy" @click="workspace.remove(selected.id, true)">删除知识库</el-button>
          </div>
        </header>
        <p v-if="!remoteDesktop" class="muted library-directory">{{ selected.directory }}</p>
        <el-checkbox :model-value="!!selected.is_default" :disabled="state.busy" @update:model-value="workspace.setDefault(!!$event)">默认检索此知识库</el-checkbox>
        <DocumentList :documents="state.documents" :busy="state.busy" :highlighted-id="state.highlightedId" @upload="workspace.upload" @preview="previewId = $event" @rebuild="workspace.task('rebuild', $event)" @remove="workspace.remove($event)" />
      </section>
      <el-empty v-else-if="!state.loading" description="选择或新建知识库后导入资料" :image-size="64" />
    </div>
    <el-drawer v-model="embeddingOpen" title="向量模型设置" size="min(640px, 94vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false">
      <EmbeddingForm v-if="!state.loading" :draft="state.draft" :profiles="settings.settings?.connections || []" :groups="state.groups" :busy="state.busy" @change="Object.assign(state.draft, $event)" @save="workspace.configure(true)" @test="workspace.configure(false)" @models="workspace.models" />
    <template #footer><div class="management-drawer-footer"><el-button @click="embeddingOpen = false">关闭</el-button></div></template>
    </el-drawer>
    <el-drawer v-model="foldersOpen" title="扫描与重建" size="min(720px, 94vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false">
      <KnowledgeFolderControls v-if="state.folders" :folders="state.folders" :busy="state.busy" :hide-paths="remoteDesktop" @locate="locateFile" @open="workspace.openFolder" @scan="workspace.folderAction('scan')" @rebuild="workspace.folderAction('rebuild')" @cancel="workspace.folderAction('cancel')" @toggle="workspace.folderAction('toggle', $event)" />
    <template #footer><div class="management-drawer-footer"><el-button @click="foldersOpen = false">关闭</el-button></div></template>
    </el-drawer>
    <el-drawer v-model="jobsOpen" title="索引任务" size="min(720px, 94vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false">
      <IndexJobs :jobs="state.jobs" :busy="state.busy" @cancel="workspace.task('cancel', $event)" @retry="workspace.task('retry', $event)" @dismiss="workspace.task('dismiss', $event)" @refresh="workspace.refreshSources" />
    <template #footer><div class="management-drawer-footer"><el-button @click="jobsOpen = false">关闭</el-button></div></template>
    </el-drawer>
    <SourcePreview :document-id="previewId || undefined" @close="previewId = ''" />
  </div>
</template>
<style scoped lang="scss">
.knowledge-workspace {
  .library-header, .library-controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .library-header {
    justify-content: space-between;
    margin-bottom: 12px;
    h2, h3 { margin: 0; }
    small { color: var(--text-muted); font-size: 12px; font-weight: 400; }
  }
  .library-controls .el-button { margin: 0; }
  .library-layout {
    display: grid;
    grid-template-columns: minmax(150px, 215px) minmax(0, 1fr);
    gap: 20px;
    border-top: 1px solid var(--line);
    padding-top: 16px;
  }
  .library-list {
    padding-inline-end: 12px;
    border-inline-end: 1px solid var(--line);
    section { margin-bottom: 16px; }
    h3 { margin: 0 0 6px; color: var(--text-muted); font-size: 12px; font-weight: 500; }
    button:not(.el-button) {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      width: 100%;
      min-height: 36px;
      padding: 6px 9px;
      border: 0;
      border-radius: 8px;
      background: transparent;
      color: var(--text-primary);
      text-align: start;
      cursor: pointer;
      span { min-width: 0; overflow-wrap: anywhere; }
      small { color: var(--text-muted); }
      &:hover { background: var(--surface-muted); }
      &[aria-current='true'] { background: var(--surface-hover); font-weight: 600; }
      &:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
      &:disabled { opacity: .65; cursor: default; }
    }
  }
  .library-documents { min-width: 0; }
  .library-directory { margin: 0 0 8px; overflow-wrap: anywhere; }
  .result { color: var(--el-color-primary); }
  @media (max-width: 767px) {
    .library-layout { grid-template-columns: minmax(0, 1fr); gap: 16px; }
    .library-list {
      padding: 0 0 12px;
      border-inline-end: 0;
      border-bottom: 1px solid var(--line);
      button:not(.el-button) { min-height: 44px; }
    }
  }
}
</style>
