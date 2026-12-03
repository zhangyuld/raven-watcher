<script setup lang="ts">
import { ownerLabel } from '@/hooks/cognition/entityLabels'
import { useSettingsStore } from '@/stores/settings'
import type { CognitionChange } from '@/types/cognition'
/** Actual writes and original source kind; snapshots remain plain text. */
defineProps<{ history?: CognitionChange[]; expanded?: boolean; sticky?: boolean }>()
const labels: Record<string, string> = { added: '自动新增', updated: '自动更新', manual: '人工维护', pin: '标记重要', unpin: '取消重要', retain: '设为长久保留', release_retention: '取消长久保留', source_removed: '来源已删除（原文已清理）' }
const settings = useSettingsStore()
const fields: Record<string, string> = { pinned: '重要标记', retained: '长久保留', category: '分类', key: '记忆键', content: '内容', expires_at: '有效期', name: '名称', entity_type: '类型', scope_owners: '归属', aliases: '别名', subject_id: '起点', object_id: '终点', predicate: '关系', note: '说明', valid_from: '开始时间', valid_until: '结束时间' }
const sources: Record<string, string> = { message: '用户消息', document: '知识文档', memory: '长期记忆', manual: '人工' }
/** Show changed fields using readable labels without exposing raw storage objects. */
function changes(item: CognitionChange): { field: string; before: string; after: string }[] {
  return Object.entries(item.after_value).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(item.before_value[key])).map(([key, value]) => ({ field: fields[key] || key, before: display(item.before_value[key], key), after: display(value, key) }))
}
/** Preserve plain text, including empty values and array aliases. */
function display(value: unknown, field: string): string {
  if (field === 'scope_owners') return ownerLabel(Array.isArray(value) ? value : null, settings.settings?.personas)
  return typeof value === 'boolean' ? value ? '开启' : '关闭' : Array.isArray(value) ? value.join('、') || '无' : value === undefined || value === '' ? '无' : String(value) }
/** Render stored timestamps in the user's local timezone. */
function time(value: string): string { return new Date(value).toLocaleString('zh-CN', { hour12: false }) }
</script>
<template>
  <details v-if="history?.length" class="change-history" :class="{ 'sticky-heading': sticky }" :open="expanded"><summary>变更记录</summary><section v-for="item in history" :key="item.id"><p>{{ labels[item.action] || item.action }} · {{ sources[item.source_kind] || item.source_kind }} · {{ time(item.created_at) }}</p><div v-for="change in changes(item)" :key="change.field"><strong>{{ change.field }}</strong><p v-if="Object.keys(item.before_value).length" class="muted">原值：{{ change.before }}</p><p>现值：{{ change.after }}</p></div><p v-if="!changes(item).length" class="muted">确认状态或来源已更新，内容未变更。</p></section></details>
</template>
<style scoped lang="scss">
.change-history { margin: 12px 0; font-size: 12px; summary { cursor: pointer; color: var(--el-color-primary); } section { border-bottom: 1px solid var(--line); } p { white-space: pre-wrap; overflow-wrap: anywhere; } }
.sticky-heading > summary { position: sticky; top: 0; z-index: 2; padding: 8px 0; background: var(--surface); }
</style>
