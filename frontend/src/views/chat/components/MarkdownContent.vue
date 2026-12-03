<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { copyText, openSource } from '@/api/desktop/shell'
import { useMarkdown } from '@/hooks/chat/useMarkdown'
import { sourceUrl } from '@/views/chat/utils/markdown'
import 'highlight.js/styles/github.css'
import type { KnowledgeCitation } from '@/types/knowledge'
/** Assistant-only preview; source can end in an unfinished streamed Markdown token. */
const props = defineProps<{ text: string; streaming: boolean; citations?: KnowledgeCitation[] }>()
/** Only observed citation IDs can request an in-app source preview. */
const emit = defineEmits<{ citation: [id: string] }>()
const rendered = useMarkdown(
	() => props.text,
	() => props.streaming,
	() => props.citations ?? []
)
const error = ref('')
const timers = new Set<ReturnType<typeof setTimeout>>()
/** Handle only renderer-owned copy actions and validated source links. */
async function interact(event: MouseEvent): Promise<void> {
	const target = event.target
	if (!(target instanceof Element)) return
	const citation = target.closest<HTMLButtonElement>('button[data-citation-id]')
	if (citation) {
		event.preventDefault()
		const id = citation.dataset.citationId
		if (id && props.citations?.some((item) => item.id === id)) emit('citation', id)
		return
	}
	const button = target.closest<HTMLButtonElement>('button[data-code-index]')
	if (button) {
		event.preventDefault()
		const index = Number(button.dataset.codeIndex)
		if (!Number.isInteger(index) || index < 0 || index >= rendered.value.codeBlocks.length) return
		try {
			error.value = ''
			await copyText(rendered.value.codeBlocks[index]!)
			button.textContent = '已复制'
			const timer = setTimeout(() => {
				button.textContent = '复制代码'
				timers.delete(timer)
			}, 1600)
			timers.add(timer)
		} catch {
			error.value = '复制失败，请重试或手动选择代码。'
		}
		return
	}
	const link = target.closest<HTMLAnchorElement>('a[href]')
	if (!link) return
	event.preventDefault()
	const url = sourceUrl(link.getAttribute('href') || '')
	if (!url) return
	try {
		error.value = ''
		await openSource(url)
	} catch {
		error.value = '来源链接未能打开，可复制地址到浏览器。'
	}
}
onBeforeUnmount(() => {
	for (const timer of timers) clearTimeout(timer)
})
</script>

<template>
	<div class="markdown-content">
		<div class="rendered-markdown" @click="interact" @auxclick.prevent v-html="rendered.html" />
		<p v-if="error" class="error" role="status">{{ error }}</p>
	</div>
</template>

<style scoped lang="scss">
.markdown-content {
	min-width: 0;
	white-space: normal;
	.rendered-markdown {
		white-space: normal;
		line-height: var(--message-line-height, 1.85);
		overflow-wrap: anywhere;
		:deep(> :first-child) {
			margin-top: 0;
		}
		:deep(> :last-child) {
			margin-bottom: 0;
		}
		:deep(p),
		:deep(ul),
		:deep(ol),
		:deep(blockquote),
		:deep(pre),
		:deep(.markdown-code),
		:deep(.markdown-table) {
			margin: 0 0 14px;
		}
		:deep(h1),
		:deep(h2),
		:deep(h3),
		:deep(h4),
		:deep(h5),
		:deep(h6) {
			margin: 22px 0 12px;
			line-height: 1.5;
			font-weight: 600;
		}
		:deep(h1) {
			font-size: 24px;
		}
		:deep(h2) {
			font-size: 21px;
		}
		:deep(h3) {
			font-size: 18px;
		}
		:deep(h4),
		:deep(h5),
		:deep(h6) {
			font-size: 15px;
		}
		:deep(ul),
		:deep(ol) {
			padding-left: 26px;
		}
		:deep(li) {
			margin: 4px 0;
		}
		:deep(li > p) {
			margin: 0;
		}
		:deep(li > ul),
		:deep(li > ol) {
			margin: 4px 0;
		}
		:deep(blockquote) {
			padding: 6px 16px;
			border-left: 3px solid var(--line);
			color: var(--text-muted);
		}
		:deep(blockquote > :last-child) {
			margin-bottom: 0;
		}
		:deep(hr) {
			border: 0;
			border-top: 1px solid var(--line);
			margin: 20px 0;
		}
		:deep(a) {
			color: var(--el-color-primary);
			text-decoration: underline;
		}
		:deep(.knowledge-citation) {
			color: var(--el-color-primary);
			font-size: inherit;
			background: transparent;
			border: 0;
			padding: 0 3px;
			cursor: pointer;
		}
		:deep(code) {
			font-family: var(--message-code-font, Consolas, 'Cascadia Code', monospace);
			font-size: 0.92em;
		}
		:deep(:not(pre) > code) {
			background: var(--surface-muted);
			padding: 2px 5px;
			border-radius: 4px;
			white-space: break-spaces;
		}
		:deep(.markdown-code) {
			border: 1px solid var(--line);
			border-radius: 8px;
			overflow: hidden;
		}
		:deep(.code-toolbar) {
			display: flex;
			align-items: center;
			justify-content: space-between;
			gap: 12px;
			padding: 6px 12px;
			background: var(--surface-muted);
			font-size: 12px;
			color: var(--text-muted);
			user-select: none;
		}
		:deep(.code-toolbar button) {
			border: 0;
			background: transparent;
			color: var(--el-color-primary);
			font-size: 12px;
			padding: 3px 4px;
			cursor: pointer;
		}
		:deep(pre) {
			white-space: pre;
			overflow-x: auto;
			max-width: 100%;
			tab-size: 2;
		}
		:deep(.markdown-code pre) {
			margin: 0;
			padding: 14px 16px;
			background: var(--surface-muted);
		}
		:deep(pre code.hljs) {
			display: block;
			padding: 0;
			overflow: visible;
			background: transparent;
			line-height: 1.65;
		}
		:deep(.markdown-table) {
			overflow-x: auto;
		}
		:deep(table) {
			border-collapse: collapse;
			font-size: 13px;
			min-width: 50%;
		}
		:deep(th),
		:deep(td) {
			border: 1px solid var(--line);
			padding: 8px 12px;
			min-width: 72px;
		}
		:deep(th) {
			background: var(--surface-muted);
			font-weight: 600;
		}
	}
}
</style>
