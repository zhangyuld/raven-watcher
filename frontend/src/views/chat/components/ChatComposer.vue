<script setup lang="ts">
import { computed, nextTick, ref, watch, type VNode } from 'vue'
import { Plus, Top } from '@element-plus/icons-vue'
import type { CapabilityReference } from '@/types/chat'
import CapabilityPicker from '@/views/chat/components/CapabilityPicker.vue'
import { useCapabilityMentions } from '@/hooks/chat/useCapabilityMentions'
import { rebaseCapabilityPositions } from '../utils/capabilityPositions'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { useComposerFocus } from '@/hooks/chat/useComposerFocus'
import { useChatDraftsStore } from '@/stores/chatDrafts'
import { useChatAttachmentsStore } from '@/stores/chatAttachments'
import ChatAttachmentStrip from './ChatAttachmentStrip.vue'
import InlineCapabilityInput from './InlineCapabilityInput.vue'
import { isInlineCapability } from '../utils/inlineEditorDom'
/** Conversation identity, composer availability and enabled capability candidates. */
const props = defineProps<{ conversationId: string; busy: boolean; submitting?: boolean; discussion?: boolean; canStop: boolean; disabled: boolean; candidates: CapabilityReference[] }>()
/** Turn submission and stop request; drafts remain owned by the conversation-scoped store. */
const emit = defineEmits<{ send: [text: string, references: CapabilityReference[]]; stop: []; requestCapabilities: [] }>()
/** Workspace control above the input and conversation controls beside submit. */
defineSlots<{ workspace?(): VNode[]; model(): VNode[] }>()
const drafts = useChatDraftsStore()
const attachments = useChatAttachmentsStore()
const attachmentCards = computed(() => attachments.cards(props.conversationId))
const fileInput = ref<HTMLInputElement>()
const attachmentBlocked = computed(() => attachments.blocked(props.conversationId))
watch(() => drafts.get(props.conversationId).attachment_ids, identities => { for (const identity of identities) void attachments.restore(identity) }, { immediate: true })
const draft = computed({
	get: () => drafts.get(props.conversationId).text,
	set: text => {
		const previous = drafts.get(props.conversationId)
		drafts.update(props.conversationId, { text, references: rebaseCapabilityPositions(previous.text, text, previous.references) })
	},
})
const references = computed({ get: () => drafts.get(props.conversationId).references, set: references => drafts.update(props.conversationId, { text: drafts.get(props.conversationId).text, references }) })
const input = ref<InstanceType<typeof InlineCapabilityInput>>()
let browsePosition = 0
const mobile = useMobileLayout()
const hideSubmittedDraft = computed(() => mobile.value && !!props.submitting)
useComposerFocus({ conversationId: () => props.conversationId, busy: () => props.busy, disabled: () => props.disabled, input: () => input.value?.element() })
const picker = ref<InstanceType<typeof CapabilityPicker>>()
const capabilitiesOpen = ref(false)
const { selected, mention, inspect, select, add, remove } = useCapabilityMentions(draft, () => input.value, references)
watch(() => capabilitiesOpen.value || mention.open, open => { if (open) emit('requestCapabilities') })
const otherReferences = computed(() => selected.value.filter(item => !isInlineCapability(item)))
watch(() => props.conversationId, () => { mention.open = false; capabilitiesOpen.value = false })
/** Open the multi-selector without consuming a literal dollar range. */
function openCapabilities(): void {
	browsePosition = input.value?.selectionStart() ?? draft.value.length
	mention.open = false
	capabilitiesOpen.value = !capabilitiesOpen.value
}
/** Save one coherent snapshot when contenteditable changes text and token offsets together. */
function changeDraft(text: string, nextReferences: CapabilityReference[]): void {
	drafts.update(props.conversationId, { text, references: nextReferences })
}
/** Inspect dollar text without leaving the plus browse mode open. */
function inspectInput(): void {
	capabilitiesOpen.value = false
	inspect()
}
/** Close the shared candidate list and optionally restore typing focus. */
async function closePicker(restoreFocus = false): Promise<void> {
	const position = capabilitiesOpen.value ? browsePosition : input.value?.selectionStart()
	capabilitiesOpen.value = false
	mention.open = false
	if (restoreFocus) {
		await nextTick()
		input.value?.focus()
		if (position != null) input.value?.setSelectionRange(position)
	}
}
/** Browse toggles multiple references; dollar selection consumes its explicit query. */
function chooseCapability(reference: CapabilityReference): void {
	if (!capabilitiesOpen.value) {
		void select(reference)
		return
	}
	if (selected.value.some((item) => item.kind === reference.kind && item.id === reference.id)) remove(reference)
	else add(isInlineCapability(reference) ? { ...reference, position: browsePosition } : reference)
}
watch(
	() => props.disabled,
	(unavailable) => {
		if (unavailable) {
			capabilitiesOpen.value = false
			mention.open = false
		}
	}
)
/** Submit a non-empty draft without erasing it before task acceptance. */
function submit(): void {
	if (!props.disabled && !props.submitting && !attachmentBlocked.value && (draft.value.trim() || attachmentCards.value.length)) {
		void closePicker()
		if (mobile.value) input.value?.element()?.blur()
		emit('send', draft.value, [...selected.value])
	}
}
/** Add explicitly selected files without replacing the current text. */
function chooseFiles(): void { void closePicker(); fileInput.value?.click() }
/** Clear the native input so the same file can be selected again after removal. */
function filesChanged(event: Event): void {
  const target = event.target as HTMLInputElement
  attachments.add(props.conversationId, Array.from(target.files ?? []))
  target.value = ''
  input.value?.focus()
}
/** Consume file clipboard entries while preserving ordinary text paste semantics. */
function paste(event: ClipboardEvent): void {
  if (props.disabled) return
  const files = Array.from(event.clipboardData?.files ?? [])
  if (files.length) {
    event.preventDefault()
    attachments.add(props.conversationId, files)
  } else if (!event.clipboardData?.getData('text/plain') && !event.clipboardData?.getData('text/html')) {
    void attachments.pasteNative(props.conversationId)
  }
}
/** Reserve plain Enter for candidate selection and Ctrl/Command+Enter for sending. */
function handleKey(event: KeyboardEvent): void {
	if (event.isComposing) return
	if (mention.open && picker.value?.handleKey(event)) {
		event.preventDefault()
		return
	}
	if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
		event.preventDefault()
		submit()
	}
}
</script>

