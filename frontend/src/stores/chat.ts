import { browserSession, remoteDesktop, webClient } from '@/api/desktop/browser'
import { defineStore } from 'pinia'
import { computed, onScopeDispose, reactive, ref, watch } from 'vue'
import * as api from '@/api/chat'
import { submitTurn } from '@/api/chat/submission'
import { responsesUnsupported, testConnection } from '@/api/settings'
import { verifyResponses } from '@/api/chat/modelMode'
import { setConversationWorkspace, updateWorkspaceActive } from '@/api/chat/workspace'
import { getMessageWindow } from '@/api/chat/search'
import { createChatTiming } from '@/hooks/chat/chatTiming'
import { createRunEventBuffer } from '@/hooks/chat/runEventBuffer'
import { useNotificationsStore } from '@/stores/notifications'
import { useChatDraftsStore } from '@/stores/chatDrafts'
import { useChatAttachmentsStore } from '@/stores/chatAttachments'
import { useSettingsStore } from '@/stores/settings'
import { MULTI_PERSONA_DISCUSSION_ENABLED } from '@/config/features'
import { StreamTransportError } from '@/http/sse'
import { messageCapabilities } from '@/views/chat/utils/capabilityPositions'
import type { CapabilityReference, ChatState, Conversation, ModelSelection, Run, RunEvent, RegenerateMessageInput, SubmittedTurn, MessagePage, MessageWindow } from '@/types/chat'

interface InterruptedObservation {
  conversationId: string
  run: Run
}

