<script setup lang="ts">
import type { EvidenceSource, CognitionChange } from '@/types/cognition'
import EvidenceDetails from './EvidenceDetails.vue'
import ChangeHistory from './ChangeHistory.vue'
/** Row actions reveal evidence and history without expanding the surrounding record. */
defineProps<{ sources: EvidenceSource[]; history?: CognitionChange[]; disabled: boolean }>()
</script>
<template>
  <el-popover trigger="click" placement="bottom-end" :width="400" :disabled="disabled || !sources.length" popper-class="fact-provenance-popover">
    <template #reference><el-button class="source-trigger" text size="small" :disabled="disabled || !sources.length">来源证据</el-button></template>
    <div class="provenance-content"><EvidenceDetails :sources="sources" expanded /></div>
  </el-popover>
  <el-popover trigger="click" placement="bottom-end" :width="400" :disabled="disabled || !history?.length" popper-class="fact-provenance-popover">
    <template #reference><el-button class="history-trigger" text size="small" :disabled="disabled || !history?.length">变更记录</el-button></template>
    <div class="provenance-content"><ChangeHistory :history="history" expanded /></div>
  </el-popover>
</template>
<style scoped lang="scss">
.source-trigger, .history-trigger {
  flex: none;
  margin: 0;
  padding-inline: 4px;
  width: calc(4em + 8px);
  justify-content: center;
}
.provenance-content { max-height: 360px; overflow-y: auto; overflow-wrap: anywhere; :deep(.evidence), :deep(.change-history) { margin: 0; } }
</style>