<template>
	<div class="composer-layout">
		<div v-if="$slots.workspace" class="composer-workspace"><slot name="workspace" /></div>
		<div class="composer" data-capability-editor>
			<Transition name="mobile-picker" :css="mobile">
				<CapabilityPicker v-if="(capabilitiesOpen || mention.open) && !disabled" ref="picker" :candidates="candidates" :selected="selected" :query="capabilitiesOpen ? '' : mention.query" :allow-files="capabilitiesOpen" @files="chooseFiles" @select="chooseCapability" @close="closePicker" />
			</Transition>
			<input ref="fileInput" class="file-input" type="file" multiple accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.docx,.ppt,.pptx,.xlsx,.xls,.csv,.tsv,.md,.markdown,.txt" aria-label="选择聊天附件" @change="filesChanged" />
			<ChatAttachmentStrip v-if="!hideSubmittedDraft" :items="attachmentCards" removable :disabled="disabled" @remove="attachments.remove(conversationId, $event)" @retry="attachments.retry(conversationId, $event)" />
			<p v-if="!hideSubmittedDraft && attachments.state.errors[conversationId]" class="attachment-notice error" role="alert">{{ attachments.state.errors[conversationId] }}</p>
			<p v-if="!hideSubmittedDraft && attachments.state.clipboard[conversationId]" class="attachment-notice muted">正在粘贴文件…</p>
			<div v-if="!hideSubmittedDraft && otherReferences.length" class="references">
				<el-tag v-for="item in otherReferences" :key="`${item.kind}:${item.id}`" type="primary" :closable="!busy" @close="remove(item)">{{ item.kind === 'knowledge' ? '知识库' : '记忆与图谱' }} · {{ item.name }}</el-tag>
			</div>
			<InlineCapabilityInput ref="input" :text="hideSubmittedDraft ? '' : draft" :references="hideSubmittedDraft ? [] : selected" :min-rows="mobile ? 1 : 2" :max-rows="mobile ? 6 : 10"
				label="输入消息" placeholder="输入消息或粘贴文件…" :disabled="disabled || hideSubmittedDraft" parent-focus-ring
				@change="changeDraft" @paste="paste" @inspect="inspectInput" @key="handleKey" />
			<div class="footer">
				<el-button class="capability-trigger" text circle :disabled="disabled || hideSubmittedDraft" aria-label="选择工具、技能、知识库、记忆与图谱" title="添加文件或选择工具、技能、知识库、记忆与图谱" @click="openCapabilities">
					<el-icon><Plus /></el-icon>
				</el-button>
				<div class="right-controls">
					<div class="model-controls" @pointerdown="closePicker()"><slot name="model" /></div>
					<el-button v-if="busy && !mobile" :aria-label="discussion ? '停止讨论' : '停止任务'" :disabled="!canStop" @click="emit('stop')">{{ discussion ? '停止讨论' : '停止任务' }}</el-button>
					<el-button v-if="mobile && busy && canStop" class="send-button" type="primary" circle aria-label="停止任务" @click="emit('stop')"><span aria-hidden="true">■</span></el-button>
					<el-button v-else class="send-button" type="primary" circle :icon="Top" :aria-label="submitting ? '正在发送' : '发送消息'" :title="busy ? '打断并发送新消息' : '发送消息'" :loading="submitting" :disabled="disabled || submitting || attachmentBlocked || (!draft.trim() && !attachmentCards.length)" @click="submit" />
				</div>
			</div>
		</div>
	</div>
