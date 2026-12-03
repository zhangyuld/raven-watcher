<script setup lang="ts">
import { onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { useSettingsStore } from '@/stores/settings'
import { listRecallScopes, assignRecallScopes, previewRecallScopes, confirmRecallScopes } from '@/api/cognition/recallScopes'
import type { RecallScopeKind, RecallScopePage, RecallScopePreview } from '@/api/cognition/recallScopes'
/** Local classification UI reused by graph and document settings. */
const props = defineProps<{ domain: 'graph' | 'knowledge'; disabled: boolean }>()
/** The settings host owns cross-panel navigation and data refresh. */
const emit = defineEmits<{ busy: [value: boolean]; changed: [] }>()
/** Filters, explicit assignment draft and server-confirmed page. */
interface ScopeState { open: boolean; kind: RecallScopeKind; query: string; unassigned: boolean; loading: boolean; saving: boolean; error: string; result: string; mode: 'persona' | 'shared' | 'unknown' | 'inherit'; owners: string[]; selected: string[]; page: RecallScopePage; preview: RecallScopePreview | null }
const state = reactive<ScopeState>({ open: false, kind: props.domain === 'graph' ? 'entity' : 'library', query: '', unassigned: false, loading: false, saving: false, error: '', result: '', mode: 'persona', owners: [], selected: [], page: { items: [], total: 0, page: 1, page_size: 50 }, preview: null })
const settings = useSettingsStore()
const previewOpen = ref(false)
let generation = 0
/** Ignore stale filters and clear previous row selections on every new page. */
async function load(page = 1): Promise<void> {
  const ticket = ++generation
  state.loading = true; state.error = ''; state.selected = []
  try { const result = await listRecallScopes({ kind: state.kind, query: state.query, page, unassigned: state.unassigned }); if (ticket === generation) state.page = result }
  catch (error) { if (ticket === generation) state.error = String(error) }
  finally { if (ticket === generation) state.loading = false }
}
/** Resolve durable owner IDs without guessing from resource names. */
function label(owners: string[] | null): string {
  if (owners === null) return props.domain === 'graph' ? '待补齐' : '待维护（不自动召回）'
  if (!owners.length) return '通用'
  return owners.map(id => settings.settings?.personas.find(persona => persona.id === id)?.name ?? `已移除人格 ${id}`).join('、')
}
/** Confirm a batch because shared scope makes selected data available to all personas. */
async function save(): Promise<void> {
  if (!state.selected.length || state.saving || props.disabled) return
  if (state.mode === 'persona' && !state.owners.length) { state.error = '请选择归属人格'; return }
  try { await ElMessageBox.confirm(`将选中的 ${state.selected.length} 条记录设为${state.mode === 'shared' ? '通用（所有人格可召回）' : state.mode === 'unknown' ? '待维护（停止自动召回）' : state.mode === 'inherit' ? '继承知识库归属' : label(state.owners)}？`, '确认检索归属', { confirmButtonText: '保存归属', cancelButtonText: '取消' }) } catch { return }
  state.saving = true; emit('busy', true); state.error = ''
  try { const result = await assignRecallScopes({ kind: state.kind, identities: [...state.selected], owners: state.mode === 'shared' ? [] : state.mode === 'unknown' ? null : [...state.owners], inherit: state.mode === 'inherit' }); state.result = `已更新 ${result.updated} 条归属，无需重建向量索引`; await load(); emit('changed') }
  catch (error) { state.error = String(error) }
  finally { state.saving = false; emit('busy', false) }
}
/** Prepare source-backed legacy assignments without writing them. */
async function preview(): Promise<void> {
  state.loading = true; state.error = ''; state.preview = null
  try { state.preview = await previewRecallScopes(); previewOpen.value = true }
  catch (error) { state.error = String(error) }
  finally { state.loading = false }
}
/** Publish only the exact, revalidated backfill proposal. */
async function confirm(): Promise<void> {
  if (!state.preview || state.saving) return
  state.saving = true; emit('busy', true); state.error = ''
  try { const result = await confirmRecallScopes({ previewId: state.preview.preview_id }); state.result = `已补齐 ${result.updated} 条归属；其余待维护记录需人工设置`; previewOpen.value = false; await load(); emit('changed') }
  catch (error) { state.error = String(error) }
  finally { state.saving = false; emit('busy', false) }
}
watch(() => state.open, open => { if (open) void load() })
watch(() => state.kind, kind => { if (kind !== 'document' && state.mode === 'inherit') state.mode = 'persona' })
onBeforeUnmount(() => { generation++ })
</script>
<template>
  <div class="recall-scope-manager">
    <el-button :disabled="disabled || state.saving" @click="state.open = true">检索归属维护</el-button>
    <el-drawer v-model="state.open" title="检索归属维护" size="min(720px, 94vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false" :show-close="!state.saving">
    <section class="recall-scope-content">
      <p class="muted">自动检索只读取当前人格和通用资料。旧数据无法可靠判断归属时进入待维护；共享前请核验内容。图谱关系及两端实体都需要匹配归属。</p>
      <div class="scope-controls">
        <el-select v-model="state.kind" :disabled="state.saving || disabled" aria-label="归属资源类型" @change="load()"><template v-if="domain === 'graph'"><el-option label="实体" value="entity" /><el-option label="关系" value="relation" /></template><template v-else><el-option label="知识库默认归属" value="library" /><el-option label="文档归属覆盖" value="document" /></template></el-select>
        <el-input v-model="state.query" placeholder="按名称筛选归属记录" :disabled="state.saving" @keyup.enter="load()" /><el-button :disabled="state.saving || state.loading" @click="load()">查询</el-button>
        <el-checkbox v-model="state.unassigned" :disabled="state.saving" @change="load()">只看待维护</el-checkbox>
        <el-button v-if="domain === 'graph'" :disabled="disabled || state.saving || state.loading" @click="preview">预览旧数据归属补齐</el-button>
      </div>
      <p v-if="state.loading">正在读取归属…</p><p v-if="state.error" class="error" role="alert">{{ state.error }}</p><p v-if="state.result" role="status">{{ state.result }}</p>
      <div v-if="!state.loading" class="scope-rows"><el-checkbox v-for="item in state.page.items" :key="item.id" :model-value="state.selected.includes(item.id)" :disabled="state.saving || disabled" @change="$event ? state.selected.push(item.id) : state.selected.splice(state.selected.indexOf(item.id), 1)"><span>{{ item.label }}</span><small>{{ state.kind === 'entity' ? ' · ' : ' ' }}{{ item.inherited ? '继承：' : '' }}{{ label(item.owners) }}</small></el-checkbox><p v-if="!state.page.total" class="muted">暂无匹配记录。</p></div>
      <div class="scope-controls"><el-button :disabled="state.loading || state.saving || !state.page.items.length" @click="state.selected = state.page.items.map(item => item.id)">选择本页</el-button><span>已选 {{ state.selected.length }} 条 / 共 {{ state.page.total }} 条</span><el-button :disabled="state.page.page <= 1 || state.loading || state.saving" @click="load(state.page.page - 1)">上一页</el-button><el-button :disabled="state.page.page * 50 >= state.page.total || state.loading || state.saving" @click="load(state.page.page + 1)">下一页</el-button></div>
      <div class="scope-controls"><el-select v-model="state.mode" aria-label="归属方式" :disabled="state.saving"><el-option label="指定人格" value="persona" /><el-option label="通用" value="shared" /><el-option v-if="domain !== 'graph'" label="待维护" value="unknown" /><el-option v-if="state.kind === 'document'" label="继承知识库" value="inherit" /></el-select><el-select v-if="state.mode === 'persona'" v-model="state.owners" multiple :disabled="state.saving" aria-label="归属人格"><el-option v-for="persona in settings.settings?.personas ?? []" :key="persona.id" :label="persona.name" :value="persona.id" /></el-select><el-button type="primary" :loading="state.saving" :disabled="disabled || !state.selected.length || state.loading" @click="save">保存所选归属</el-button></div>
    </section>
    <template #footer><div class="management-drawer-footer"><el-button :disabled="state.saving" @click="state.open = false">关闭</el-button></div></template>
    </el-drawer>
    <el-dialog v-model="previewOpen" title="旧图谱归属补齐预览" width="min(760px, 94vw)" append-to-body :close-on-click-modal="!state.saving" :close-on-press-escape="!state.saving" :show-close="!state.saving">
      <p>仅补齐原始来源明确且一致的归属；不会根据实体名称猜测。无法判断的记录继续待维护。</p><p v-if="state.error" class="error">{{ state.error }}</p>
      <el-table :data="state.preview?.items ?? []" max-height="360"><el-table-column prop="label" label="记录" /><el-table-column label="拟归属"><template #default="{ row }">{{ label(row.owners) }}</template></el-table-column></el-table>
      <template #footer><el-button :disabled="state.saving" @click="previewOpen = false">取消</el-button><el-button type="primary" :disabled="!state.preview?.items.length || disabled" :loading="state.saving" @click="confirm">确认补齐</el-button></template>
    </el-dialog>
  </div>
</template>
<style scoped lang="scss">
.recall-scope-content { min-width: 0; .scope-controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 12px 0; .el-select, .el-input { width: 230px; } .el-button { margin-left: 0; } } .scope-rows { max-height: 360px; overflow: auto; .el-checkbox { display: flex; margin: 0; min-height: 30px; height: auto; :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; } small { color: var(--text-muted); margin-left: 8px; } } } }
</style>
