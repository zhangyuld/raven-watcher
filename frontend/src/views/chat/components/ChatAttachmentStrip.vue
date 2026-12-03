<script setup lang="ts">
import ChatAttachmentCard from './ChatAttachmentCard.vue'
import type { AttachmentCard } from '@/types/chat'
/** A single non-wrapping row that never overlaps the text input below it. */
defineProps<{ items: AttachmentCard[]; removable?: boolean; disabled?: boolean }>()
/** Preserve draft ownership in the composer/store. */
defineEmits<{ remove: [id: string]; retry: [id: string] }>()
</script>
<template>
  <div v-if="items.length" class="attachment-strip" aria-label="消息附件"><ChatAttachmentCard v-for="item in items" :key="item.id" :item="item" :removable="removable" :disabled="disabled" @remove="$emit('remove', $event)" @retry="$emit('retry', $event)" /></div>
</template>
<style scoped lang="scss">
.attachment-strip { display: flex; flex-wrap: nowrap; gap: 8px; width: 100%; min-width: 0; overflow-x: auto; overflow-y: hidden; padding: 4px 2px 8px; box-sizing: border-box; margin-bottom: 4px; }
</style>