</template>

<style scoped lang="scss">
.composer-layout {
	flex-shrink: 0;
	width: min(850px, calc(100% - 60px));
	margin: 0 auto 24px;

	.composer-workspace {
		display: flex;
		align-items: center;
		min-width: 0;
		margin-inline: 12px;
		padding: 4px 8px;
		background: var(--surface-muted);
		border-radius: 12px 12px 0 0;
	}
}
.composer {
	.file-input { display: none; }
	.attachment-notice { margin: 4px 0; font-size: 12px; }
	position: relative;
	padding: 10px 12px;
	background: var(--surface);
	border: 1px solid var(--line);
	border-radius: 16px;
	box-shadow: 0 3px 14px rgb(0 0 0 / 5%);
	transition: border-color 160ms ease, box-shadow 160ms ease;
	&:focus-within {
		border-color: var(--el-color-primary-light-5);
		box-shadow: 0 4px 18px rgb(0 0 0 / 8%);
	}
	.references {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		margin-bottom: 8px;
	}
	.footer {
		display: flex;
		align-items: center;
		justify-content: space-between;
		flex-wrap: nowrap;
		gap: 8px;
		padding-top: 6px;
		.right-controls {
			display: flex;
			align-items: center;
			justify-content: flex-end;
			gap: 6px;
			min-width: 0;
			max-width: calc(100% - 40px);
		}
		.model-controls {
			display: flex;
			align-items: center;
			gap: 8px;
			min-width: 0;
		}
		.el-button {
			flex-shrink: 0;
			margin: 0;
		}
	}
	:deep(.el-textarea__inner) {
		box-shadow: none;
		padding: 4px;
		background: transparent;
	}
}
</style>
