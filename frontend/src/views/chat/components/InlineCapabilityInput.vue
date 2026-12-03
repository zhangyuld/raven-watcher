<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { InputInstance } from 'element-plus'
import type { CapabilityReference } from '@/types/chat'
import ToolWrenchIcon from '@/components/icons/ToolWrenchIcon.vue'
import SkillBookIcon from '@/components/icons/SkillBookIcon.vue'
import { inlineCapabilityKey, isInlineCapability, readInlineEditor } from '../utils/inlineEditorDom'

/** Plain text and selection metadata remain owned by the caller. */
const props = defineProps<{ text: string; references: CapabilityReference[]; disabled: boolean; minRows: number; maxRows: number; label: string; placeholder?: string; parentFocusRing?: boolean }>()
/** Emit one atomic change for text and reference positions. */
const emit = defineEmits<{ change: [text: string, references: CapabilityReference[]]; inspect: []; key: [event: KeyboardEvent]; paste: [event: ClipboardEvent] }>()
const native = ref<InputInstance>()
const editor = ref<HTMLElement>()
const icons = ref<HTMLElement>()
const inline = computed(() => props.references.filter(isInlineCapability))
const composing = ref(false)
let previousCaret = 0

/** Find the underlying editor for focus management. */
function element(): HTMLElement | undefined { return editor.value ?? native.value?.textarea }

/** Read the selection inside this editor only. */
function activeRange(): Range | undefined {
  const selection = window.getSelection()
  if (!editor.value || !selection?.rangeCount) return
  const range = selection.getRangeAt(0)
  if (editor.value.contains(range.commonAncestorContainer)) return range
}

/** Remember the plain-text cursor when a capability picker takes focus. */
function selectionStart(): number {
  const textarea = native.value?.textarea
  if (textarea) return previousCaret = textarea.selectionStart
  const range = activeRange()
  if (range && editor.value) {
    const before = range.cloneRange()
    before.selectNodeContents(editor.value)
    before.setEnd(range.startContainer, range.startOffset)
    return previousCaret = readInlineEditor(before.cloneContents(), props.references).text.length
  }
  return Math.min(previousCaret, props.text.length)
}

/** Focus either input surface without shifting the chat viewport. */
function focus(): void { element()?.focus({ preventScroll: true }) }

/** Restore a cursor after an inserted token at the same text offset. */
function setSelectionRange(position: number): void {
  previousCaret = position
  if (native.value?.textarea) { native.value.textarea.setSelectionRange(position, position); return }
  const root = editor.value
  if (!root) return
  let remaining = position
  const caret = document.createRange()
  caret.selectNodeContents(root)
  caret.collapse(false)
  for (const node of root.childNodes) {
    if (node.nodeType !== Node.TEXT_NODE) continue
    const length = node.textContent?.length ?? 0
    if (remaining < length) { caret.setStart(node, remaining); caret.collapse(true); break }
    remaining -= length
  }
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(caret)
}

/** Patch token markup only for external changes, keeping native input and IME intact. */
function render(): void {
  const root = editor.value
  if (!root || composing.value) return
  const current = readInlineEditor(root, props.references)
  if (current.text === props.text && root.querySelectorAll('[data-capability]').length === inline.value.length
    && inline.value.every(item => current.references.some(ref => inlineCapabilityKey(ref) === inlineCapabilityKey(item) && ref.position === (item.position ?? props.text.length)))) return
  const focused = document.activeElement === root
  const cursor = focused ? selectionStart() : previousCaret
  const tokens = inline.value.map(item => ({ item, position: Math.min(item.position ?? props.text.length, props.text.length) })).sort((a, b) => a.position - b.position)
  const fragment = document.createDocumentFragment()
  let start = 0
  for (const { item, position } of tokens) {
    fragment.append(props.text.slice(start, position))
    const chip = document.createElement('span')
    chip.className = 'inline-capability'
    chip.contentEditable = 'false'
    chip.dataset.capability = inlineCapabilityKey(item)
    chip.title = item.kind === 'skill' ? '技能' : '工具'
    const icon = icons.value?.querySelector(`[data-kind="${item.kind}"]`)
    if (icon) chip.append(icon.cloneNode(true))
    chip.append(item.name || item.id)
    fragment.append(chip)
    start = position
  }
  fragment.append(props.text.slice(start))
  root.replaceChildren(fragment)
  if (focused) setSelectionRange(Math.min(cursor, props.text.length))
}
watch(() => [editor.value, props.text, props.references], render, { flush: 'post' })

/** Publish changes from native editing, including deleting an entire token. */
async function read(): Promise<void> {
  if (!editor.value || composing.value) return
  const caret = selectionStart()
  const next = readInlineEditor(editor.value, props.references)
  const restoreNative = !next.references.some(isInlineCapability)
  emit('change', next.text, next.references)
  if (restoreNative) { await nextTick(); focus(); setSelectionRange(caret) }
  emit('inspect')
}

