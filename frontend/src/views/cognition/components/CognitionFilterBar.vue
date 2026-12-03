<script setup lang="ts">
import type { CognitionFilters, FactStatus } from '@/types/cognition'
/** Available persona labels for the ownership filter. */
interface GraphOwnerOption { id: string; name: string }
/** A workspace-owned filter value; drawing only supports keyword filtering. */
defineProps<{ value: CognitionFilters; graphOnly?: boolean; owners?: GraphOwnerOption[]; disabled: boolean }>()
/** Publish typed filter changes without mutating parent props. */
const emit = defineEmits<{ change: [value: CognitionFilters]; search: []; 'dropdown-change': [] }>()
const labels: Record<FactStatus, string> = { pending: '候选待确认', confirmed: '已确认', rejected: '已拒绝', superseded: '已替换', expired: '已过期' }
</script>
<template>
  <div class="filters">
    <el-select v-if="!graphOnly && owners" :model-value="value.owner_scope ?? ''" :empty-values="[null, undefined]" aria-label="归属" :disabled="disabled" @update:model-value="emit('change', { ...value, owner_scope: $event }); emit('dropdown-change')">
      <el-option value="" label="全部" />
      <el-option value="shared" label="通用" />
      <el-option value="unassigned" label="未设置归属" />
      <el-option v-for="owner in owners" :key="owner.id" :value="'persona:' + owner.id" :label="owner.name" />
    </el-select>
    <el-input :model-value="value.query" placeholder="按关键词、名称、别名搜索" clearable :disabled="disabled" @update:model-value="emit('change', { ...value, query: $event })" @keyup.enter="emit('search')" @clear="emit('search')" />
    <el-select v-if="!graphOnly" :model-value="value.statuses" multiple collapse-tags collapse-tags-tooltip clearable aria-label="筛选状态" placeholder="全部状态" :disabled="disabled" @update:model-value="emit('change', { ...value, statuses: $event }); emit('dropdown-change')">
      <el-option v-for="(label, key) in labels" :key="key" :value="key" :label="label" />
    </el-select>
    <el-button :disabled="disabled" @click="emit('search')">查询</el-button>
  </div>
</template>
<style scoped lang="scss">
.filters { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 12px; .el-input { flex: 1; min-width: 150px; } .el-select { width: 140px; } }
</style>