/** Keep generation server-owned and isolate the viewed conversation's observer from navigation. */
export const useChatStore = defineStore('chat', () => {
  const notifications = useNotificationsStore()
  const drafts = useChatDraftsStore()
  const attachments = useChatAttachmentsStore()
  const preferences = useSettingsStore()
  const state = reactive<ChatState>({ submitting: false, recoveryNotice: '', conversations: [], messages: [], activeId: '', pendingConversationId: '', switching: false, run: null, busy: false, loading: false, error: '', selection: { connection_id: '', model: '' }, personaId: '', personaIds: [], selectionSaving: false, nextCursor: null, hasMore: false, olderLoading: false, olderError: '', historyRevision: 0 })
  const runConversationId = ref<string | null>(null)
  /** A retained observer from a previous conversation cannot expose its stop action here. */
  const canStopCurrentRun = computed(() => !state.switching && runConversationId.value === state.activeId &&
    (state.run?.status === 'pending' || state.run?.status === 'running'))
  const newer = reactive<{ cursor: string | null; loading: boolean; error: string }>({ cursor: null, loading: false, error: '' })
  const targetConversation = ref<MessageWindow['conversation'] | null>(null)
  const viewedConversation = computed(() => state.conversations.find(item => item.id === state.activeId)
    ?? (targetConversation.value?.id === state.activeId ? targetConversation.value : undefined))
  const viewingArchive = computed(() => !!targetConversation.value?.archived_at && targetConversation.value.id === state.activeId
    && !state.conversations.some(item => item.id === state.activeId))
  const scratchWorkspace = ref('')
  const scratchWorkspacePaused = ref(false)
  const workspacePath = computed(() => state.activeId ? viewedConversation.value?.workspace_path ?? '' : scratchWorkspace.value)
  const workspaceActive = computed(() => !!workspacePath.value && !(state.activeId
    ? viewedConversation.value?.workspace_paused : scratchWorkspacePaused.value))

  /** Save the directory without changing an already running task's boundary. */
  async function setWorkspace(path: string): Promise<void> {
    if (state.selectionSaving || state.loading || state.submitting) return
    const id = state.activeId
    if (!id) { scratchWorkspace.value = path; scratchWorkspacePaused.value = false; return }
    state.selectionSaving = true
    try {
      const updated = await setConversationWorkspace({ conversationId: id, path })
      const index = state.conversations.findIndex(item => item.id === id)
      if (index >= 0) state.conversations[index] = updated
    } catch (error) { state.error = String(error) }
    finally { state.selectionSaving = false }
  }

  /** Synchronize pause or restore for the current conversation without changing its directory. */
  async function setWorkspaceActive(enabled: boolean): Promise<void> {
    if (!workspacePath.value || state.selectionSaving || state.loading || state.submitting) return
    const id = state.activeId
    if (!id) { scratchWorkspacePaused.value = !enabled; return }
    state.selectionSaving = true
    state.error = ''
    try {
      const updated = await updateWorkspaceActive({ conversationId: id, enabled })
      const index = state.conversations.findIndex(item => item.id === id)
      if (index >= 0) state.conversations[index] = updated
    } catch (error) { state.error = String(error) }
    finally { state.selectionSaving = false }
  }
  const runEvents = createRunEventBuffer(applyEvent)
  onScopeDispose(runEvents.cancel)
  let controller: AbortController | undefined
  let activeTiming: ReturnType<typeof createChatTiming> | undefined
  let stopping = false
  let detaching = false
  let backgrounded = false
  let observationInterrupted = false
  let interruptedRun: InterruptedObservation | null = null
  /** Track backgrounding per observation without cancelling the server task. */
  function visibilityChanged(): void { if (state.busy && document.visibilityState === 'hidden') backgrounded = true }
  document.addEventListener('visibilitychange', visibilityChanged)
  onScopeDispose(() => document.removeEventListener('visibilitychange', visibilityChanged))
  let streamSettled: Promise<void> = Promise.resolve()
  let settleStream: (() => void) | undefined
  let submissionGeneration = 0
  let observationGeneration = 0
  let historyGeneration = 0
  let switchGeneration = 0
  let switchQueue: Promise<void> = Promise.resolve()
  let titleDeadline = 0
  let titleTimer: ReturnType<typeof setTimeout> | undefined
  onScopeDispose(() => clearTimeout(titleTimer))
  const historyCache = new Map<string, MessagePage>()
  let loadedHistoryId = ''
  let syncGeneration = 0

  /** Use background reconciliation only in the mobile web client. */
  function silentMobile(): boolean { return webClient && window.matchMedia('(max-width: 767px)').matches }

  /** Store only the selected conversation ID, under this verified account and browser origin. */
  watch(() => state.activeId, id => {
    const owner = browserSession.runtime?.account?.id
    if (!silentMobile() || remoteDesktop || !owner || viewingArchive.value) return
    try { localStorage.setItem(`raven:last-mobile-chat:${owner}`, id) } catch { /* The in-memory view stays available. */ }
  })

  /** Restore a saved recent conversation after a page or renderer is recreated. */
  function openingConversation(conversations: Conversation[]): Conversation | undefined {
    const owner = browserSession.runtime?.account?.id
    if (silentMobile() && !remoteDesktop && owner) {
      try {
        const saved = localStorage.getItem(`raven:last-mobile-chat:${owner}`)
        if (saved === '') return undefined
        const match = conversations.find(item => item.id === saved)
        if (match) return match
      } catch { /* Fall back to the server's conversation order. */ }
    }
    return conversations[0]
  }

  /** Save the loaded window under its own conversation before leaving it. */
  function cacheHistory(): void {
    if (!state.activeId || newer.cursor || (remoteDesktop && loadedHistoryId !== state.activeId)) return
    historyCache.delete(state.activeId)
    historyCache.set(state.activeId, { items: state.messages, next_cursor: state.nextCursor, has_more: state.hasMore })
    if (historyCache.size > 12) historyCache.delete(historyCache.keys().next().value!)
  }

  /** Refresh history without clearing visible messages or restarting an attached observer. */
  async function syncHistory(manual = false, refreshSidebar = true): Promise<boolean | undefined> {
    if (state.switching || state.submitting || state.selectionSaving || newer.cursor) return
    const request = ++syncGeneration
    const generation = historyGeneration
    try {
      if (!state.activeId) {
        const conversations = await api.listConversations()
        if (request !== syncGeneration || generation !== historyGeneration || state.switching) return
        state.conversations = conversations
        const opening = openingConversation(conversations)
        state.activeId = opening?.id ?? ''
        restoreSelection(opening)
      }
      const id = state.activeId
      if (!id) return true
      const observation = observationGeneration
      const observedMessage = state.run?.message_id
      const previousConversations = JSON.stringify(state.conversations)
      if (refreshSidebar) void api.listConversations().then(conversations => {
        if (request === syncGeneration && generation === historyGeneration && previousConversations === JSON.stringify(state.conversations) && previousConversations !== JSON.stringify(conversations)) state.conversations = conversations
      }).catch(() => {})
      const page = await api.getMessages({ conversationId: id })
      if (request !== syncGeneration || generation !== historyGeneration || id !== state.activeId || state.switching || observation !== observationGeneration || state.submitting) return
      const current = new Map(state.messages.map(item => [item.id, item]))
      // While a stream owns the reply, applying a separate running snapshot could duplicate queued deltas.
      const protectedId = state.run?.message_id ?? observedMessage
      const incoming = page.items.map(item => {
        const previous = current.get(item.id)
        return previous && (item.id === protectedId || JSON.stringify(previous) === JSON.stringify(item)) ? previous : item
      })
      const overlap = state.messages.findIndex(item => incoming.some(next => next.id === item.id))
      const next = [...(overlap > 0 ? state.messages.slice(0, overlap) : []), ...incoming]
      if (protectedId && !next.some(item => item.id === protectedId)) {
        const live = current.get(protectedId)
        if (live) next.push(live)
      }
      if (next.length !== state.messages.length || next.some((item, index) => item !== state.messages[index])) state.messages = next
      if (overlap <= 0) { state.nextCursor = page.next_cursor; state.hasMore = page.has_more }
      loadedHistoryId = id
      cacheHistory()
      state.recoveryNotice = ''
      if (!state.busy) void resumeActive()
      return true
    } catch {
      if (request === syncGeneration && generation === historyGeneration) {
        if (manual) state.recoveryNotice = '刷新失败，请稍后重试。'
        if (!state.busy && !state.switching) void resumeActive()
        return false
      }
    }
  }

  /** Invalidate outstanding pages when changing the history window. */
  function resetHistory(): void {
    historyGeneration++; state.historyRevision++
    loadedHistoryId = ''
    state.messages = []; state.nextCursor = null; state.hasMore = false; state.olderLoading = false; state.olderError = ''
    Object.assign(newer, { cursor: null, loading: false, error: '' })
  }
  /** Restore the most recent ten messages. */
  async function loadLatest(): Promise<void> {
    if (!state.activeId) return
    const conversationId = state.activeId
    if (!conversationId) return
    const generation = historyGeneration
    const page = await api.getMessages({ conversationId })
    if (state.activeId !== conversationId || generation !== historyGeneration) return
    state.messages = page.items; state.nextCursor = page.next_cursor; state.hasMore = page.has_more
    loadedHistoryId = conversationId
  }
  /** Merge an authoritative chronological tail while retaining already loaded earlier pages. */
  function mergeWindow(page: MessagePage): void {
    const first = state.messages[0]?.id
    const incoming = new Set(page.items.map(item => item.id))
    const overlap = state.messages.findIndex(item => incoming.has(item.id))
    const existing = new Map(state.messages.map(item => [item.id, item]))
    const prefix = overlap < 0 ? state.messages : state.messages.slice(0, overlap)
    const tail = page.items.map(item => { const current = existing.get(item.id); return current ? Object.assign(current, item) : item })
    state.messages = [...prefix, ...tail]
    if (!first || state.messages[0]?.id !== first) { state.nextCursor = page.next_cursor; state.hasMore = page.has_more }
  }
  /** Reconcile persisted output while retaining previously loaded history. */
  async function mergeLatest(): Promise<void> {
    const conversationId = state.activeId, generation = historyGeneration
    if (!conversationId) return
    const page = await api.getMessages({ conversationId })
    if (state.activeId === conversationId && generation === historyGeneration) mergeWindow(page)
  }
  /** Patch accepted records without clearing older history or issuing another remote request. */
  function acceptedTurn(result: SubmittedTurn): void {
    loadedHistoryId = result.conversation.id
    if (result.messages.items.some(item => item.id === result.run.message_id && (item.content || item.reasoning || item.activities?.length))) activeTiming?.output()
    if (result.replace_user_id) {
      historyGeneration++; state.historyRevision++; state.olderLoading = false; state.olderError = ''
      const cut = state.messages.findIndex(item => item.id === result.replace_user_id)
      state.messages = cut >= 0 ? state.messages.slice(0, cut + 1) : []
    }
    mergeWindow(result.messages)
    const conversation = state.conversations.find(item => item.id === result.conversation.id)
    if (conversation) Object.assign(conversation, result.conversation)
    else state.conversations.unshift(result.conversation)
    state.conversations.sort((left, right) => Number(right.is_pinned) - Number(left.is_pinned) || right.updated_at.localeCompare(left.updated_at))
  }
  /** Reconcile after releasing interaction locks; discard responses superseded by a new task or navigation. */
  function reconcileInBackground(): void {
    const id = state.activeId, generation = historyGeneration, observation = observationGeneration
    if (!id || detaching || observationInterrupted || newer.cursor) return
    void Promise.all([api.getMessages({ conversationId: id }), api.listConversations()]).then(([page, conversations]) => {
      if (state.activeId !== id || historyGeneration !== generation || observationGeneration !== observation || state.busy || state.loading) return
      mergeWindow(page)
      state.conversations = conversations
      if (titleDeadline > Date.now() && conversations.some(item => item.title_mode === 'pending')) { clearTimeout(titleTimer); titleTimer = setTimeout(() => { void refresh().catch(() => {}) }, 1500) }
    }).catch(() => { /* A background refresh cannot turn an accepted reply into an apparent send failure. */ })
  }
  /** Prepend a cursor page and ignore responses from an earlier conversation. */
  async function loadOlder(): Promise<void> {
    if (state.loading || state.olderLoading || !state.hasMore || !state.nextCursor) return
    const generation = historyGeneration
    const conversationId = state.activeId
    state.olderLoading = true; state.olderError = ''
    try {
      const page = await api.getMessages({ conversationId, before: state.nextCursor })
      if (generation !== historyGeneration) return
      const known = new Set(state.messages.map(item => item.id))
      state.messages = [...page.items.filter(item => !known.has(item.id)), ...state.messages]
      state.nextCursor = page.next_cursor; state.hasMore = page.has_more
    } catch (error) { if (generation === historyGeneration) state.olderError = String(error) }
    finally { if (generation === historyGeneration) state.olderLoading = false }
  }

  /** Append a page following the historical window without skipping unseen messages. */
  async function loadNewer(): Promise<void> {
    if (state.loading || newer.loading || !newer.cursor) return
    const generation = historyGeneration
    newer.loading = true; newer.error = ''
    try {
      const page = await getMessageWindow({ conversationId: state.activeId, anchor: newer.cursor, after: true })
      if (historyGeneration !== generation) return
      const known = new Set(state.messages.map(item => item.id))
      state.messages = [...state.messages, ...page.items.filter(item => !known.has(item.id))]
      newer.cursor = page.newer_cursor
      if (!newer.cursor) void resumeActive()
    } catch (error) { if (historyGeneration === generation) newer.error = String(error) }
    finally { if (historyGeneration === generation) newer.loading = false }
  }

  /** Open a search result without canceling generation or changing its archive state. */
  async function jumpTo(conversationId: string, anchor?: string): Promise<void> {
    if (state.loading || state.switching || state.selectionSaving || state.submitting) throw new Error('聊天正在切换，请稍后重试')
    state.loading = true
    try {
      const page = await getMessageWindow({ conversationId, anchor })
      await drafts.flush()
      await reconnectBrowser()
      cacheHistory()
      resetHistory()
      state.activeId = conversationId
      targetConversation.value = page.conversation
      restoreSelection(page.conversation)
      state.messages = page.items; state.nextCursor = page.next_cursor; state.hasMore = page.has_more
      loadedHistoryId = conversationId
      newer.cursor = page.newer_cursor
      state.error = ''; state.recoveryNotice = ''
      if (!newer.cursor) void resumeActive()
    } finally { state.loading = false }
  }

  /** Fetch the latest page in one request and reattach to any active reply. */
  async function returnLatest(): Promise<boolean> {
    if (!newer.cursor || state.loading || state.switching || state.selectionSaving) return false
    const conversationId = state.activeId
    state.loading = true
    try {
      const page = await api.getMessages({ conversationId })
      resetHistory()
      state.messages = page.items; state.nextCursor = page.next_cursor; state.hasMore = page.has_more
      loadedHistoryId = conversationId
      state.error = ''
      void resumeActive()
      return true
    } catch (error) { state.error = String(error); return false }
    finally { state.loading = false }
  }

  /** Ignore obsolete model and protocol overrides from cached conversation rows. */
  function validModelSelection(selection: ModelSelection): ModelSelection {
    if (selection.connection_id && preferences.settings &&
        !preferences.settings.connections.some(profile => profile.id === selection.connection_id && !profile.image_only)) {
      return { connection_id: '', model: '' }
    }
    return selection
  }
  watch(() => [preferences.settings?.connections, state.selection.connection_id], () => {
    const selection = validModelSelection(state.selection)
    if (selection !== state.selection) state.selection = selection
  }, { flush: 'sync' })

  /** Restore this conversation's model choice or follow the globally active profile. */
  function restoreSelection(conversation?: Conversation): void {
    const settings = useSettingsStore().settings
    const saved = conversation?.persona_ids?.length ? conversation.persona_ids : conversation?.persona_id ? [conversation.persona_id] : []
    const valid = settings ? saved.filter(id => settings.personas.some(profile => profile.id === id)) : saved
    const resolved = saved.length && !valid.length && settings ? [settings.default_persona_id] : valid
    state.personaIds = MULTI_PERSONA_DISCUSSION_ENABLED ? resolved : resolved.slice(0, 1)
    state.personaId = state.personaIds[0] ?? ''
    state.selection = validModelSelection({ connection_id: conversation?.connection_id ?? '', model: conversation?.model ?? '', model_mode: conversation?.model_mode || undefined })
  }

  /** Refresh the sidebar without changing the active conversation. */
  async function refresh(): Promise<void> {
    state.conversations = await api.listConversations()
    clearTimeout(titleTimer)
    if (titleDeadline > Date.now() && state.conversations.some(item => item.title_mode === 'pending')) {
      titleTimer = setTimeout(() => { void refresh().catch(error => { state.error = String(error) }) }, 1000)
    }
  }
  /** Restore initial history and retain an already active stream across page navigation. */
  async function initialize(): Promise<void> {
    if (newer.cursor) return
    if (remoteDesktop) {
      if (state.loading || state.switching) return
      if (loadedHistoryId && loadedHistoryId === state.activeId) { await syncHistory(); return }
      const generation = switchGeneration
      state.loading = true
      try { await syncHistory(true, false) }
      finally { if (generation === switchGeneration) state.loading = false }
      return
    }
    if (silentMobile()) { await syncHistory(); return }
    if (state.busy || state.loading || state.selectionSaving) return
    state.loading = true
    state.error = ''
    try {
      resetHistory()
      await refresh()
      if (!state.activeId && state.conversations[0]) state.activeId = state.conversations[0].id
      await loadLatest()
      restoreSelection(viewedConversation.value); void resumeActive()
    } catch (error) { state.error = String(error) }
    finally { state.loading = false }
  }
  /** Reserve one local observer; aborting it never cancels the server task. */
  function beginObservation(): void {
    runEvents.cancel(); observationGeneration++; stopping = false; detaching = false; backgrounded = document.visibilityState === 'hidden'; observationInterrupted = false; interruptedRun = null; state.recoveryNotice = ''; controller = new AbortController()
    streamSettled = new Promise<void>(resolve => { settleStream = resolve })
  }
  /** Suppress only background transport interruptions; model errors and authentication remain visible. */
  function backgroundInterruption(error: unknown): boolean {
    const mobile = window.matchMedia('(max-width: 767px)').matches
    if (!webClient || !mobile || !backgrounded || !browserSession.authenticated || !state.run || !(error instanceof StreamTransportError)) return false
    observationInterrupted = true
    state.recoveryNotice = remoteDesktop ? '连接已暂停，点击刷新查看最新结果。' : '连接已暂停，正在等待恢复。'
    interruptedRun = { conversationId: state.activeId, run: state.run }
    if (!remoteDesktop) void streamSettled.then(resumeForeground)
    return true
  }
  /** Resume only an interrupted observation when its conversation is still open. */
  async function resumeForeground(): Promise<void> {
    const previous = interruptedRun
    if (!previous || previous.conversationId !== state.activeId || document.visibilityState !== 'visible' ||
      !browserSession.authenticated || state.busy || state.switching || state.submitting || newer.cursor || viewingArchive.value) return
    await resumeActive(previous.run)
  }

  /** Reattach to the viewed conversation without claiming ownership of model generation. */
  async function resumeActive(knownRun?: Run): Promise<void> {
    if (!state.activeId || state.busy || state.switching || newer.cursor || viewingArchive.value) return
    const id = state.activeId
    state.busy = true; beginObservation()
    try {
      const run = knownRun ?? await api.getActiveRun({ conversationId: id, signal: controller?.signal })
      if (!run || detaching || state.activeId !== id) return
      runConversationId.value = id
      state.run = run
      await api.streamRun({ runId: run.id, signal: controller!.signal, onEvent: receiveEvent, observe: true })
    } catch (error) { if (!stopping && !detaching && !backgroundInterruption(error)) state.error = `连接已中断，请刷新聊天恢复：${String(error)}` }
    finally {
      runEvents.flush()
      const observed = !!state.run
      state.busy = false; state.run = null; controller = undefined; settleStream?.(); settleStream = undefined
      if (observed) reconcileInBackground()
    }
  }
  /** Detach the current observer and settle its cleanup before changing the viewed conversation. */
  async function reconnectBrowser(): Promise<void> {
    if (state.busy) { detaching = true; controller?.abort(); await streamSettled; detaching = false }
  }
  /** Manually restore authoritative chat data and its existing output without creating or cancelling a model task. */
  async function refreshCurrent(): Promise<boolean | undefined> {
    if (newer.cursor) return returnLatest()
    if (remoteDesktop || silentMobile()) return syncHistory(true)
    if (state.loading || state.selectionSaving) return
    state.loading = true; state.recoveryNotice = ''
    try { await drafts.flush(); await reconnectBrowser(); state.loading = false; await initialize(); return !state.error }
    catch (error) { state.error = String(error); return false }
    finally { state.loading = false }
  }
  /** Paint the target history immediately, then detach the old observer and reconcile. */
  async function selectRemote(id: string): Promise<void> {
    if (state.submitting || (id === state.activeId && !newer.cursor && loadedHistoryId === id)) return
    const generation = ++switchGeneration
    runEvents.flush()
    cacheHistory()
    const cached = historyCache.get(id)
    state.switching = true
    state.loading = !cached
    state.pendingConversationId = id
    state.error = ''; state.recoveryNotice = ''
    resetHistory()
    state.activeId = id
    restoreSelection(state.conversations.find(item => item.id === id))
    if (cached) {
      state.messages = cached.items; state.nextCursor = cached.next_cursor; state.hasMore = cached.has_more
      loadedHistoryId = id
    }
    void drafts.flush().catch(() => { /* Retain the conversation's pending draft for retry. */ })
    await reconnectBrowser()
    if (generation !== switchGeneration) return
    state.switching = false
    state.pendingConversationId = ''
    try { await syncHistory(!cached, false) }
    finally { if (generation === switchGeneration) state.loading = false }
  }
  /** Switch observers while the previous conversation continues generating in the backend. */
  async function select(id: string): Promise<void> {
    if ((state.loading && !state.switching && !remoteDesktop) || state.selectionSaving) return
    if (remoteDesktop) return selectRemote(id)
    const generation = ++switchGeneration
    const silent = silentMobile()
    state.loading = !silent; state.switching = true; state.pendingConversationId = id
    state.error = ''; state.recoveryNotice = ''
    if (!silent) resetHistory()
    switchQueue = switchQueue.catch(() => {}).then(async () => {
      let resume = false
      try {
        await drafts.flush(); await reconnectBrowser()
        if (generation !== switchGeneration) return
        if (silent) { cacheHistory(); resetHistory() }
        state.activeId = id; restoreSelection(state.conversations.find(item => item.id === id))
        if (silent) {
          const cached = historyCache.get(id)
          if (cached) { state.messages = cached.items; state.nextCursor = cached.next_cursor; state.hasMore = cached.has_more }
          resume = true
          return
        }
        await refresh()
        if (generation !== switchGeneration) return
        await loadLatest()
        resume = generation === switchGeneration
      } catch (error) { if (generation === switchGeneration) state.error = String(error) }
      finally {
        if (generation === switchGeneration) {
          state.loading = false; state.switching = false; state.pendingConversationId = ''
          if (silent && resume) void syncHistory()
        }
      }
      if (resume && generation === switchGeneration) void resumeActive()
    })
    await switchQueue
  }
  /** Create a new conversation without discarding an in-flight answer. */
  async function newConversation(): Promise<void> {
    if (state.loading || state.selectionSaving) return
    state.loading = true
    state.error = ''; state.recoveryNotice = ''
    try { await drafts.flush(); await reconnectBrowser(); const conversation = await api.createConversation(); state.activeId = conversation.id; resetHistory(); restoreSelection(); await refresh() }
    catch (error) { state.error = String(error) }
    finally { state.loading = false }
  }
  /** Remove all persisted conversation data and select the nearest remaining entry. */
  async function remove(conversationId: string, cleanupToken?: string): Promise<boolean> {
    if (state.loading || state.selectionSaving) return false
    state.loading = true; state.error = ''
    try {
      await drafts.flush(); if (state.activeId === conversationId) await reconnectBrowser()
      const result = await api.deleteConversation({ conversationId, cleanupToken })
      attachments.forget(conversationId); drafts.forget(conversationId); await refresh(); await notifications.load()
      if (result.workspace_cleanup_skipped) state.error = '对话已删除，部分生成文件因发生变化或无法访问而保留。'
      historyCache.delete(conversationId)
      if (state.activeId === conversationId) {
        state.activeId = state.conversations[0]?.id ?? ''
        resetHistory(); await loadLatest()
        restoreSelection(state.conversations[0]); state.run = null; void resumeActive()
      }
      return true
    } catch (error) { state.error = String(error); return false }
    finally { state.loading = false }
  }
  /** Move a conversation between lists while preserving history and drafts. */
  async function setArchived(conversationId: string, archived: boolean): Promise<void> {
    if (state.loading || state.switching || state.selectionSaving || state.submitting || (archived && state.activeId === conversationId && state.busy)) {
      throw new Error('请等待当前对话操作完成')
    }
    state.selectionSaving = true
    try {
      if (archived) await drafts.flush()
      const updated = await api.archiveConversation({ conversationId, archived })
      if (archived) {
        state.conversations = state.conversations.filter(item => item.id !== conversationId)
        historyCache.delete(conversationId)
        if (state.activeId === conversationId) {
          state.activeId = state.conversations[0]?.id ?? ''
          resetHistory()
          restoreSelection(state.conversations[0])
          state.run = null
          await loadLatest()
          void resumeActive()
        }
      } else {
        state.conversations = [...state.conversations.filter(item => item.id !== conversationId), updated]
          .sort((a, b) => Number(b.is_pinned) - Number(a.is_pinned) || b.updated_at.localeCompare(a.updated_at))
      }
    } finally { state.selectionSaving = false }
  }
  /** Persist sidebar priority without changing the viewed conversation or its draft. */
  async function setPinned(conversationId: string, pinned: boolean): Promise<void> {
    if (state.busy || state.loading || state.selectionSaving) return
    state.selectionSaving = true; state.error = ''
    try { await api.pinConversation({ conversationId, pinned }); await refresh() }
    catch (error) { state.error = String(error) }
    finally { state.selectionSaving = false }
  }
  /** Rename a saved conversation and refresh titles in completion reminders. */
  async function rename(conversationId: string, title: string): Promise<boolean> {
    if (state.busy || state.loading || state.selectionSaving) return false
    state.loading = true; state.error = ''
    try {
      const updated = await api.renameConversation({ conversationId, title })
      const index = state.conversations.findIndex(item => item.id === conversationId)
      if (index >= 0) state.conversations[index] = updated
      void notifications.load()
      return true
    } catch (error) { state.error = String(error); return false }
    finally { state.loading = false }
  }
  /** Save a model override for future turns, including while the current turn streams. */
  async function setModel(selection: ModelSelection): Promise<boolean> {
    if (state.selectionSaving || state.loading) return false
    state.selectionSaving = true; state.error = ''
    try {
      if (state.activeId) {
        const updated = await api.setConversationModel({ conversationId: state.activeId, selection })
        const index = state.conversations.findIndex(item => item.id === state.activeId)
        if (index >= 0) state.conversations[index] = updated
      }
      state.selection = { ...selection }
      return true
    } catch (error) { state.error = String(error); return false }
    finally { state.selectionSaving = false }
  }
  /** Verify an inherited or restored Responses selection before submitting the turn. */
  async function prepareModelForSend(): Promise<string> {
    const conversationId = state.activeId
    const preferences = useSettingsStore().settings
    const persona = preferences?.personas.find(item => item.id === (state.personaId || preferences.default_persona_id))
    const connectionId = persona?.connection_id || state.selection.connection_id || preferences?.active_connection_id
    const connection = preferences?.connections.find(item => item.id === connectionId)
    const model = (persona?.connection_id ? persona.model : state.selection.model) || connection?.model
    if (!connection || !model) return ''
    const mode = ((!persona?.connection_id && state.selection.model_mode) || connection.model_configurations?.[model]?.mode)
    if (mode !== 'responses') return ''
    try {
      await verifyResponses({ connection, model })
    } catch (error) {
      if (state.activeId !== conversationId || state.switching) return ''
      if (!responsesUnsupported(error)) throw error
      await testConnection({ connection: { ...connection, model, model_mode: 'chat_completions' } })
      if (state.activeId !== conversationId || state.switching) return ''
      if (persona?.connection_id) throw new Error('当前人格绑定的 Responses 模型不可用，请到模型设置检查该配置。')
      if (!await setModel({ connection_id: connection.id, model, model_mode: 'chat_completions' })) {
        throw new Error(state.error || '无法切换到 Chat Completions')
      }
      return 'Responses 验证失败，已切换到 Chat Completions。'
    }
    return ''
  }
  /** Save the next reply style without changing the current task snapshot. */
  async function setPersona(personaId: string): Promise<void> {
    if (state.selectionSaving || state.loading) return
    state.selectionSaving = true; state.error = ''
    try {
      if (state.activeId) {
        const updated = await api.setConversationPersona({ conversationId: state.activeId, personaId })
        const index = state.conversations.findIndex(item => item.id === state.activeId)
        if (index >= 0) state.conversations[index] = updated
      }
      state.personaId = personaId
    } catch (error) { state.error = String(error) }
    finally { state.selectionSaving = false }
  }
  /** Batch mobile token rendering while keeping control events and ownership checks immediate. */
  function receiveEvent(event: RunEvent): void {
    if (!state.run || stopping || detaching || state.switching) return
    if ((event.type === 'text' || event.type === 'reasoning') && event.text) activeTiming?.output()
    runEvents.receive(event)
  }
  /** Apply one event only to its originating assistant message. */
  function applyEvent(event: RunEvent): void {
    if (!state.run || stopping || detaching || state.switching) return
    if ((['text', 'reasoning', 'tool'].includes(event.type) && event.text) || event.type === 'snapshot' && event.messages?.some(item => item.role === 'assistant' && (item.content || item.reasoning))) activeTiming?.output()
    if (event.type === 'snapshot' && event.messages) {
      const incoming = new Set(event.messages.map(item => item.id))
      state.messages = [...state.messages.filter(item => !incoming.has(item.id)), ...event.messages].filter(item => !['member_join', 'member_leave'].includes(item.event_kind ?? ''))
      return
    }
    if ((event.type === 'speaker' || event.type === 'member_event') && event.item) {
      if (['member_join', 'member_leave'].includes(event.item.event_kind ?? '')) return
      const item = { ...event.item, ...(event.type === 'speaker' && event.item.role === 'assistant' ? { content: '', reasoning: '', activities: [], status: 'running' as const } : {}) }
      const index = state.messages.findIndex(message => message.id === item.id)
      if (index < 0) state.messages.push(item)
      else state.messages[index] = item
      return
    }
    if (event.type === 'done' && event.discussion) { state.run.status = event.status ?? 'failed'; titleDeadline = Date.now() + 15000; return }
    const message = state.messages.find(item => item.id === (event.message_id ?? state.run?.message_id))
    if (!message) return
    if (event.type === 'text') message.content += event.text ?? ''
    if (event.type === 'reset') message.content = event.text ?? ''
    if (event.type === 'reasoning') message.reasoning += event.text ?? ''
    if (event.type === 'sources') message.web_sources = event.sources ?? []
    if (event.type === 'citations') { const items = new Map((message.citations ?? []).map(item => [item.id, item])); for (const item of event.items ?? []) items.set(item.id, item); message.citations = [...items.values()] }
    if (event.type === 'tool') { message.activities ??= []; message.activities.push({ text: event.text ?? '', level: event.level ?? 'info', artifacts: event.artifacts, reasoning_offset: event.reasoning_offset, execution_id: event.execution_id, execution_stage: event.execution_stage, tool_confirmation: event.tool_confirmation, workspace_approval: event.workspace_approval, command_approval: event.command_approval, command_detail: event.command_detail, capability_notice: event.capability_notice, created_at: event.created_at ?? new Date().toISOString() }) }
    if (event.type === 'error') { message.error = event.message ?? '响应失败' }
    if (event.type === 'done' || event.type === 'reply_done') { message.started_at = event.started_at ?? message.started_at; message.finished_at = event.finished_at ?? message.finished_at; message.duration_ms = event.duration_ms ?? message.duration_ms; message.token_usage = event.token_usage ?? message.token_usage; message.model_request_count = event.model_request_count ?? message.model_request_count; message.status = event.status ?? 'failed'; if (event.type === 'done') state.run.status = message.status; if (message.status === 'completed') titleDeadline = Date.now() + 15000 }
  }
  /** Submit a turn and observe it until completion, explicit stop or navigation detachment. */
  async function send(text: string, references: CapabilityReference[]): Promise<boolean> {
    if (state.switching) return false
    if (state.submitting) return false
    const submission = ++submissionGeneration
    state.submitting = true
    const timing = createChatTiming('send')
    let observing = false, accepted = false
    try {
      if (state.busy && !await pauseForEdit()) return false
      if ((!text.trim() && !drafts.get(state.activeId).attachment_ids.length) || attachments.blocked(state.activeId) || state.busy || state.loading || state.selectionSaving) return false
      const sourceId = state.activeId
      const modeNotice = await prepareModelForSend()
      if (sourceId !== state.activeId || state.switching || submission !== submissionGeneration) return false
      const defaults = { initial_persona_id: state.personaId, initial_connection_id: state.selection.connection_id, initial_model: state.selection.model, initial_model_mode: state.selection.model_mode,
        initial_workspace: sourceId ? undefined : scratchWorkspace.value,
        initial_workspace_paused: sourceId ? undefined : scratchWorkspacePaused.value }
      beginObservation(); activeTiming = timing; observing = true; state.busy = true; state.error = modeNotice; state.recoveryNotice = ''; stopping = false
      await drafts.load()
      let submittedRevision = ''
      const result = await drafts.submit(sourceId, (snapshot, baseRevision) => {
        submittedRevision = snapshot.revision
        return submitTurn({ conversation_id: sourceId, text, draft_revision: snapshot.revision, draft_base_revision: baseRevision, draft_references: snapshot.references,
          capability_references: messageCapabilities(references),
          ...defaults,
          attachment_ids: [...snapshot.attachment_ids], skill_ids: references.filter(item => item.kind === 'skill').map(item => item.id), tool_names: references.filter(item => item.kind === 'tool').map(item => item.id),
          knowledge_ids: references.some(item => item.kind === 'knowledge') ? references.filter(item => item.kind === 'knowledge' && item.id !== '__none__').map(item => item.id) : null,
          use_memory: references.some(item => item.kind === 'cognition' && item.id.endsWith('memory')) ? references.some(item => item.kind === 'cognition' && item.id === 'memory') : null,
          use_graph: references.some(item => item.kind === 'cognition' && item.id.endsWith('graph')) ? references.some(item => item.kind === 'cognition' && item.id === 'graph') : null })
      })
      accepted = true; timing.accept()
      if (!sourceId && drafts.get(sourceId).revision !== submittedRevision) drafts.adopt(result.conversation.id)
      drafts.consumed(sourceId, submittedRevision)
      if (!sourceId) { scratchWorkspace.value = ''; scratchWorkspacePaused.value = false }
      state.activeId = result.conversation.id; runConversationId.value = result.conversation.id; state.run = result.run; acceptedTurn(result); state.submitting = false
      await api.streamRun({ runId: result.run.id, signal: controller!.signal, onEvent: receiveEvent })
    } catch (error) {
      if (!stopping && !detaching && !backgroundInterruption(error)) state.error = String(error)
    } finally {
      if (submission === submissionGeneration) state.submitting = false
      if (observing) {
        runEvents.flush()
        timing.finish(state.run?.id ?? '', stopping || state.run?.status === 'cancelled' ? 'cancelled' : state.run?.status === 'completed' ? 'completed' : state.run?.status === 'failed' ? 'failed' : accepted ? 'interrupted' : 'failed'); activeTiming = undefined
        state.busy = false; state.run = null; controller = undefined
        settleStream?.(); settleStream = undefined
        if (accepted) reconcileInBackground()
        void notifications.load()
      }
    }
    return accepted
  }
  /** Delete complete turns and restore a fresh history cursor without touching other conversations. */
  async function removeTurns(turnIds: string[]): Promise<boolean> {
    if (state.loading || state.selectionSaving) return false
    state.loading = true; state.error = ''
    try {
      await reconnectBrowser()
      await api.deleteTurns({ conversationId: state.activeId, turnIds })
      resetHistory(); await loadLatest(); await refresh(); await notifications.load(); void resumeActive()
      return true
    } catch (error) { state.error = String(error); void resumeActive(); return false }
    finally { state.loading = false }
  }
  /** Save the active persona without touching the conversation's current input. */
  async function setPersonas(personaIds: string[]): Promise<void> {
    if (state.selectionSaving || state.loading) return
    if (!MULTI_PERSONA_DISCUSSION_ENABLED && personaIds.length !== 1) { state.error = '当前每个对话只能选择一个人格'; return }
    state.selectionSaving = true; state.error = ''
    try {
      if (!state.activeId && personaIds.length > 1) {
        await drafts.flush()
        const conversation = await api.createConversation()
        drafts.adopt(conversation.id); state.activeId = conversation.id
        if (state.personaId) await api.setConversationPersona({ conversationId: conversation.id, personaId: state.personaId })
        if (state.selection.connection_id && state.selection.model) await api.setConversationModel({ conversationId: conversation.id, selection: state.selection })
      }
      if (state.activeId) {
        await api.setConversationPersonas({ conversationId: state.activeId, personaIds })
        await refresh()
        if (!state.busy) await mergeLatest()
      }
      state.personaIds = [...personaIds]; state.personaId = personaIds[0] ?? ''
    } catch (error) { state.error = String(error) }
    finally { state.selectionSaving = false }
  }
  /** Resume the current topic without consuming an unsent draft. */
  async function continueDiscussion(): Promise<void> {
    if (!MULTI_PERSONA_DISCUSSION_ENABLED) return
    if (state.busy || state.loading || state.selectionSaving) return
    const conversationId = state.activeId
    state.busy = true; state.error = ''; beginObservation()
    try {
      state.error = await prepareModelForSend()
      if (conversationId !== state.activeId || controller?.signal.aborted) return
      const resumed = await api.continueDiscussion({ conversationId })
      runConversationId.value = conversationId
      state.run = resumed
      await mergeLatest()
      await api.streamRun({ runId: state.run.id, signal: controller!.signal, onEvent: receiveEvent })
    } catch (error) {
      if (!stopping && !detaching && !backgroundInterruption(error)) state.error = String(error)
    } finally {
      if (!detaching && !observationInterrupted) { try { await mergeLatest(); await refresh() } catch (error) { state.error = String(error) } }
      state.busy = false; state.run = null; controller = undefined
      settleStream?.(); settleStream = undefined; void notifications.load()
    }
  }
  /** Block late events immediately, then cancel the owned backend task. */
  async function stop(): Promise<void> {
    if (!state.run || stopping) return
    const target = state.run, observer = controller, conversationId = state.activeId
    runEvents.flush(); stopping = true
    try {
      const stopped = await api.cancelRun({ runId: target.id })
      if (state.run?.id === target.id) state.run.status = stopped.status
      if (state.activeId === conversationId) for (const item of state.messages) if ((item.id === stopped.message_id || target.discussion && item.role === 'assistant') && ['running', 'pending'].includes(item.status)) item.status = stopped.status
      observer?.abort()
    } catch (error) { state.error = `停止失败：${String(error)}，可再次尝试`; stopping = false }
  }
  /** Wait for both upstream cancellation and the old SSE owner to finish its cleanup. */
  async function pauseForEdit(): Promise<boolean> {
    if (state.busy && !state.run) return false
    if (state.run) await stop()
    if (!stopping && state.busy) return false
    await streamSettled
    return !state.busy
  }
  /** Regenerate through the validated rewind endpoint while retaining message-local failures. */
  async function regenerate(input: RegenerateMessageInput, acceptedCallback?: () => void): Promise<boolean> {
    if (state.busy || state.loading || state.selectionSaving || input.conversationId !== state.activeId) return false
    const target = state.messages.find(item => item.id === input.messageId)
    if (target) target.action_error = ''
    state.busy = true; state.error = ''; beginObservation()
    const timing = createChatTiming(input.mode); activeTiming = timing
    let accepted = false
    try {
      state.error = await prepareModelForSend()
      if (input.conversationId !== state.activeId || controller?.signal.aborted) return false
      const result = await api.regenerateMessage(input)
      timing.accept(); runConversationId.value = input.conversationId; state.run = result.run; acceptedTurn(result)
      accepted = true; timing.accept()
      acceptedCallback?.()
      await api.streamRun({ runId: state.run.id, signal: controller!.signal, onEvent: receiveEvent })
    } catch (error) {
      if (!stopping && !detaching && !backgroundInterruption(error)) {
        if (target && !accepted) target.action_error = String(error)
        else state.error = String(error)
      }
    } finally {
      runEvents.flush()
      timing.finish(state.run?.id ?? '', stopping || state.run?.status === 'cancelled' ? 'cancelled' : state.run?.status === 'completed' ? 'completed' : state.run?.status === 'failed' ? 'failed' : accepted ? 'interrupted' : 'failed'); activeTiming = undefined
      state.busy = false; state.run = null; controller = undefined
      settleStream?.(); settleStream = undefined
      if (accepted) reconcileInBackground()
      void notifications.load()
    }
    return accepted
  }
  return { state, canStopCurrentRun, newer, workspacePath, workspaceActive, setWorkspace, setWorkspaceActive, viewedConversation, viewingArchive, jumpTo, loadNewer, returnLatest, removeTurns, refreshCurrent, syncHistory, resumeForeground, reconnectBrowser, pauseForEdit, regenerate, initialize, loadOlder, select, newConversation, remove, rename, setArchived, setPinned, setPersona, setPersonas, continueDiscussion, setModel, send, stop }
})
