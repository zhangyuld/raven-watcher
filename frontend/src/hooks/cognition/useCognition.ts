import { onMounted, onUnmounted, reactive } from 'vue'
import * as api from '@/api/cognition'
import type { CognitionState, CognitionFilters, GraphTab, CognitionList, CognitionPageChange } from '@/types/cognition'

/** Own settings-module data, error recovery and extraction polling without global browser persistence. */
export function useCognition(mode: 'memory' | 'graph', graphFilters?: () => Record<GraphTab, CognitionFilters>, activeTab: () => GraphTab = () => 'graph', includeExtractionTasks = true) {
  const state = reactive<CognitionState>({ personaId: '__all__', settings: { memory_enabled: true, graph_enabled: true, automatic_memory: true, automatic_graph: true, auto_save_memory: true, auto_save_graph: true }, loading: false, busy: false, error: '', result: '', query: '', statuses: [], sources: [], sourceKey: '', jobs: [], memories: { items: [], total: 0, page: 1, page_size: 50 }, entities: { items: [], total: 0, page: 1, page_size: 50 }, relations: { items: [], total: 0, page: 1, page_size: 50 }, graph: { entities: [], relations: [], truncated: false } })
  let timer: ReturnType<typeof setTimeout> | undefined
  let filterTimer: ReturnType<typeof setTimeout> | undefined
  let disposed = false
  let generation = 0
  /** Fetch a consistent view; ignore old responses after a newer search or unmount. */
  async function load(): Promise<void> {
    clearTimeout(filterTimer)
    const current = ++generation
    state.loading = true
    state.error = ''
    try {
      const filters = graphFilters?.()
      const [settings, sources, jobs, memories, entities, relations, graph] = await Promise.all([
        api.getCognitionSettings(),
        includeExtractionTasks && mode === 'memory' ? api.listExtractionSources() : Promise.resolve(state.sources),
        includeExtractionTasks ? api.listExtractions() : Promise.resolve(state.jobs),
        mode === 'memory' ? api.listMemories({ query: state.query, statuses: state.statuses, persona_id: state.personaId, page: state.memories.page, page_size: state.memories.page_size }) : Promise.resolve(state.memories),
        mode === 'graph' && activeTab() === 'entities' ? api.listEntities({ ...(filters?.entities ?? { query: state.query, statuses: state.statuses }), page: state.entities.page, page_size: state.entities.page_size }) : Promise.resolve(state.entities),
        mode === 'graph' && activeTab() === 'relations' ? api.listRelations({ ...(filters?.relations ?? { query: state.query, statuses: state.statuses }), page: state.relations.page, page_size: state.relations.page_size }) : Promise.resolve(state.relations),
        mode === 'graph' && activeTab() === 'graph' ? api.getGraph(filters?.graph.query ?? state.query) : Promise.resolve(state.graph),
      ])
      if (!disposed && current === generation) Object.assign(state, { settings, sources, jobs, memories, entities, relations, graph })
    } catch (error) { if (!disposed && current === generation) state.error = String(error) }
    finally { if (!disposed && current === generation) state.loading = false }
  }
  /** Request one list page without refetching or filtering the full graph canvas. */
  async function loadPage(kind: CognitionList, change?: CognitionPageChange): Promise<void> {
    clearTimeout(filterTimer)
    const current = ++generation
    state.loading = true; state.error = ''
    const page = change?.page ?? state[kind].page, page_size = change?.pageSize ?? state[kind].page_size
    const filters = graphFilters?.()
    try {
      if (kind === 'memories') {
        const result = await api.listMemories({ query: state.query, statuses: state.statuses, persona_id: state.personaId, page, page_size })
        if (!disposed && current === generation) state.memories = result
      } else if (kind === 'entities') {
        const result = await api.listEntities({ ...filters?.entities, page, page_size })
        if (!disposed && current === generation) state.entities = result
      } else {
        const result = await api.listRelations({ ...filters?.relations, page, page_size })
        if (!disposed && current === generation) state.relations = result
      }
    } catch (error) { if (!disposed && current === generation) state.error = String(error) }
    finally { if (!disposed && current === generation) state.loading = false }
  }
  /** Apply new list filters starting at page one, retaining this list's chosen page size. */
  function searchList(kind: CognitionList): Promise<void> { return loadPage(kind, { page: 1, pageSize: state[kind].page_size }) }
  /** Apply the latest dropdown values together after selection settles. */
  function scheduleListSearch(kind: CognitionList): void {
    clearTimeout(filterTimer)
    state[kind].page = 1
    filterTimer = setTimeout(() => { void searchList(kind) }, 250)
  }
  /** Refresh only the explicit canvas filter, independently from list pages. */
  async function loadGraph(): Promise<void> {
    const current = ++generation
    state.loading = true; state.error = ''
    try { const graph = await api.getGraph(graphFilters?.().graph.query ?? state.query); if (!disposed && current === generation) state.graph = graph }
    catch (error) { if (!disposed && current === generation) state.error = String(error) }
    finally { if (!disposed && current === generation) state.loading = false }
  }
  /** Keep failures in the module and refresh only after acknowledged mutations. */
  async function perform(action: () => Promise<unknown>, result = '已保存'): Promise<boolean> {
    if (state.busy) return false
    state.busy = true; state.error = ''; state.result = ''
    try { await action(); if (result) state.result = result; await load(); return true }
    catch (error) { state.error = String(error); return false }
    finally { state.busy = false }
  }
  /** Schedule one source, never all history; background completion remains reviewable. */
  async function extract(): Promise<void> {
    const source = state.sources.find(item => `${item.kind}:${item.id}` === state.sourceKey)
    if (!source) { state.error = '请先选择一条来源'; return }
    await perform(() => api.extractCandidates({ mode, source_kind: source.kind, source_id: source.id }), state.settings['auto_save_' + mode as 'auto_save_memory' | 'auto_save_graph'] ? '提取已开始，校验后自动入库' : '提取已开始，结果保存为待确认候选')
  }
  /** Poll durable jobs with backoff while retaining source/filter/editor state. */
  async function poll(): Promise<void> {
    try {
      if (!state.busy && !state.loading) {
        const previous = new Map(state.jobs.map(item => [item.id, item.status]))
        const jobs = await api.listExtractions()
        if (!disposed) {
          state.jobs = jobs
          if (jobs.some(item => item.status === 'completed' && previous.get(item.id) !== 'completed')) await load()
        }
      }
    } catch { /* Explicit refresh reports errors; polling must not overwrite editor failures. */ }
    finally { if (!disposed) timer = setTimeout(poll, 2500) }
  }
  onMounted(async () => { await load(); if (!disposed && includeExtractionTasks) timer = setTimeout(poll, 2500) })
  onUnmounted(() => { disposed = true; generation++; clearTimeout(timer); clearTimeout(filterTimer) })
  /** Load source-picker provenance on demand instead of delaying the first canvas. */
  async function loadSources(): Promise<void> {
    try { const sources = await api.listExtractionSources(); if (!disposed) state.sources = sources }
    catch (error) { if (!disposed) state.error = String(error) }
  }
  return { state, loadSources, load, loadPage, searchList, scheduleListSearch, loadGraph, perform, extract }
}