/** Insert literal clipboard text or a newline without creating rich markup. */
function insertText(text: string): void {
  const range = activeRange()
  if (!range) return
  // Use the browser's editing transaction for correct line-break caret and undo behavior.
  if (document.execCommand('insertText', false, text)) { void read(); return }
  range.deleteContents()
  const node = document.createTextNode(text)
  range.insertNode(node)
  range.setStart(node, node.length)
  range.collapse(true)
  window.getSelection()?.removeAllRanges()
  window.getSelection()?.addRange(range)
  void read()
}

/** Handle line breaks and remove an adjacent noneditable token as one unit. */
function beforeInput(event: InputEvent): void {
  if (composing.value || event.isComposing) return
  if (event.inputType === 'insertParagraph' || event.inputType === 'insertLineBreak') {
    event.preventDefault()
    insertText('\n')
    return
  }
  const backward = event.inputType === 'deleteContentBackward'
  if (!backward && event.inputType !== 'deleteContentForward') return
  const root = editor.value
  const range = activeRange()
  if (!root || !range?.collapsed) return
  const node = range.startContainer
  const offset = range.startOffset
  let adjacent = node === root ? root.childNodes[backward ? offset - 1 : offset] : undefined
  if (node.nodeType === Node.TEXT_NODE && offset === (backward ? 0 : node.textContent?.length)) adjacent = backward ? node.previousSibling ?? undefined : node.nextSibling ?? undefined
  while (adjacent?.nodeType === Node.TEXT_NODE && !adjacent.textContent) adjacent = (backward ? adjacent.previousSibling : adjacent.nextSibling) ?? undefined
  if (adjacent instanceof HTMLElement && adjacent.dataset.capability) {
    event.preventDefault()
    adjacent.remove()
    void read()
  }
}

/** Allow the composer to claim file clipboard data before handling text. */
function paste(event: ClipboardEvent): void {
  emit('paste', event)
  if (!editor.value || event.defaultPrevented) return
  event.preventDefault()
  const text = event.clipboardData?.getData('text/plain')
  if (text) insertText(text.replace(/\r\n?/g, '\n'))
}

/** Forward textarea input without changing its native selection behavior. */
function changeNative(text: string): void {
  emit('change', text, props.references)
  emit('inspect')
}

defineExpose({ element, focus, selectionStart, setSelectionRange })
</script>

<template>
  <div v-if="inline.length" ref="editor" class="inline-editor" role="textbox" aria-multiline="true" :aria-label="label"
    :aria-disabled="disabled" :contenteditable="!disabled" :class="{ 'has-parent-focus-ring': parentFocusRing }"
    :style="{ '--min-rows': minRows, '--max-rows': maxRows }"
    @keydown="emit('key', $event)" @click="emit('inspect')" @input="read" @beforeinput="beforeInput" @paste="paste"
    @compositionstart="composing = true" @compositionend="composing = false; read()" @dragover.prevent @drop.prevent />
  <el-input v-else ref="native" class="inline-editor-fallback" :model-value="text" type="textarea" :rows="minRows" :autosize="{ minRows, maxRows }" resize="none"
    maxlength="100000" :disabled="disabled" :aria-label="label" :placeholder="placeholder" @input="changeNative" @click="emit('inspect')"
    @keydown="emit('key', $event)" @paste="paste" />
  <span v-if="inline.length" ref="icons" hidden>
    <ToolWrenchIcon data-kind="tool" />
    <SkillBookIcon data-kind="skill" />
  </span>
</template>

<style scoped lang="scss">
.inline-editor {
  --row-height: 1.55em;
  min-block-size: calc(var(--min-rows) * var(--row-height) + 8px);
  max-block-size: calc(var(--max-rows) * var(--row-height) + 8px);
  overflow: auto;
  padding: 4px;
  outline: none;
  font-family: var(--chat-body-font, inherit);
  font-size: var(--chat-body-size, 14px);
  line-height: var(--row-height);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  &:focus-visible:not(.has-parent-focus-ring) { outline: 1px solid var(--el-color-primary-light-5); border-radius: 5px; }
  :deep(.inline-capability) {
    display: inline-block;
    max-inline-size: 100%;
    margin-inline: 2px;
    color: var(--el-color-primary);
    font-weight: 600;
    white-space: normal;
    vertical-align: baseline;
    svg { width: 1em; height: 1em; margin-inline-end: 3px; vertical-align: -0.12em; }
  }
}
@media (min-width: 768px) {
  .inline-editor-fallback :deep(.el-textarea__inner) {
    font-family: var(--chat-body-font, inherit);
    font-size: var(--chat-body-size, 14px);
    line-height: 1.55;
  }
}
</style>
