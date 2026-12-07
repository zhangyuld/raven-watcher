<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { Plus } from '@element-plus/icons-vue'
import ChatAttachmentStrip from './ChatAttachmentStrip.vue'
import CapabilityPicker from './CapabilityPicker.vue'
import InlineCapabilityInput from './InlineCapabilityInput.vue'
import { useCapabilityMentions } from '@/hooks/chat/useCapabilityMentions'
import { messageCapabilities, rebaseCapabilityPositions } from '../utils/capabilityPositions'
import type { CapabilityReference, ChatAttachment, MessageCapability } from '@/types/chat'
/** The workspace keeps the draft on failure and enables keyboard submission in desktop clients. */
const props = defineProps<{ text: string; busy: boolean; error: string; attachments?: ChatAttachment[]; capabilities: MessageCapability[]; choices: CapabilityReference[]; keyboardSubmit: boolean }>()
/** Saving is explicit; cancelling an edit does not resume an already stopped request. */
const emit = defineEmits<{ change: [text: string, capabilities: MessageCapability[]]; save: []; cancel: [] }>()
const draft = ref<{ text: string; references: CapabilityReference[] }>({
  text: props.text,
  references: props.capabilities.map(item => ({ ...item, description: '' })),
})
const input = ref<InstanceType<typeof InlineCapabilityInput>>()
const picker = ref<InstanceType<typeof CapabilityPicker>>()
const browsing = ref(false)
let browsePosition = 0
/** Commit text and token positions together for resubmission. */
function updateDraft(text: string, references: CapabilityReference[]): void {
  draft.value = { text, references }
  emit('change', text, messageCapabilities(references))
}
const text = computed({
  get: () => draft.value.text,
  set: value => updateDraft(value, rebaseCapabilityPositions(draft.value.text, value, draft.value.references)),
})
const references = computed({ get: () => draft.value.references, set: items => updateDraft(draft.value.text, items) })
const canSubmit = computed(() => !props.busy && Boolean(text.value.trim() || props.attachments?.length))
const { mention, inspect, select, add, remove } = useCapabilityMentions(text, () => input.value, references)
/** Browse options at the last position in the edit box. */
function togglePicker(): void {
  browsePosition = input.value?.selectionStart() ?? text.value.length
  mention.open = false
  browsing.value = !browsing.value
}
/** Reopen the dollar menu only when the caret is in a dollar query. */
function inspectInput(): void {
  browsing.value = false
  inspect()
}
/** Resolve a dollar query or toggle a browsed reference at the original caret. */
function choose(item: CapabilityReference): void {
  if (!browsing.value) { void select(item); return }
  if (references.value.some(ref => ref.kind === item.kind && ref.id === item.id)) remove(item)
  else add({ ...item, position: browsePosition })
}
/** Close options without stealing focus from the rest of the edit dialog. */
async function closePicker(restoreFocus = false): Promise<void> {
  const position = browsing.value ? browsePosition : input.value?.selectionStart()
  browsing.value = false
  mention.open = false
  if (restoreFocus) {
    await nextTick()
    input.value?.focus()
    if (position != null) input.value?.setSelectionRange(position)
  }
}
/** Use the same submission rules for the button and the shortcut. */
function submit(): void {
  if (canSubmit.value) emit('save')
}
/** Keep candidate navigation and plain Enter available in the editor. */
function handleKey(event: KeyboardEvent): void {
  if (event.isComposing) return
  if ((mention.open || browsing.value) && picker.value?.handleKey(event)) {
    event.preventDefault()
    return
  }
  if (props.keyboardSubmit && event.key === 'Enter' && event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey) {
    event.preventDefault()
    if (!event.repeat) submit()
  }
}
</script>
<template>
  <div class="message-editor">
    <p class="muted">重新发送将替换此轮回复及其后续对话，清理相关引用、提醒和失去依据的记忆／图谱记录。有独立来源的事实保留。</p>
    <ChatAttachmentStrip :items="attachments ?? []" />
    <div class="edit-input" data-capability-editor>
      <CapabilityPicker v-if="(browsing || mention.open) && !busy" ref="picker" :candidates="choices" :selected="references"
        :query="browsing ? '' : mention.query" @select="choose" @close="closePicker" />
      <InlineCapabilityInput ref="input" :text="text" :references="references" :min-rows="6" :max-rows="12" :disabled="busy"
        label="编辑消息内容" @change="updateDraft" @inspect="inspectInput" @key="handleKey" />
      <el-button v-if="choices.length" text circle :icon="Plus" :disabled="busy" aria-label="在光标处添加工具或技能" @click="togglePicker" />
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="editor-actions"><el-button :disabled="busy" @click="emit('cancel')">取消</el-button><el-button type="primary" :loading="busy" :disabled="!canSubmit" :aria-keyshortcuts="keyboardSubmit ? 'Control+Enter' : undefined" @click="submit">重新发送</el-button></div>
  </div>
</template>
<style scoped lang="scss">
.message-editor {
  .edit-input { position: relative; }
  .editor-actions { display: flex; justify-content: flex-end; gap: 12px; margin-top: 18px; }
}
</style>
