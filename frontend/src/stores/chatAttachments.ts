import { reactive } from 'vue'
import { defineStore } from 'pinia'
import * as api from '@/api/chat/attachments'
import { useChatDraftsStore } from '@/stores/chatDrafts'
import type { AttachmentCard, ChatAttachment } from '@/types/chat'
import { importClipboardFiles } from '@/api/desktop/shell'
import { chatIdentity } from '@/views/chat/utils/chatIdentity'

/** Keep pending uploads alive across routes while persisting only successful attachment IDs. */
export const useChatAttachmentsStore = defineStore('chat-attachments', () => {
  const drafts = useChatDraftsStore()
  const state = reactive<{ cache: Record<string, AttachmentCard>; pending: Record<string, AttachmentCard[]>; errors: Record<string, string>; clipboard: Record<string, boolean> }>({ cache: {}, pending: {}, errors: {}, clipboard: {} })
  const files = new Map<string, File>()
  const controllers = new Map<string, AbortController>()
  const loading = new Map<string, Promise<void>>()
  const forgotten = new Set<string>()
  const extension = /\.(png|jpe?g|webp|gif|pdf|docx|pptx?|xlsx|xls|csv|tsv|md|markdown|txt)$/i
  /** Combine durable IDs with transient upload/failure cards in their original conversation. */
  function cards(id: string): AttachmentCard[] {
    return [...drafts.get(id).attachment_ids.map(identity => state.cache[identity] ?? { id: identity, name: '正在加载附件…', size: 0, mime: '', kind: 'document' as const, chars: 0, status: 'loading' as const }), ...(state.pending[id] ?? [])]
  }
  /** Block send until all chosen files are uploaded and restored successfully. */
  function blocked(id: string): boolean { return !!state.clipboard[id] || cards(id).some(item => !!item.status) }
  /** Restore metadata once; explicit retry can recover a failed file lookup. */
  async function restore(identity: string): Promise<void> {
    if (loading.has(identity)) return loading.get(identity)
    if (state.cache[identity] && state.cache[identity].status !== 'failed') return
    const task = (async () => {
      try { state.cache[identity] = await api.getAttachment({ id: identity }) }
      catch (error) { state.cache[identity] = { id: identity, name: '附件不可用', size: 0, mime: '', kind: 'document', chars: 0, status: 'failed', error: String(error) } }
      finally { loading.delete(identity) }
    })()
    loading.set(identity, task)
    return task
  }
  /** Append a successful upload without overwriting text edited while it was in flight. */
  function attach(id: string, item: ChatAttachment): void {
    state.cache[item.id] = item
    const draft = drafts.get(id)
    if (draft.attachment_ids.length >= 10) { state.errors[id] = '每条消息最多10个附件'; return }
    if (!draft.attachment_ids.includes(item.id)) drafts.update(id, { ...draft, attachment_ids: [...draft.attachment_ids, item.id] })
  }
  /** Run/retry one upload and retain its File in memory until completion or explicit removal. */
  async function upload(id: string, card: AttachmentCard): Promise<void> {
    const file = files.get(card.id)
    if (!file) return
    card.status = 'uploading'; card.error = ''
    const controller = new AbortController()
    controllers.set(card.id, controller)
    try {
      const result = await api.uploadAttachment({ file, signal: controller.signal })
      if (controller.signal.aborted) { void api.removeAttachment({ id: result.id }).catch(() => {}); return }
      attach(id, result)
      state.pending[id] = (state.pending[id] ?? []).filter(item => item.id !== card.id)
      files.delete(card.id)
    } catch (error) {
      if (!controller.signal.aborted) { card.status = 'failed'; card.error = String(error) }
    } finally { controllers.delete(card.id) }
  }
  /** Validate selected files before uploading; invalid choices leave existing input intact. */
  function add(id: string, selected: File[]): void {
    state.errors[id] = ''
    for (const file of selected) {
      if (cards(id).length >= 10) { state.errors[id] = '每条消息最多10个附件'; break }
      if (!extension.test(file.name)) { state.errors[id] = `不支持的文件格式：${file.name}`; continue }
      const image = /\.(png|jpe?g|webp|gif)$/i.test(file.name)
      if (!file.size || file.size > (image ? 10 : 50) * 1024 * 1024) { state.errors[id] = `${file.name}：${image ? '图片限10MB' : '文档限50MB'}，且不能为空`; continue }
      const card: AttachmentCard = reactive({ id: `pending-${chatIdentity()}`, name: file.name, size: file.size, mime: file.type, kind: image ? 'image' : 'document', chars: 0, status: 'uploading' })
      files.set(card.id, file)
      const pending = state.pending[id] ??= []
      pending.push(card)
      void upload(id, card)
    }
  }
  /** Import native clipboard files into the original draft, even if the route changes meanwhile. */
  async function pasteNative(id: string): Promise<void> {
    if (state.clipboard[id]) return
    const capacity = 10 - cards(id).length
    if (capacity <= 0) { state.errors[id] = '每条消息最多10个附件'; return }
    state.clipboard[id] = true
    state.errors[id] = ''
    try {
      const results = await importClipboardFiles({ limit: capacity })
      for (const result of results) {
        if (result.attachment && forgotten.has(id)) { void api.removeAttachment({ id: result.attachment.id }).catch(() => {}); continue }
        if (result.attachment) attach(id, result.attachment)
        else if (result.error) state.errors[id] = `${result.name}：${result.error}`
      }
    } catch (error) { state.errors[id] = `粘贴文件失败：${String(error)}` }
    finally { state.clipboard[id] = false }
  }
  /** Retry a retained upload or failed persisted metadata lookup. */
  function retry(id: string, identity: string): void {
    const card = state.pending[id]?.find(item => item.id === identity)
    if (card) void upload(id, card)
    else void restore(identity)
  }
  /** Unlink a draft card first, then collect only after SQLite has acknowledged the new draft. */
  async function remove(id: string, identity: string): Promise<void> {
    state.errors[id] = ''
    controllers.get(identity)?.abort()
    files.delete(identity)
    state.pending[id] = (state.pending[id] ?? []).filter(item => item.id !== identity)
    const draft = drafts.get(id)
    if (!draft.attachment_ids.includes(identity)) return
    drafts.update(id, { ...draft, attachment_ids: draft.attachment_ids.filter(value => value !== identity) })
    try { await drafts.flush(); await api.removeAttachment({ id: identity }) }
    catch (error) { state.errors[id] = `附件移除后清理未完成：${String(error)}` }
  }
  /** Stop in-flight uploads when their conversation is deleted. */
  function forget(id: string): void {
    forgotten.add(id)
    for (const card of state.pending[id] ?? []) { controllers.get(card.id)?.abort(); files.delete(card.id) }
    delete state.pending[id]; delete state.errors[id]
  }
  return { state, cards, blocked, add, attach, restore, remove, retry, forget, pasteNative }
})
