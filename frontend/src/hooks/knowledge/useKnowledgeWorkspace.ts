import { computed, nextTick, onBeforeUnmount, onMounted, reactive, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import * as api from '@/api/knowledge'
import { listModels } from '@/api/settings'
import { useSettingsStore } from '@/stores/settings'
import type { KnowledgeState, KnowledgeLibrary, KnowledgeScanItem } from '@/types/knowledge'
import { openKnowledgeFolder } from '@/api/desktop/knowledge'

/** Workspace host callbacks keep settings draft protection independent of other tabs. */
interface WorkspaceHost { dirty(value: boolean): void; busy(value: boolean): void }
/** Own knowledge drafts, scoped lists, confirmed deletion and durable task polling. */
export function useKnowledgeWorkspace(host: WorkspaceHost) {
  const settings = useSettingsStore()
  const state = reactive<KnowledgeState>({ highlightedId: '', folders: null, libraries: [], documents: [], jobs: [], selectedId: '', draft: { connection_id: '', model: '', consent: false, dimension: 0, fingerprint: '' }, loading: true, busy: false, error: '', result: '', groups: [] })
  let baseline = '', timer: ReturnType<typeof setTimeout> | undefined, disposed = false, generation = 0
  const selected = computed(() => state.libraries.find(item => item.id === state.selectedId))
  watch(() => JSON.stringify(state.draft), value => host.dirty(!!baseline && value !== baseline))
  watch(() => state.busy, value => host.busy(value))

  /** Read collection lists without applying stale responses after selection changes. */
  async function refreshSources(): Promise<void> {
    const identity = state.selectedId, revision = ++generation
    if (!identity) { state.documents = []; state.jobs = []; return }
    const [documents, jobs, folders, libraries] = await Promise.all([api.listDocuments(identity), api.listJobs(identity), api.getKnowledgeFolders(), api.listLibraries()])
    if (disposed || revision !== generation || identity !== state.selectedId) return
    state.documents = documents; state.jobs = jobs; state.folders = folders; state.libraries = libraries
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => { void refreshSources().catch(error => { state.error = String(error) }) }, 2000)
  }
  /** Refresh metadata and retain a still-valid collection selection. */
  async function refresh(): Promise<void> {
    state.libraries = await api.listLibraries()
    if (!state.libraries.some(item => item.id === state.selectedId)) state.selectedId = state.libraries[0]?.id ?? ''
    await refreshSources()
  }
  /** Run an editor action with local feedback and route-leave busy protection. */
  async function operate(action: () => Promise<void>): Promise<void> {
    if (state.busy) return
    state.busy = true; state.error = ''; state.result = ''
    try { await action() }
    catch (error) { state.error = String(error) }
    finally { state.busy = false }
  }
  /** Restore configuration and sources; initialization failures can be retried. */
  async function load(): Promise<void> {
    state.loading = true
    await operate(async () => { state.draft = await api.getEmbedding(); baseline = JSON.stringify(state.draft); host.dirty(false); await refresh() })
    state.loading = false
  }
  /** Test or commit the current draft without changing chat activation. */
  async function configure(save: boolean): Promise<void> {
    await operate(async () => {
      if (!state.draft.connection_id || !state.draft.model.trim()) throw new Error('请选择连接方案并填写向量模型 ID')
      if (save) { state.draft = await api.saveEmbedding(state.draft); baseline = JSON.stringify(state.draft); host.dirty(false); state.result = state.draft.consent ? '向量配置已保存；不兼容的资料需重建索引。' : '已停止使用在线 Embedding，已有资料保留。'; await refreshSources() }
      else { const result = await api.testEmbedding(state.draft); state.result = `${result.message}，维度 ${result.dimension}` }
    })
  }
  /** Fetch provider-reported grouped IDs; capability is verified by the embedding test. */
  async function models(): Promise<void> {
    await operate(async () => {
      const connection = settings.settings?.connections.find(item => item.id === state.draft.connection_id)
      if (!connection) throw new Error('请先选择连接方案')
      state.groups = []
      try {
        state.groups = await listModels({ connection })
        const count = state.groups.reduce((total, group) => total + group.models.length, 0)
        state.result = count ? `已获取 ${count} 个模型，请选择支持 Embedding 的模型并测试连接。` : '服务未返回模型，也可手动输入 Embedding 模型 ID 后测试连接。'
      } catch (error) { throw new Error(`${String(error)}；也可手动输入 Embedding 模型 ID 后测试连接。`) }
    })
  }
  /** Create or rename with the current collection name prefilled. */
  async function editLibrary(library?: KnowledgeLibrary): Promise<void> {
    let name: string
    try { const result = await ElMessageBox.prompt('输入知识库名称', library ? '重命名知识库' : '新建知识库', { inputValue: library?.name ?? '', inputValidator: value => !!value?.trim() && value.trim().length <= 80 || '请输入 1～80 字符', confirmButtonText: '保存', cancelButtonText: '取消' }); name = result.value.trim() }
    catch { return }
    await operate(async () => { const value = library ? await api.updateLibrary({ ...library, name }) : await api.createLibrary({ name, is_default: false }); state.selectedId = value.id; await refresh() })
  }
  /** Persist default participation immediately without overwriting the embedding draft. */
  async function setDefault(value: boolean): Promise<void> {
    const library = selected.value
    if (library) await operate(async () => { await api.updateLibrary({ ...library, is_default: value }); await refresh() })
  }
  /** Confirm a destructive action against an explicit user-visible target. */
  async function remove(identity: string, collection = false): Promise<void> {
    try { await ElMessageBox.confirm(collection ? '删除知识库及全部资料、索引？历史引用将显示来源失效。' : '删除资料及全部版本、索引？历史引用将显示来源失效。', '确认删除', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' }) }
    catch { return }
    await operate(async () => { if (collection) await api.deleteLibrary(identity); else await api.deleteDocument(identity); await refresh() })
  }
  /** Import several files or explicitly update one source, preserving failures for retry. */
  async function upload(files: File[], documentId?: string): Promise<void> {
    await operate(async () => {
      let duplicates = 0
      try {
        for (const file of files) { const result = await api.importDocument({ libraryId: state.selectedId, file, documentId }); if (result.duplicate) duplicates++ }
        state.result = duplicates ? `已跳过 ${duplicates} 个重复文件。` : '文件已复制到知识目录。'
        state.result += state.folders?.rebuild_required ? '向量模型已变化，请点击更新全部知识库。' : state.folders?.ready ? '正在后台建立索引。' : '等待保存并授权 Embedding 配置后自动建立索引。'
      } finally { await refresh() }
    })
  }
  /** Apply a task action and refresh its server-authoritative status. */
  async function task(action: 'retry' | 'cancel' | 'rebuild' | 'dismiss', identity: string): Promise<void> {
    await operate(async () => { if (action === 'dismiss') await api.dismissJob({ id: identity }); else if (action === 'retry') await api.retryJob(identity); else if (action === 'cancel') await api.cancelJob(identity); else await api.rebuildDocument(identity); await refreshSources() })
  }
  /** Run one directory or batch action and publish its authoritative progress. */
  async function folderAction(action: 'scan' | 'rebuild' | 'cancel' | 'toggle', enabled = true): Promise<void> {
    if (action === 'rebuild') {
      try { await ElMessageBox.confirm('使用当前向量模型重新处理两类目录中的全部支持文件？资料片段将发送到已授权的 Embedding 服务。', '更新全部知识库', { confirmButtonText: '开始更新', cancelButtonText: '取消' }) } catch { return }
    }
    await operate(async () => {
      state.folders = action === 'scan' ? await api.scanKnowledgeFolders() : action === 'rebuild' ? await api.rebuildAllKnowledge() : action === 'cancel' ? await api.cancelKnowledgeRebuild() : await api.saveKnowledgeScanning({ enabled })
      if (action === 'scan') {
        const counts = state.folders.scan?.counts
        state.result = `扫描完成：发现 ${counts?.found ?? 0} 份，新增 ${counts?.added ?? 0}、更新 ${counts?.updated ?? 0}、未变化 ${counts?.unchanged ?? 0}、跳过 ${counts?.skipped ?? 0}、等待稳定 ${counts?.deferred ?? 0}、移除 ${counts?.removed ?? 0}。`
      }
      await refresh()
    })
  }
  /** Open a known root or collection folder in the system file manager. */
  async function openFolder(identity: string): Promise<void> { await operate(() => openKnowledgeFolder({ identity })) }
  /** Reveal an observed file through its owning collection without opening arbitrary filesystem paths. */
  async function locateFile(item: KnowledgeScanItem): Promise<void> {
    await operate(async () => {
      state.highlightedId = ''
      state.libraries = await api.listLibraries()
      if (!item.locatable || !state.libraries.some(library => library.id === item.library_id)) throw new Error('该资料或知识库已移除，请重新扫描')
      state.selectedId = item.library_id
      await nextTick()
      await refreshSources()
      if (!state.documents.some(document => document.id === item.document_id)) throw new Error('未找到对应资料，请重新扫描')
      state.highlightedId = item.document_id
    })
  }
  watch(() => state.selectedId, () => { state.highlightedId = ''; state.documents = []; state.jobs = []; if (timer) clearTimeout(timer); void refreshSources().catch(error => { state.error = String(error) }) })
  watch(() => state.draft.connection_id, () => { state.groups = [] })
  onMounted(load)
  onBeforeUnmount(() => { disposed = true; generation++; if (timer) clearTimeout(timer); host.dirty(false); host.busy(false) })
  return { state, selected, settings, load, refreshSources, configure, models, editLibrary, setDefault, remove, upload, task, folderAction, openFolder, locateFile }
}
