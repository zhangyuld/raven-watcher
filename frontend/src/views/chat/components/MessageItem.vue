<script setup lang="ts">
import type { Message } from '@/types/chat'
import UserMessageBody from './UserMessageBody.vue'
import { useMessageTiming } from '@/hooks/chat/useMessageTiming'
import MessageContent from '@/views/chat/components/MessageContent.vue'
import MessageTaskProcess from './MessageTaskProcess.vue'
import MessageReferences from './MessageReferences.vue'
import MessageExtractions from './MessageExtractions.vue'
import MessageArtifacts from './MessageArtifacts.vue'
import MessageTokenUsage from './MessageTokenUsage.vue'
import MessageModelInputs from './MessageModelInputs.vue'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import ChatAttachmentStrip from './ChatAttachmentStrip.vue'
import { projectReferences } from '@/views/chat/utils/references'
import { computed, ref } from 'vue'
import SourcePreview from '@/views/knowledge/components/SourcePreview.vue'
import { Delete, EditPen } from '@element-plus/icons-vue'
/** Message-local citation selection, independent of the active conversation. */
const citationId = ref('')
const extractionOpen = ref(false)
const referencesOpen = ref(false)
/** One persisted or streaming message and the saved persona labels. */
const props = defineProps<{ message: Message; assistantName: string; userName: string; mobile?: boolean; actionDisabled?: boolean; replyLabel?: string; continueDisabled?: boolean; showContinue?: boolean; selecting?: boolean; selected?: boolean }>()
/** The workspace owns cancellation and history replacement; cards only request explicit actions. */
const emit = defineEmits<{ edit: [message: Message]; retry: [message: Message]; locate: [id: string]; continue: []; select: [message: Message]; taskOpen: [id: string]; taskClose: [id: string] }>()
/** Remove the trailing blank rows of document messages at display time. */
const compactDocument = computed(() => props.mobile && props.message.attachments?.some(item => item.kind === 'document'))
const userText = computed(() => {
  const text = props.message.content
  if (!compactDocument.value) return text
  const trimmed = text.trimEnd()
  return /[\r\n]/.test(text.slice(trimmed.length)) ? trimmed : text
})
const showUserBody = computed(() => !compactDocument.value || !!(userText.value.trim() || props.message.capability_references?.length))
/** Fold only recognized system footers; meaningful answer links and user messages remain visible. */
const projection = computed(() => props.message.role === 'assistant' ? projectReferences(props.message.content) : { text: props.message.content, sources: [] })
const sources = computed(() => [...new Map([...projection.value.sources, ...(props.message.web_sources ?? [])].map(item => [item.url, item])).values()])
const artifacts = computed(() => [...new Map((props.message.activities ?? []).flatMap(item => item.artifacts ?? []).map(item => [item.output_key || item.id, item])).values()])
const { timestamp, elapsed, refresh } = useMessageTiming(() => props.message)
</script>

<template>
	<div v-if="message.role === 'event'" class="conversation-event" :data-message-id="message.id">{{ message.content }}<el-button v-if="message.event_kind === 'discussion_end' && showContinue" text type="primary" title="继续最近的用户话题" :disabled="continueDisabled" @click="emit('continue')">继续讨论</el-button></div>
	<article v-else class="message" :class="[message.role, { 'is-selected': selected, 'is-selecting': selecting }]" :data-message-id="message.id" @mouseenter="refresh" @focusin="refresh">
        <el-checkbox v-if="selecting && (message.turn_user_id || message.role === 'user')" class="turn-checkbox" :model-value="selected" :disabled="actionDisabled" aria-label="选择整组消息" @change="emit('select', message)" />
		<div v-if="message.role === 'assistant'" class="label" data-reply-heading :title="[message.connection_name, message.model_name].filter(Boolean).join(' · ')">
			{{ message.assistant_name || assistantName }}
			<small v-if="message.discussion_id && message.model_name" :title="message.connection_name"> · {{ message.model_name }}</small><small v-if="message.event_kind === 'supplement'"> · 补充回复</small>
			<el-button v-if="message.reply_to_id" text size="small" @click="emit('locate', message.reply_to_id)">回复 {{ replyLabel || '前面的发言' }}</el-button>
		</div>

        <MessageTaskProcess v-if="message.role === 'assistant'" :message="message" :elapsed="elapsed" :action-disabled="actionDisabled" @retry="emit('retry', $event)" @open="emit('taskOpen', message.id)" @close="emit('taskClose', message.id)" />
		<ChatAttachmentStrip v-if="message.role === 'user'" class="message-attachment-strip" :class="{ 'without-body': !showUserBody }" :items="message.attachments ?? []" />
		<UserMessageBody v-if="message.role === 'user' && showUserBody" :text="userText" :capabilities="message.capability_references" />
		<MessageContent v-if="message.role === 'assistant'" class="content" :markdown="message.role === 'assistant'" :streaming="message.status === 'running'" :citations="message.citations" @citation="citationId = $event" :text="projection.text || (message.status === 'running' ? '正在等待模型响应…' : '暂无正文')" />
        <div v-if="message.role === 'user' && message.action_error" class="error" role="alert">{{ message.action_error }}</div>
        <MessageArtifacts v-if="message.role === 'assistant'" :items="artifacts" :generating="['pending', 'running'].includes(message.status)" />
        <div class="message-meta" :class="{ 'is-active': extractionOpen || referencesOpen }">
          <MessageExtractions v-if="message.role === 'assistant' && message.extraction_available" :message-id="message.id" @visible="extractionOpen = $event" />
          <MessageReferences v-if="message.role === 'assistant'" :sources="sources" :citations="message.citations ?? []" @visible="referencesOpen = $event" />
          <time v-if="timestamp" :datetime="message.sent_at || message.created_at">{{ timestamp }}</time>
          <MessageTokenUsage v-if="message.role === 'assistant' && !['pending', 'running'].includes(message.status)" :usage="message.token_usage" />
          <MessageModelInputs v-if="(!webClient || remoteDesktop) && message.role === 'assistant' && !['pending', 'running'].includes(message.status)"
            :message-id="message.id" :count="message.model_request_count" />
          <el-button v-if="message.role === 'user'" class="edit-message" text circle aria-label="编辑消息" title="编辑消息" :disabled="actionDisabled" @click="emit('edit', message)"><el-icon><EditPen /></el-icon></el-button>
          <el-button v-if="message.turn_user_id || message.role === 'user'" class="delete-message" text circle aria-label="删除消息组" title="选择该轮输入和全部回复" :disabled="actionDisabled" @click="emit('select', message)"><el-icon><Delete /></el-icon></el-button>
        </div>
        <SourcePreview :citation-id="citationId || undefined" :citation-kind="message.citations?.find(item => item.id === citationId)?.kind" @close="citationId = ''" />
	</article>
