import { onScopeDispose, reactive } from 'vue'
import { defineStore } from 'pinia'
import { listChatDrafts, saveChatDraft } from '@/api/chat/drafts'
import type { ChatDraft, ChatDraftState } from '@/types/chat'
import { chatIdentity } from '@/views/chat/utils/chatIdentity'

/** Share per-conversation input across routed pages, persisting only draft payloads to SQLite. */
export const useChatDraftsStore = defineStore('chat-drafts', () => {
  const state = reactive<ChatDraftState>({ entries: {}, ready: false, error: '' })
  const dirty = new Set<string>()
  const reserved = new Set<string>()
  const acknowledged = new Map<string, string>()
  let timer: ReturnType<typeof setTimeout> | undefined
  let queue: Promise<void> = Promise.resolve()
  let loading: Promise<void> | undefined
  const blank: ChatDraft = { text: '', references: [], revision: '', attachment_ids: [] }
  /** Create a fresh empty snapshot without marking it as unsaved input. */
  function empty(): ChatDraft { return { text: '', references: [], revision: chatIdentity(), attachment_ids: [] } }
  /** Read a stable local entry so restored references remain available before candidates load. */
  function get(id: string): ChatDraft { return state.entries[id] ?? blank }
  /** Read SQLite once; failed loads remain retryable and never overwrite local modifications. */
  async function load(): Promise<void> {
    if (state.ready) return
    if (loading) return loading
    loading = (async () => {
      try {
        const saved = await listChatDrafts()
        for (const [id, value] of Object.entries(saved)) if (!dirty.has(id)) { state.entries[id] = { ...value, attachment_ids: value.attachment_ids ?? [] }; acknowledged.set(id, value.revision) }
        state.ready = true; state.error = ''
      } catch (error) { state.error = `草稿加载失败：${String(error)}`; throw error }
      finally { loading = undefined }
    })()
    return loading
  }
  /** Serialize writes so older debounce requests cannot replace a newer draft or resurrect a cleared one. */
  async function persist(): Promise<void> {
    while (dirty.size) {
      const id = Array.from(dirty).find(item => !reserved.has(item))
      if (id === undefined) break
      dirty.delete(id)
      const value = state.entries[id]
      if (!value) continue
      try { await saveChatDraft({ conversationId: id, value: structuredClone({ ...value, attachment_ids: [...value.attachment_ids], references: value.references.map(item => ({ ...item })) }) }); acknowledged.set(id, value.revision) }
      catch (error) {
        if (!state.entries[id]) continue
        dirty.add(id); state.error = `草稿保存失败：${String(error)}`; throw error
      }
    }
    state.error = ''
  }
  /** Flush before sending or leaving the chat; keep unsaved data in memory after failures. */
  function flush(): Promise<void> {
    clearTimeout(timer)
    queue = queue.catch(() => {}).then(persist)
    return queue
  }
  /** Submit a captured revision after in-flight writes, without forcing another draft-save round trip. */
  function submit<T>(id: string, action: (snapshot: ChatDraft, baseRevision: string) => Promise<T>): Promise<T> {
    clearTimeout(timer)
    const value = get(id)
    const snapshot: ChatDraft = { ...value, references: value.references.map(item => ({ ...item })), attachment_ids: [...value.attachment_ids] }
    reserved.add(id)
    const operation = queue.catch(() => {}).then(() => action(snapshot, acknowledged.get(id) ?? ''))
    queue = operation.then(() => {}, () => {})
    void operation.then(() => {}, () => { dirty.add(id) }).finally(() => {
      reserved.delete(id)
      if (dirty.size) timer = setTimeout(() => { void flush().catch(() => {}) }, 0)
    })
    return operation
  }
  /** Update immediately in memory, then coalesce typing into small local writes. */
  function update(id: string, value: Pick<ChatDraft, 'text' | 'references'> & Partial<Pick<ChatDraft, 'attachment_ids'>>): void {
    const current = get(id)
    const attachmentIds = value.attachment_ids ?? current.attachment_ids
    if (current.text === value.text && JSON.stringify(current.references) === JSON.stringify(value.references) && JSON.stringify(current.attachment_ids) === JSON.stringify(attachmentIds)) return
    state.entries[id] = { text: value.text, references: value.references.map(item => ({ ...item })), revision: chatIdentity(), attachment_ids: [...attachmentIds] }
    dirty.add(id); clearTimeout(timer)
    timer = setTimeout(() => { void flush().catch(() => {}) }, 200)
  }
  /** Move scratch input into its newly created conversation before submitting or reporting rejection. */
  function adopt(id: string): void {
    const scratch = get('')
    update(id, scratch)
    update('', { text: '', references: [], attachment_ids: [] })
  }
  /** Clear only the accepted snapshot, preserving anything edited more recently. */
  function consumed(id: string, revision: string): void {
    if (state.entries[id]?.revision !== revision) return
    state.entries[id] = empty(); dirty.delete(id)
    if (!dirty.size) state.error = ''
  }
  /** Remove deleted conversation entries after the backend has cascaded their durable draft rows. */
  function forget(id: string): void { delete state.entries[id]; dirty.delete(id); acknowledged.delete(id) }
  onScopeDispose(() => clearTimeout(timer))
  return { state, get, load, update, submit, flush, adopt, consumed, forget }
})
