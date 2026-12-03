<script setup lang="ts">
import { nextTick, reactive, ref, useId } from 'vue'
import { InfoFilled, Search } from '@element-plus/icons-vue'
import { graphRankingOptions, saveGraphMark, saveGraphRankingOptions, saveRetrievalItemMark, testRetrieval, type GraphMarkAction, type RetrievalDomain, type RetrievalTestResult } from '@/api/cognition/retrievalTest'
import GraphMarkActions from './GraphMarkActions.vue'
import type { KnowledgeLibrary } from '@/types/knowledge'
import { useSettingsStore } from '@/stores/settings'

/** Each settings workspace provides its domain and available libraries. */
const props = defineProps<{ domain: RetrievalDomain; libraries?: KnowledgeLibrary[] }>()
interface TestPanelState {
  open: boolean
  persona: string
  question: string
  libraries: string[]
  loading: boolean
  error: string
  result: RetrievalTestResult | null
}
const state = reactive<TestPanelState>({ open: false, persona: '', question: '', libraries: [], loading: false, error: '', result: null })
const settings = useSettingsStore()
const graph = reactive({ embedding: false, ready: false, busy: false, error: '' })
const formId = useId()
const results = ref<HTMLElement | null>(null)
const marksSection = ref<HTMLElement | null>(null)
const domains: Record<RetrievalDomain, string> = { knowledge: '知识库', graph: '知识图谱', memory: '长期记忆' }
const kinds: Record<string, string> = { document: '文档', entity: '实体', relation: '关系', memory: '记忆', summary: '对话摘要' }
const reasons: Record<string, string> = {
  document_scope: '文档归属不可见', entity_scope: '实体归属不可见', relation_scope: '关系或端点归属不可见',
  memory_scope: '记忆归属不可见', graph_inactive: '图谱记录未确认或不在有效期内', inactive_endpoint: '关系端点无效',
  not_indexed: '未建索引或源文件缺失', index_mismatch: '索引与当前向量模型不匹配', vector_threshold: '向量距离超出阈值',
  graph_relevance: '关系缺少足够匹配', graph_topic: '主体匹配，但关系缺少主题证据', graph_mark_excluded: '已按本题标记排除',
  knowledge_relevance: '片段相关性不足', memory_relevance: '记忆相关性不足',
  memory_inactive: '记忆未确认或已停用', expired: '记忆已过期', memory_embedding_failed: '向量请求失败，已使用关键词排序',
  duplicate: '重复候选', result_limit: '超过本模块返回条数',
}
let generation = 0

/** Open with the current account's saved default persona. */
function open(): void {
  const preferences = settings.settings
  if (!preferences?.personas.some(persona => persona.id === state.persona)) {
    state.persona = preferences?.default_persona_id ?? ''
  }
  state.open = true
  if (props.domain === 'graph') void loadGraphOptions()
}

/** Load the account's graph ranking preference. */
async function loadGraphOptions(): Promise<void> {
  try {
    const options = await graphRankingOptions()
    graph.embedding = options.embedding
    graph.ready = true
    graph.error = ''
  } catch (error) {
    graph.error = String(error)
  }
}

/** Change graph data sharing only after the server accepts the setting. */
async function toggleEmbedding(value: unknown): Promise<void> {
  graph.busy = true
  graph.error = ''
  try {
    graph.embedding = (await saveGraphRankingOptions(Boolean(value))).embedding
    clear()
  } catch (error) {
    graph.error = String(error)
  } finally {
    graph.busy = false
  }
}

/** Save the judgment and rerun the same question to display the current outcome. */
async function mark(relationId: string, action: GraphMarkAction): Promise<void> {
  if (graph.busy) return
  const owner = state.persona
  const question = state.question.trim()
  graph.busy = true
  graph.error = ''
  try {
    if (props.domain === 'graph') {
      await saveGraphMark({ persona_id: owner, question, relation_id: relationId, action })
    } else {
      await saveRetrievalItemMark({ domain: props.domain, persona_id: owner, question, item_id: relationId, action })
    }
    if (owner === state.persona && question === state.question.trim() && state.open) {
      await run(relationId)
    }
  } catch (error) {
    graph.error = String(error)
  } finally {
    graph.busy = false
  }
}

/** Invalidate pending results when the drawer closes or the input changes. */
function clear(): void {
  generation++
  state.loading = false
  state.error = ''
  state.result = null
}

