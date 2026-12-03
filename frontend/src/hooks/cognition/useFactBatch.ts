import { computed, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { applyFactBatch } from '@/api/cognition/factBatch'
import type { CognitionState, FactBatchAction, FactBatchResult, FactKind, GraphEntity, GraphRelation, MemoryFact } from '@/types/cognition'

/** Current page facts share identity and lifecycle fields without losing their domain types. */
export type SelectableFact = MemoryFact | GraphEntity | GraphRelation
/** Page ownership and filter context stay in the existing cognition workspace. */
interface FactBatchOptions { state: CognitionState; kind: () => FactKind | null; records: () => SelectableFact[]; context: () => string; reload: () => Promise<void> }
/** Human-readable choices are shared by the toolbar and the final confirmation. */
export const factBatchLabels: Record<FactBatchAction, string> = { delete: '批量删除', pin: '标记重要', unpin: '取消重要', retain: '设置长久保留', release: '取消长久保留', confirm: '确认候选', reject: '拒绝候选' }

/** Own current-page selection and require a confirmation before every batch mutation. */
export function useFactBatch(options: FactBatchOptions) {
  const selected = ref<string[]>([])
  const records = computed(options.records)
  const all = computed(() => records.value.length > 0 && records.value.every(fact => selected.value.includes(fact.id)))
  const indeterminate = computed(() => selected.value.length > 0 && !all.value)
  const chosen = computed(() => records.value.filter(fact => selected.value.includes(fact.id)))
  const allowed = computed<FactBatchAction[]>(() => {
    if (!chosen.value.length) return []
    const actions: FactBatchAction[] = ['delete', 'pin', 'unpin']
    if (chosen.value.some(fact => fact.status === 'pending')) actions.push('confirm', 'reject')
    if (chosen.value.some(fact => fact.status === 'confirmed' || options.kind() === 'memory' && fact.status === 'expired')) actions.push('retain')
    if (chosen.value.some(fact => fact.retained)) actions.push('release')
    return actions
  })
  /** Clear selection on page, page-size, tab, owner or filter changes. */
  function clear(): void { selected.value = [] }
  watch(options.context, clear, { flush: 'sync' })
  watch(() => options.state.loading, loading => { if (loading && !options.state.busy) clear() }, { flush: 'sync' })
  watch(() => records.value.map(fact => fact.id).join(','), () => { selected.value = selected.value.filter(id => records.value.some(fact => fact.id === id)) }, { flush: 'sync' })
  /** Select only records already visible in this page's response. */
  function toggleAll(enabled: boolean): void { if (!options.state.busy && !options.state.loading) selected.value = enabled ? records.value.map(fact => fact.id) : [] }
  /** Ignore stale row events after a page change or while a confirmation is open. */
  function toggle(id: string, enabled: boolean): void {
    if (options.state.busy || options.state.loading || !records.value.some(fact => fact.id === id)) return
    selected.value = enabled ? [...new Set([...selected.value, id])] : selected.value.filter(value => value !== id)
  }
  /** Snapshot explicit page identities before opening the blocking confirmation dialog. */
  async function execute(action: FactBatchAction): Promise<FactBatchResult | undefined> {
    const kind = options.kind()
    const identities = chosen.value.map(fact => fact.id)
    const names = new Map(chosen.value.map(fact => [fact.id, 'key' in fact ? fact.key : 'name' in fact ? fact.name : `${fact.subject} ${fact.predicate} ${fact.object}`]))
    if (!kind || !identities.length || !allowed.value.includes(action) || options.state.busy || options.state.loading) return
    options.state.busy = true
    try {
      const notice = action === 'delete'
        ? `${kind === 'entity' ? '删除实体会同时删除关联关系。' : kind === 'relation' ? '删除关系不直接删除两端实体。' : ''}将清理失去依据的派生记录和引用，有其他独立来源的事实会保留。此操作无法撤销。`
        : action === 'release' ? '取消独立保护后，失去来源的记录及相关关系可能被清理。'
          : action === 'retain' ? (kind === 'memory' ? '记忆将独立保留，不随原对话删除或因低分自动淘汰；过期内容仍不参与检索。' : '仅已确认记录可设为长久保留；关系同时保护两端实体。')
            : action === 'confirm' ? '仅处理待审候选；冲突记忆保留并列事实，不替换旧值。确认关系会确认其两端待审实体。'
              : action === 'reject' ? '仅拒绝待审候选，已确认事实保持原状。'
                : action === 'pin' ? '选中记录将标记为重要，避免自动淘汰。' : '取消选中记录的重要标记，后续按现有维护规则处理。'
      try { await ElMessageBox.confirm(`对当前页选中的 ${identities.length} 条记录执行“${factBatchLabels[action]}”？${notice}`, factBatchLabels[action], { confirmButtonText: '确认执行', cancelButtonText: '取消', type: 'warning', closeOnClickModal: false }) }
      catch { return }
      options.state.error = ''; options.state.result = ''
      const result = await applyFactBatch({ kind, action, identities })
      const failed = new Set(result.failed.map(item => item.id))
      selected.value = identities.filter(id => failed.has(id))
      await options.reload()
      selected.value = selected.value.filter(id => records.value.some(fact => fact.id === id))
      options.state.result = `${factBatchLabels[action]}：成功 ${result.succeeded.length} 条，跳过 ${result.skipped.length} 条，失败 ${result.failed.length} 条。`
      if (result.skipped.length) options.state.result += [...new Set(result.skipped.map(item => item.reason))].join('；')
      const reasons = result.failed.map(item => `${names.get(item.id) ?? item.id}：${item.reason}`)
      if (reasons.length) options.state.error = [options.state.error, ...reasons].filter(Boolean).join('；')
      return result
    } catch (error) { options.state.error = String(error) }
    finally { options.state.busy = false }
  }
  return { selected, all, indeterminate, allowed, clear, toggle, toggleAll, execute }
}