</template>

<style scoped lang="scss">
.conversation-event { text-align: center; color: var(--text-muted); font-size: 12px; padding: 8px 0; white-space: pre-wrap; }
.message {
  --message-line-height: var(--chat-body-leading, 1.85);
  --message-code-font: var(--chat-code-font, Consolas, 'Cascadia Code', monospace);
  position: relative;
  margin: 0 0 28px;
  min-width: 0;
  width: 100%;
  padding: 0;
  background: var(--surface);
  font-size: 14px;
  line-height: 1.85;
  &.user { width: fit-content; max-width: 85%; margin-left: auto; padding: 12px 18px; background: var(--user-bubble); border-radius: 18px; margin-bottom: 48px; }
  &.assistant { margin-right: auto; padding-bottom: 4px; }
  .label { font-size: 12px; font-weight: 600; margin-bottom: 6px; span { margin-left: 8px; font-weight: 400; color: var(--text-muted); } }
  .content, .user-message-body {
    font-family: var(--chat-body-font, inherit);
    font-size: var(--chat-body-size, 14px);
  }
  .content { white-space: pre-wrap; overflow-wrap: anywhere; line-height: var(--message-line-height); user-select: text; }
  .error { font-size: 13px; margin-top: 12px; }
  .message-meta { min-height: 26px; display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--graph-stroke); opacity: 0; transition: opacity .12s; .edit-message, .delete-message { opacity: 0; width: 24px; height: 24px; padding: 4px; margin: 0; } }
  &.user .message-meta { position: absolute; top: 100%; right: 4px; padding-top: 4px; white-space: nowrap; }
  &:hover .message-meta, &:focus-within .message-meta, .message-meta.is-active, &.is-selecting .message-meta { opacity: 1; .edit-message, .delete-message { opacity: 1; } }
  @media (hover: none) { .message-meta, .message-meta .edit-message, .message-meta .delete-message { opacity: 1; } }
  @media (max-width: 767px) {
    margin-bottom: 22px;
    &.user {
      display: flex; flex-direction: column; align-items: flex-end;
      max-width: 92%; padding: 9px 13px; margin-bottom: 38px;
      .message-attachment-strip { width: fit-content; max-width: 100%; padding-inline-end: 0; }
      .message-attachment-strip.without-body { margin-bottom: 0; padding-bottom: 4px; }
      .user-message-body { max-width: 100%; }
    }
    .message-meta, .message-meta .edit-message, .message-meta .delete-message { opacity: 1; }
  }
  &.is-selecting {
    box-sizing: border-box;
    width: 100%;
    max-width: 100%;
    min-height: 48px;
    margin-inline: 0;
    padding: 12px 14px 12px 48px;
    border: 1px solid transparent;
    border-radius: 14px;
    display: block;
    &.is-selected {
      background: var(--mobile-selection);
      border-color: var(--el-color-primary-light-5);
    }
    .turn-checkbox {
      position: absolute;
      inset: 2px auto auto 2px;
      width: 44px;
      height: 44px;
      margin: 0;
      justify-content: center;
    }
  }
}
</style>