/** Submit the current snapshot and ignore results from a closed or edited form. */
async function run(updatedId?: string): Promise<void> {
  if (!state.persona || !state.question.trim() || state.loading) return
  const attempt = ++generation
  state.error = ''
  state.loading = true
  try {
    const result = await testRetrieval({
      domain: props.domain, persona_id: state.persona, question: state.question.trim(),
      library_ids: props.domain === 'knowledge' && state.libraries.length ? [...state.libraries] : undefined,
    })
    if (attempt !== generation) return
    const viewport = results.value
    const top = viewport?.scrollTop ?? 0
    const bounds = viewport?.getBoundingClientRect()
    const anchors = updatedId && bounds ? Array.from(viewport!.querySelectorAll<HTMLElement>('[data-retrieval-row]'))
      .filter(row => row.dataset.relationId !== updatedId)
      .map(row => ({ key: row.dataset.retrievalRow, bounds: row.getBoundingClientRect() }))
      .filter(row => row.bounds.bottom > bounds.top && row.bounds.top < bounds.bottom)
      .map(row => ({ key: row.key, offset: row.bounds.top - bounds.top })) : []
    state.result = result
    await nextTick()
    if (!viewport || attempt !== generation) return
    viewport.scrollTop = updatedId ? top : 0
    const rows = Array.from(viewport.querySelectorAll<HTMLElement>('[data-retrieval-row]'))
    for (const anchor of anchors) {
      const row = rows.find(item => item.dataset.retrievalRow === anchor.key)
      if (!row || !row.getClientRects().length) continue
      viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top - anchor.offset
      break
    }
  } catch (error) {
    if (attempt === generation) state.error = error instanceof Error ? error.message : String(error)
  } finally {
    if (attempt === generation) state.loading = false
  }
}

/** Run the query shortcut after the input method has finished composing. */
function handleQuestionKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || !event.ctrlKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  if (!event.repeat && !graph.busy) void run()
}

/** Jump directly to active marks within the result pane. */
function showMarks(): void {
  const viewport = results.value
  const section = marksSection.value
  if (viewport && section) viewport.scrollTop += section.getBoundingClientRect().top - viewport.getBoundingClientRect().top
}
</script>

