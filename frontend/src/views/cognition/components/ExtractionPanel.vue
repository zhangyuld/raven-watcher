<script setup lang="ts">
import type { ExtractionSource } from '@/types/cognition'
/** Source selection and durable extraction progress; jobs continue after navigation. */
defineProps<{ mode: 'memory' | 'graph'; autoSave: boolean; sources: ExtractionSource[]; sourceKey: string; busy: boolean }>()
/** Explicit actions only; choosing a source does not start model work. */
const emit = defineEmits<{ 'update:sourceKey': [value: string]; extract: []; sources: [] }>()
</script>
<template>
  <section class="extract-panel">
    <h3>从来源提取内容</h3><p class="muted">使用对话模型，仅发送选中的来源前 12000 字。{{ autoSave ? '通过校验的内容自动入库；' : '结果进入候选区待人工审核；' }}不会扫描历史对话，也不会从助手回复提取事实。</p>
    <div class="source-picker"><el-select :model-value="sourceKey" filterable @visible-change="$event && emit('sources')" placeholder="选择用户消息、资料片段或已确认记忆" :disabled="busy" @update:model-value="emit('update:sourceKey', $event)"><el-option v-for="source in sources.filter(item => mode === 'graph' || item.kind !== 'memory')" :key="`${source.kind}:${source.id}`" :value="`${source.kind}:${source.id}`" :label="`${source.kind} · ${source.title} · ${source.preview}`" /></el-select><el-button type="primary" :disabled="busy || !sourceKey" @click="emit('extract')">提取内容</el-button></div>
  </section>
</template>
<style scoped lang="scss">
.extract-panel { margin: 24px 0; padding: 18px; border: 1px solid var(--line); border-radius: 8px; h3 { margin-top: 0; } .source-picker { display: flex; gap: 12px; .el-select { flex: 1; min-width: 0; } } details { margin-top: 16px; summary { cursor: pointer; } .job { padding: 12px 0; border-bottom: 1px solid var(--line); span { margin-right: 12px; font-size: 12px; } } } }
</style>
