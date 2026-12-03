<script setup lang="ts">
import type { VNode } from 'vue'
/** Session, loading or pre-submission feedback belongs to the message area. */
defineProps<{ text: string; error?: boolean }>()
/** Optional recovery action rendered within the same bubble. */
defineSlots<{ default?(): VNode[] }>()
</script>
<template>
	<article class="message-notice" :class="{ error }" :role="error ? 'alert' : 'status'">
		<strong>系统提示</strong>
		<p>{{ text }}</p>
		<slot />
	</article>
</template>
<style scoped lang="scss">
.message-notice {
	margin-bottom: 24px;
	padding: 18px 24px;
	border: 1px solid var(--line);
	border-radius: 8px;
	background: var(--surface);
	font-size: 13px;
	strong {
		color: var(--text-muted);
		font-size: 12px;
	}
	p {
		margin: 10px 0;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
}
</style>