<template>
  <el-button :icon="Search" @click="open">测试检索</el-button>
  <el-drawer v-model="state.open" :title="`${domains[domain]} · 测试检索`" size="min(760px, 94vw)" append-to-body body-class="retrieval-drawer-body" header-class="management-drawer-header" :close-on-click-modal="false" @close="clear">
    <div class="retrieval-layout">
    <form class="retrieval-form" @submit.prevent="run()">
      <div class="query-options">
      <div class="query-option persona-option">
      <label :id="`${formId}-persona`">人格</label>
      <el-select v-model="state.persona" :aria-labelledby="`${formId}-persona`" @change="clear">
        <el-option v-for="persona in settings.settings?.personas ?? []" :key="persona.id" :label="persona.name" :value="persona.id" />
      </el-select>
      </div>
      <template v-if="domain === 'graph'">
        <div class="query-option">
          <el-switch :model-value="graph.embedding" :disabled="!graph.ready || graph.busy || state.loading" active-text="图谱向量排序" aria-label="图谱向量排序" @change="toggleEmbedding" />
          <el-tooltip content="开启后，测试和正式聊天会向现有 Embedding 服务发送查询主题及通过筛选的关系摘要。">
            <button type="button" class="info-trigger" aria-label="图谱向量排序说明"><el-icon><InfoFilled /></el-icon></button>
          </el-tooltip>
        </div>
      </template>
      <template v-if="domain === 'knowledge'">
        <div class="query-option">
        <label :id="`${formId}-library`">知识库范围</label>
        <el-select v-model="state.libraries" multiple clearable :aria-labelledby="`${formId}-library`" placeholder="使用聊天默认知识库" @change="clear">
          <el-option v-for="library in libraries" :key="library.id" :label="library.name" :value="library.id" />
        </el-select>
        </div>
      </template>
      </div>
      <el-input v-model="state.question" type="textarea" :rows="2" maxlength="1000" aria-label="测试问题" aria-keyshortcuts="Control+Enter" placeholder="输入测试问题，Ctrl + Enter 检索" @input="clear" @keydown="handleQuestionKeydown" />
      <div class="query-actions">
        <el-button native-type="submit" type="primary" :icon="Search" :loading="state.loading" :disabled="!state.persona || !state.question.trim() || graph.busy">运行测试</el-button>
        <el-button v-if="state.result?.marks?.length || state.result?.checks?.length" text @click="showMarks">本题标记</el-button>
        <el-tooltip :content="'测试使用独立问题。' + (domain === 'knowledge' ? '可用索引会使用现有 Embedding 服务。' : '按开启跨会话记忆的场景测试。') + (domain === 'memory' ? '兼容索引会使用问题生成查询向量。' : '')">
          <button type="button" class="info-trigger" aria-label="测试检索说明"><el-icon><InfoFilled /></el-icon></button>
        </el-tooltip>
      </div>
    </form>
    <p v-if="state.error || graph.error" class="error" role="alert">{{ state.error || graph.error }}</p>
    <div ref="results" class="retrieval-results" :aria-busy="state.loading">
    <div v-if="state.result" class="retrieval-report">
      <p v-for="notice in state.result.notices" :key="notice" class="muted">{{ notice }}</p>
      <details class="report-details">
        <summary>检索详情</summary>
        <p>拆分问题：{{ state.result.queries.join(' · ') }}</p>
        <p>检索词：{{ state.result.terms.join(' · ') || '无有效检索词' }}</p>
        <p v-if="state.result.entities.length">识别实体：{{ state.result.entities.join(' · ') }}</p>
        <p v-if="state.result.topics?.length">问题主题：{{ state.result.topics.join(' · ') }}</p>
        <p v-for="(count, reason) in state.result.counts" :key="reason">{{ reasons[reason] ?? reason }} · {{ count }}</p>
      </details>
      <section>
        <h3>召回结果 · {{ state.result.hits.length }}</h3>
        <p v-if="!state.result.hits.length" class="muted">没有召回结果。</p>
        <article v-for="(hit, index) in state.result.hits" :key="hit.id ?? index" :data-retrieval-row="`hit:${hit.id ?? index}`" :data-relation-id="hit.id" class="retrieval-hit">
          <div class="hit-main">
          <div class="hit-meta">
            <span v-if="hit.matches.length">匹配：<span class="hit-match-value">{{ hit.matches.join(' · ') }}</span></span>
            <span class="hit-score">得分 <span class="hit-score-value">{{ hit.score }}</span></span>
          </div>
          <div class="hit-title"><strong>{{ hit.title }}</strong> <span class="hit-kind" :class="`kind-${hit.kind}`">{{ kinds[hit.kind] }}</span></div>
          <p v-if="hit.locator" class="muted">{{ hit.locator }}</p>
          <p v-if="hit.channels?.length">召回方式：{{ hit.channels.join(' · ') }}</p>
          <p v-if="hit.semantic != null">{{ domain === 'knowledge' ? '向量距离' : '向量相似度' }}：{{ hit.semantic.toFixed(4) }}</p>
          <p v-if="hit.text" class="evidence-text">{{ hit.text }}</p>
          <details v-if="hit.evidence?.length">
            <summary>原文证据</summary>
            <blockquote v-for="(source, sourceIndex) in hit.evidence" :key="sourceIndex">
              <strong>{{ source.title }}</strong><p class="evidence-text">{{ source.text }}</p>
            </blockquote>
          </details>
          </div>
          <aside v-if="hit.id && hit.kind !== 'entity'" class="hit-actions">
            <GraphMarkActions vertical :disabled="graph.busy || state.loading" :action="state.result.marks?.find(item => item.id === hit.id)?.action" @change="mark(hit.id!, $event)" />
          </aside>
        </article>
      </section>
        <details v-if="state.result.filtered.length" class="report-details">
          <summary>查看过滤候选 · {{ state.result.filtered.length }}</summary>
          <ul><li v-for="(item, index) in state.result.filtered" :key="item.id || index" :data-retrieval-row="`filtered:${item.id || index}`" :data-relation-id="item.id" class="marked-row filtered-row">
            <span class="filtered-title" :title="`${item.title} · ${reasons[item.reason] ?? item.reason}`">{{ item.title }} · {{ reasons[item.reason] ?? item.reason }}</span>
            <div v-if="item.score != null || item.id" class="filtered-actions">
              <span v-if="item.score != null" class="hit-score">得分 {{ item.score }}</span>
              <GraphMarkActions v-if="item.id" adopt-only :disabled="graph.busy || state.loading" :action="state.result.marks?.find(mark => mark.id === item.id)?.action" @change="mark(item.id!, $event)" />
            </div>
          </li></ul>
        </details>
      <section v-if="state.result.marks?.length || state.result.checks?.length" ref="marksSection">
        <h3>本题标记</h3>
        <ul><li v-for="item in state.result.marks" :key="item.id" :data-retrieval-row="`mark:${item.id}`" :data-relation-id="item.id" class="marked-row">
          <span>{{ item.title }} · {{ item.status }}</span>
          <GraphMarkActions :action="item.action" :disabled="graph.busy" @change="mark(item.id, $event)" />
        </li></ul>
        <ul><li v-for="check in state.result.checks" :key="check.id">
          {{ check.title }} · 旧样例 · {{ check.expected ? '应命中' : '应排除' }}
          <el-button text size="small" :disabled="graph.busy" @click="mark(check.id, check.expected ? 'prefer' : 'exclude')">应用标记</el-button>
        </li></ul>
      </section>
    </div>
    </div>
    </div>
    <template #footer>
      <div class="management-drawer-footer"><el-button @click="state.open = false">关闭</el-button></div>
    </template>
  </el-drawer>
