<script setup lang="ts">
import { computed, ref } from 'vue'
import { openSource } from '@/api/desktop/shell'
import MarkdownContent from '@/views/chat/components/MarkdownContent.vue'
import type { KnowledgeCitation } from '@/types/knowledge'
import type { MessageCapability } from '@/types/chat'
import ToolWrenchIcon from '@/components/icons/ToolWrenchIcon.vue'
import SkillBookIcon from '@/components/icons/SkillBookIcon.vue'
/** Select assistant Markdown preview or preserve user text and explicitly clicked source links. */
const props = withDefaults(defineProps<{ text: string; markdown?: boolean; streaming?: boolean; citations?: KnowledgeCitation[]; capabilities?: MessageCapability[] }>(), { markdown: false, streaming: false })
/** Propagate validated citation actions to the message-owned preview. */
const emit = defineEmits<{ citation: [id: string] }>()
/** A safe display segment with an optional validated external URL. */
interface TextSegment {
	text: string
	url?: string
	capability?: MessageCapability
}
const error = ref('')
/** Preserve explicitly typed links within a plain-text fragment. */
function splitText(text: string): TextSegment[] {
	const parts: TextSegment[] = []
	const pattern = /https?:\/\/[^\s<>"'\u3000-\u303f\uff00-\uffef]+/g
	let cursor = 0
	for (const match of text.matchAll(pattern)) {
		const index = match.index ?? 0
		parts.push({ text: text.slice(cursor, index) })
		const url = match[0].replace(/[).,;\]]+$/, '')
		try {
			const parsed = new URL(url)
			parts.push({ text: url, url: !parsed.username && !parsed.password && url.length <= 4000 ? url : undefined })
		} catch {
			parts.push({ text: url })
		}
		cursor = index + url.length
	}
	parts.push({ text: text.slice(cursor) })
	return parts
}
const segments = computed<TextSegment[]>(() => {
	const end = props.text.length
	const capabilities = (props.capabilities ?? []).map(item => ({ item, position: Math.min(item.position ?? end, end) }))
		.sort((left, right) => left.position - right.position)
	const parts: TextSegment[] = []
	let cursor = 0
	for (const { item, position } of capabilities) {
		parts.push(...splitText(props.text.slice(cursor, position)), { text: item.name || item.id, capability: item })
		cursor = position
	}
	return parts.concat(splitText(props.text.slice(cursor)))
})
/** Open only a user-clicked validated source through the fixed desktop bridge. */
async function open(url: string): Promise<void> {
	error.value = ''
	try {
		await openSource(url)
	} catch {
		error.value = '来源链接未能打开，可复制地址到浏览器。'
	}
}
</script>
<template>
	<MarkdownContent v-if="markdown" :text="text" :streaming="streaming" :citations="citations" @citation="emit('citation', $event)" />
	<div v-else>
		<template v-for="(part, index) in segments" :key="index">
			<span v-if="part.capability" class="capability-label">
				<component :is="part.capability.kind === 'skill' ? SkillBookIcon : ToolWrenchIcon" />
				<span>{{ part.capability.kind === 'skill' ? '技能' : '工具' }} · </span>{{ part.text }}
			</span>
			<a v-else-if="part.url" :href="part.url" rel="noopener noreferrer" @click.prevent="open(part.url)">{{ part.text }}</a>
			<template v-else>{{ part.text }}</template>
		</template>
		<p v-if="error" class="error">{{ error }}</p>
	</div>
</template>
<style scoped lang="scss">
.capability-label {
	display: inline-block;
	max-inline-size: 100%;
	margin-inline: 3px;
	padding-inline: 6px;
	border: 1px solid var(--el-color-primary-light-5);
	border-radius: 6px;
	background: var(--el-color-primary-light-9);
	font-size: 0.86em;
	line-height: 1.55;
	white-space: normal;
	overflow-wrap: anywhere;
	span { color: var(--text-muted); }
	svg { width: 1em; height: 1em; margin-inline-end: 3px; vertical-align: -0.12em; }
}
a {
	color: var(--el-color-primary);
	text-decoration: underline;
}
</style>
