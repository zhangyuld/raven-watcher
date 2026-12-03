<script setup lang="ts">
import { ref, watch } from 'vue'
import type { CognitionPageChange } from '@/types/cognition'
/** One list's server-confirmed position, independent from all other pages and the canvas. */
const props = defineProps<{ page: number; pageSize: number; total: number; disabled: boolean; label: string; jump?: boolean }>()
/** The workspace loads the requested page before updating the controlled pagination state. */
const emit = defineEmits<{ change: [value: CognitionPageChange] }>()
const requestedSize = ref(props.pageSize)
watch(() => props.pageSize, value => { requestedSize.value = value })
/** Reset to the first page after changing its size. */
function changeSize(pageSize: number): void { requestedSize.value = pageSize; emit('change', { page: 1, pageSize }) }
/** Ignore updates caused by publishing the server-confirmed controlled page. */
function changePage(page: number): void { if (page !== props.page || requestedSize.value !== props.pageSize) emit('change', { page, pageSize: requestedSize.value }) }
</script>
<template>
  <el-pagination class="cognition-pagination" :aria-label="label" :current-page="page" :page-size="pageSize" :total="total" :page-sizes="[20, 50, 100, 200]" :disabled="disabled" :layout="jump === false ? 'total, sizes, prev, pager, next' : 'total, sizes, prev, pager, next, jumper'" @update:current-page="changePage" @update:page-size="changeSize" />
</template>
<style scoped lang="scss">
.cognition-pagination { display: flex; flex-wrap: wrap; gap: 8px; padding: 16px 0 8px; }
</style>
