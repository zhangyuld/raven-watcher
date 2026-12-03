<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { Back, ChatDotRound, Close, Search } from '@element-plus/icons-vue'
import { getMessageWindow, searchChats } from '@/api/chat/search'
import type { ChatSearchHit } from '@/types/chat'
import { formatMessageTime } from '../utils/messageTime'
import ChatSearchExcerpt from './ChatSearchExcerpt.vue'

/** Visibility, layout and the currently pending jump are owned by the chat workspace. */
const props = defineProps<{ open: boolean; conversationId: string; jumping: boolean; jumpError: string }>()
/** Request navigation without replacing the current search results. */
const emit = defineEmits<{ jump: [hit: ChatSearchHit] }>()
interface SearchState { items: ChatSearchHit[]; cursor: string | null; submitted: string; loading: boolean; error: string }
interface HitDetail { text: string; loading: boolean; error: string }
const state = ref<SearchState>({ items: [], cursor: null, submitted: '', loading: false, error: '' })
const query = ref('')
const field = ref<HTMLInputElement | null>(null)
const results = ref<HTMLElement | null>(null)
const pageEnd = ref<HTMLElement | null>(null)
const answers = ref(true)
const questions = ref(false)
const expanded = ref('')
const detail = ref<HitDetail | null>(null)
let generation = 0
let detailGeneration = 0
watch(() => props.open, async (open) => { if (open) { await nextTick(); field.value?.focus() } }, { immediate: true })

/** Submit a new keyword or request the next page for the same keyword. */
async function run(more = false): Promise<void> {
  const requested = more ? state.value.submitted : query.value.trim()
  if (more && (!state.value.cursor || state.value.loading)) return
  const request = ++generation
  if (!more) {
    if (results.value) results.value.scrollTop = 0
    detailGeneration++; expanded.value = ''; detail.value = null
    state.value = { items: [], cursor: null, submitted: requested, loading: false, error: '' }
  }
  if (!requested || !props.conversationId || (!answers.value && !questions.value)) return
  state.value.loading = true; state.value.error = ''
  try {
    const page = await searchChats({ conversationId: props.conversationId, query: requested, answers: answers.value,
      questions: questions.value, before: more ? state.value.cursor ?? undefined : undefined })
    if (request !== generation) return
    const previousIds = new Set(state.value.items.map(item => item.message_id))
    state.value.items = more ? [...state.value.items, ...page.items.filter(item => !previousIds.has(item.message_id))] : page.items
    state.value.cursor = more && page.next_cursor === state.value.cursor ? null : page.next_cursor
  } catch (error) { if (request === generation) state.value.error = String(error) }
  finally { if (request === generation) state.value.loading = false }
}
watch([answers, questions], () => void run())

/** Request one page while the footer is visible and leave failures available for manual retry. */
watch([results, pageEnd, () => state.value.cursor, () => state.value.loading, () => state.value.error, () => props.open],
  ([root, target, cursor, loading, error, open], _, onCleanup) => {
    if (!root || !target || !cursor || loading || error || !open) return
    const observer = new IntersectionObserver(([entry]) => {
      if (entry?.isIntersecting) void run(true)
    }, { root })
    observer.observe(target)
    onCleanup(() => observer.disconnect())
  }, { flush: 'post' })

/** Preserve Chinese IME selection and submit only completed input. */
function enter(event: KeyboardEvent): void {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void run()
}

/** Restore input focus and clear the results for the previous keyword. */
function clearSearch(): void {
  query.value = ''
  void run()
  field.value?.focus()
}

/** Load the complete matched message on demand. */
async function toggle(hit: ChatSearchHit): Promise<void> {
  const key = hit.message_id
  const request = ++detailGeneration
  if (expanded.value === key) { expanded.value = ''; return }
  expanded.value = key
  detail.value = { text: '', loading: true, error: '' }
  try {
    const page = await getMessageWindow({ conversationId: hit.conversation_id, anchor: hit.message_id, limit: 0 })
    if (request === detailGeneration) detail.value = { text: page.items[0]?.content ?? '', loading: false, error: '' }
  } catch (error) {
    if (request === detailGeneration) detail.value = { text: '', loading: false, error: String(error) }
  }
}

</script>