</template>

<style scoped lang="scss">
:global(.retrieval-drawer-body) {
  min-height: 0;
  overflow: hidden;
}
.retrieval-layout {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.retrieval-form {
  display: grid;
  flex: 0 1 auto;
  max-height: 62%;
  overflow: auto;
  gap: 8px;
  padding: 2px 2px 14px;
  border-bottom: 1px solid var(--line);
  label { font-weight: 600; font-size: 13px; }
  .query-options { display: flex; flex-wrap: wrap; gap: 6px 16px; }
  .query-option {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    label { white-space: nowrap; }
    .el-select { width: min(180px, 48vw); }
  }
  .persona-option {
    flex: 1 1 12rem;
    .el-select { flex: 1; width: 0; min-width: 0; }
  }
  .info-trigger {
    display: inline-grid;
    place-items: center;
    padding: 3px;
    border: 0;
    background: transparent;
    color: var(--text-muted);
    &:hover, &:focus-visible { color: var(--el-color-primary); }
  }
  .query-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .query-actions .el-button { margin: 0; }
  p { margin: 0; }
}
.retrieval-results {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overflow-anchor: none;
  overscroll-behavior: contain;
  padding: 12px 4px 16px 2px;
}
.retrieval-report {
  .hit-actions { display: grid; justify-items: end; gap: 5px; flex-shrink: 0; }
  .hit-score { color: var(--text-muted); font-size: 12px; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .hit-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 8px;
    margin-bottom: 5px;
    color: var(--text-muted);
    font-size: 12px;
    .hit-match-value { color: var(--el-color-primary); }
    .hit-score-value { color: var(--el-color-success); }
  }
  .marked-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-block: 6px; }
  .filtered-row {
    white-space: nowrap;
    .filtered-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
    .filtered-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
  }
  overflow-wrap: anywhere;
  section { margin-top: 14px; }
  .report-details {
    padding: 8px 10px;
    margin-block: 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    color: var(--text-muted);
  }
  h3 { margin: 0 0 8px; font-size: 15px; }
  p, ul { margin: 6px 0; font-size: 13px; }
  .retrieval-hit {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: start;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--line);
    .hit-kind {
      display: inline-block;
      padding: 1px 5px;
      border-radius: 4px;
      background: var(--surface-hover);
      color: var(--text-muted);
      font-size: 11px;
      white-space: nowrap;
      &.kind-entity { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
      &.kind-relation { color: var(--el-color-success); background: var(--el-color-success-light-9); }
      &.kind-memory, &.kind-summary { color: var(--el-color-warning); background: var(--el-color-warning-light-9); }
      &.kind-document { color: var(--el-color-danger); background: var(--el-color-danger-light-9); }
    }
    blockquote { margin: 8px 0; padding-inline-start: 10px; border-inline-start: 2px solid var(--line); }
    .evidence-text { white-space: pre-wrap; }
  }
  summary { cursor: pointer; font-size: 13px; }
}
</style>
