<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { confirmConversationDeletion } from '@/views/chat/confirmConversationDeletion'
import { getMessages, listArchivedConversations, type ArchivedConversation } from '@/api/chat'
import { useChatStore } from '@/stores/chat'
import type { Message } from '@/types/chat'
import MessageContent from '@/views/chat/components/MessageContent.vue'
import ChatAttachmentStrip from '@/views/chat/components/ChatAttachmentStrip.vue'

const chat = useChatStore()
const items = ref<ArchivedConversation[]>([])
const query = ref('')
const loading = ref(false)
const restoring = ref('')
const deleting = ref('')
const mutating = computed(() => !!restoring.value || !!deleting.value)
const error = ref('')
const selected = ref<ArchivedConversation | null>(null)
const messages = ref<Message[]>([])
const cursor = ref<string | null>(null)
const reading = ref(false)
const readError = ref('')
let revision = 0
const filtered = computed(() => items.value.filter(item => item.title.toLowerCase().includes(query.value.trim().toLowerCase())))

/** Refresh the current account's archive. */
async function load(): Promise<void> {
  if (loading.value || mutating.value) return
  loading.value = true
  error.value = ''
  try { items.value = await listArchivedConversations() }
  catch (failure) { error.value = String(failure) }
  finally { loading.value = false }
}

/** Read a saved message page and discard responses for a closed preview. */
async function read(older = false): Promise<void> {
  if (!selected.value || reading.value || (older && !cursor.value)) return
  const conversationId = selected.value.id
  const ticket = ++revision
  reading.value = true
  readError.value = ''
  try {
    const page = await getMessages({ conversationId, before: older ? cursor.value ?? undefined : undefined })
    if (ticket !== revision) return
    messages.value = older ? [...page.items, ...messages.value] : page.items
    cursor.value = page.has_more ? page.next_cursor : null
  } catch (failure) {
    if (ticket === revision) readError.value = String(failure)
  } finally { if (ticket === revision) reading.value = false }
}

/** Close the preview and invalidate any in-flight message read. */
function close(): void {
  revision++
  selected.value = null
  messages.value = []
  cursor.value = null
  reading.value = false
  readError.value = ''
}

/** Open a conversation for read-only review. */
function open(item: ArchivedConversation): void {
  close()
  selected.value = item
  void read()
}

/** Return a conversation to the sidebar and remove it from this list. */
async function restore(id: string): Promise<void> {
  if (mutating.value || loading.value) return
  restoring.value = id
  error.value = ''
  try {
    await chat.setArchived(id, false)
    items.value = items.value.filter(item => item.id !== id)
    if (selected.value?.id === id) close()
  } catch (failure) { error.value = String(failure) }
  finally { restoring.value = '' }
}

/** Confirm permanent deletion, then reuse the sidebar's full conversation cleanup. */
async function remove(item: ArchivedConversation): Promise<void> {
  if (mutating.value || loading.value) return
  deleting.value = item.id
  error.value = ''
  try {
    const token = await confirmConversationDeletion(
      item.id,
      `永久删除「${item.title}」？聊天记录无法恢复，仅由这段对话支持的记忆和图谱记录也会清理。`,
      '删除归档聊天',
    )
    if (!(await chat.remove(item.id, token))) {
      error.value = chat.state.error || '请等待当前对话操作完成后重试。'
      return
    }
    items.value = items.value.filter(entry => entry.id !== item.id)
    if (selected.value?.id === item.id) close()
  } catch (failure) {
    if (failure !== 'cancel' && failure !== 'close') error.value = String(failure)
  } finally { deleting.value = '' }
}

onMounted(load)
</script>

<template>
  <section class="archive-workspace" aria-label="归档聊天">
    <h2 class="settings-module-title">归档聊天</h2>
    <div class="archive-tools">
      <el-input v-model="query" clearable aria-label="按标题查找归档聊天" placeholder="按标题查找" />
      <el-button :loading="loading" :disabled="mutating" @click="load">刷新</el-button>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <el-empty v-if="!loading && !error && !filtered.length" :description="query.trim() ? '没有匹配的归档聊天' : '暂无归档聊天'" :image-size="56" />
    <article v-for="item in filtered" :key="item.id" class="archive-row">
      <div class="archive-title">
        <strong>{{ item.title }}</strong>
        <small>{{ new Date(item.archived_at).toLocaleString() }}</small>
      </div>
      <el-button text @click="open(item)">查看</el-button>
      <el-button text :loading="restoring === item.id" :disabled="mutating || loading" @click="restore(item.id)">取消归档</el-button>
      <el-button text type="danger" :loading="deleting === item.id" :disabled="mutating || loading" @click="remove(item)">删除</el-button>
    </article>
    <el-drawer :model-value="!!selected" :title="selected?.title || '归档聊天'" size="min(680px, 94vw)" header-class="management-drawer-header" append-to-body
      :close-on-click-modal="false" :close-on-press-escape="false" @update:model-value="!$event && close()">
      <p v-if="reading && !messages.length" role="status">正在读取消息…</p>
      <p v-if="readError" class="error" role="alert">{{ readError }} <el-button text @click="read(!!cursor)">重试</el-button></p>
      <el-button v-if="cursor" :loading="reading" @click="read(true)">查看更早消息</el-button>
      <el-empty v-if="!reading && !readError && !messages.length" description="这段对话没有消息" :image-size="48" />
      <article v-for="message in messages" :key="message.id" class="archive-message">
        <strong>{{ message.role === 'user' ? '你' : message.role === 'assistant' ? message.assistant_name || '渡鸦' : '对话记录' }}</strong>
        <ChatAttachmentStrip :items="message.attachments ?? []" />
        <MessageContent :text="message.content" :markdown="message.role === 'assistant'" />
      </article>
      <template #footer>
        <div class="management-drawer-footer">
          <el-button v-if="selected" :loading="!!restoring" @click="restore(selected.id)">取消归档</el-button>
          <el-button @click="close">关闭</el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped lang="scss">
.archive-tools, .archive-row { display: flex; align-items: center; gap: 8px; }
.archive-tools { margin-bottom: 16px; .el-input { max-width: 320px; } }
.archive-row {
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
  .el-button { margin: 0; }
}
.archive-title {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
  small { display: block; color: var(--text-muted); margin-top: 3px; }
}
.archive-message { padding: 12px 0; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
@media (max-width: 480px) {
  .archive-row { flex-wrap: wrap; }
  .archive-title { flex-basis: 100%; }
}
</style>