<template>
  <section class="chat-search-pane" aria-label="聊天搜索">
    <form class="search-form" @submit.prevent="run()">
      <div class="search-field">
        <el-icon class="search-field-icon" aria-hidden="true"><Search /></el-icon>
        <input ref="field" v-model="query" maxlength="160" enterkeyhint="search" placeholder="搜索当前聊天" aria-label="搜索关键词" @keydown.enter="enter" />
        <button v-if="query" class="clear-search" type="button" aria-label="清除搜索内容" @click="clearSearch"><el-icon><Close /></el-icon></button>
      </div>
      <el-button type="primary" native-type="submit" :icon="Search" :disabled="!query.trim() || !conversationId || (!answers && !questions)">搜索</el-button>
    </form>
    <div class="search-filters" role="group" aria-label="检索范围">
      <el-checkbox v-model="answers">检索回答</el-checkbox>
      <el-checkbox v-model="questions">检索问题</el-checkbox>
    </div>
    <p v-if="jumpError" class="search-error" role="alert">{{ jumpError }}</p>
    <div ref="results" class="search-results" :aria-busy="state.loading || jumping">
      <p v-if="state.error && !state.cursor" class="search-error" role="alert">{{ state.error }}</p>
      <p v-if="state.loading && !state.items.length" role="status">正在搜索…</p>
      <p v-else-if="!answers && !questions">请选择检索范围。</p>
      <p v-else-if="state.submitted && !state.items.length && !state.error">没有找到匹配的消息。</p>
      <article v-for="hit in state.items" :key="hit.message_id">
        <div class="result-title">
          <strong><el-icon aria-hidden="true"><ChatDotRound v-if="hit.role === 'user'" /><Back v-else /></el-icon>{{ hit.role === 'user' ? '提问' : '回答' }}</strong>
          <time :datetime="hit.created_at" :title="new Date(hit.created_at).toLocaleString()">{{ formatMessageTime(hit.created_at, new Date()) }}</time>
        </div>
        <ChatSearchExcerpt v-if="expanded !== hit.message_id" :text="hit.excerpt" :keyword="state.submitted" />
        <template v-else>
          <p v-if="detail?.loading" role="status">正在读取详情…</p>
          <p v-else-if="detail?.error" class="search-error" role="alert">{{ detail.error }}</p>
          <p v-else class="detail">{{ detail?.text }}</p>
        </template>
        <footer>
          <el-button text size="small" :aria-expanded="expanded === hit.message_id" @click="toggle(hit)">{{ expanded === hit.message_id ? '收起详情' : '展开详情' }}</el-button>
          <el-button text type="primary" size="small" :disabled="jumping" @click="emit('jump', hit)">跳转聊天</el-button>
        </footer>
      </article>
      <div v-if="state.cursor" ref="pageEnd" class="search-page-end">
        <template v-if="state.error">
          <p class="search-error" role="alert">{{ state.error }}</p>
          <el-button class="more-results" text type="primary" @click="run(true)">重试加载更多</el-button>
        </template>
        <p v-else-if="state.loading" role="status">正在加载更多…</p>
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
.chat-search-pane {
  display: flex; flex-direction: column; height: 100%; min-height: 0;
  .search-form, footer, .search-filters { display: flex; align-items: center; gap: 6px; }
  .search-filters {
    flex-shrink: 0; gap: 14px; padding: 0 12px 6px; border-bottom: 1px solid var(--line);
    .el-checkbox { margin: 0; }
  }
  .search-form {
    margin: 10px 12px;
    input {
      flex: 1; min-width: 0; height: 32px; padding: 0 9px; border: 1px solid var(--line);
      border-radius: 6px; color: var(--text-primary); background: var(--surface);
      &:focus-visible { outline: 1px solid var(--el-color-primary); }
    }
  }
  .search-field { display: contents; }
  .search-field-icon, .clear-search { display: none; }
  .search-results { flex: 1; overflow: auto; min-height: 0; padding: 0 12px max(12px, env(safe-area-inset-bottom)); }
  article { padding: 10px 0 6px; border-bottom: 1px solid var(--line); }
  .result-title {
    display: flex; align-items: center; gap: 8px; font-size: 13px;
    strong { display: inline-flex; align-items: center; gap: 4px; font-weight: 700; white-space: nowrap; }
    .el-icon { color: var(--el-color-primary); }
    time { flex-shrink: 0; color: var(--text-muted); font-size: 11px; }
  }
  .detail { margin: 6px 0; font-size: 13px; line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 360px; overflow: auto; }
  footer { justify-content: flex-end; }
  .el-button { margin: 0; }
  .more-results { width: 100%; margin-top: 6px; }
  .search-page-end { min-height: 1px; color: var(--text-muted); font-size: 12px; }
  .search-error { margin: 6px 12px; color: var(--el-color-danger); overflow-wrap: anywhere; }
  @media (max-width: 767px) {
    .search-form {
      gap: 8px; margin: 12px 16px 8px;
      > .el-button { height: 32px; padding: 0 11px; border-radius: 8px; font-size: 13px; :deep(.el-icon) { display: none; } }
      input {
        width: 0; height: 30px; padding: 0; border: 0; border-radius: 0; background: transparent;
        &:focus-visible { outline: none; }
      }
    }
    .search-field {
      display: flex; flex: 1; min-width: 0; align-items: center; gap: 6px; padding-left: 8px;
      border: 1px solid var(--line); border-radius: 8px; background: var(--surface-muted);
      &:focus-within { border-color: var(--el-color-primary); background: var(--surface); }
      input:last-child { margin-right: 8px; }
    }
    .search-field-icon { display: inline-flex; flex: none; color: var(--text-muted); }
    .clear-search {
      display: grid; place-items: center; flex: none; width: 32px; height: 30px;
      border: 0; border-radius: 8px; color: var(--text-muted); background: transparent;
      &:active { background: var(--surface-hover); }
    }
    .search-filters {
      gap: 8px; padding: 0 16px 4px;
      .el-checkbox {
        min-height: 30px; height: 30px; padding: 0 10px; border-radius: 10px; color: var(--text-muted);
        :deep(.el-checkbox__input) { opacity: 0; }
        &:has(input:focus-visible) { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
        &.is-checked {
          background: var(--mobile-selection);
          :deep(.el-checkbox__input) { opacity: 1; }
          :deep(.el-checkbox__inner) {
            border-color: transparent; background: transparent;
            &::after { border-color: var(--el-color-primary); }
          }
          :deep(.el-checkbox__label) { color: var(--text-primary); font-weight: 600; }
        }
      }
    }
    .search-results { padding-inline: 16px; }
    article { padding-block: 14px 8px; }
    .detail { font-size: 14px; }
    .search-error { padding: 10px 12px; border-radius: 10px; background: var(--el-color-danger-light-9); }
  }
}
</style>
