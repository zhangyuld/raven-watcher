<script setup lang="ts">
import { computed } from 'vue'
import type { DocumentGrid } from '@/types/documentPreview'

/** Current workbook page and selection retained by the sidebar. */
const props = defineProps<{ grid: DocumentGrid; sheet: number; offset: number }>()
/** Request a new page or sheet from the host. */
const emit = defineEmits<{ sheet: [index: number]; offset: [row: number] }>()
interface GridCell { column: number; text: string; rows: number; columns: number }
const visibleRows = computed(() => {
  const { grid, offset } = props
  const area = grid.rows.map(() => Array.from({ length: grid.columns }, (): true | GridCell | undefined => undefined))
  for (const [top, left, bottom, right] of grid.merges) {
    const start = Math.max(top - offset, 0)
    const end = Math.min(bottom - offset, area.length)
    const limit = Math.min(right, grid.columns)
    if (start >= end || left >= limit) continue
    for (let row = start; row < end; row++) {
      for (let column = left; column < limit; column++) area[row]![column] = true
    }
    area[start]![left] = { column: left, text: grid.rows[start]?.[left] ?? '', rows: end - start, columns: limit - left }
  }
  return area.map((row, index) => row.flatMap((cell, column) => cell === true ? [] :
    [cell ?? { column, text: grid.rows[index]?.[column] ?? '', rows: 1, columns: 1 }]))
})

/** Convert a zero-based column index to its worksheet header. */
function columnName(index: number): string {
  const prefix = index >= 26 ? String.fromCharCode(64 + Math.floor(index / 26)) : ''
  return prefix + String.fromCharCode(65 + index % 26)
}
</script>

<template>
  <div class="grid-preview">
    <nav class="sheets" aria-label="工作表">
      <button v-for="(name, index) in grid.sheets" :key="index" type="button" :aria-pressed="index === sheet" @click="emit('sheet', index)">{{ name }}</button>
    </nav>
    <p v-if="!grid.rows.length">当前工作表没有数据</p>
    <div v-else class="grid-scroll" tabindex="0" aria-label="工作表内容">
      <table>
        <thead><tr><th scope="col">行</th><th v-for="index in grid.columns" :key="index" scope="col">{{ columnName(index - 1) }}</th></tr></thead>
        <tbody>
          <tr v-for="(row, index) in visibleRows" :key="index">
            <th scope="row">{{ offset + index + 1 }}</th>
            <td v-for="cell in row" :key="cell.column" :rowspan="cell.rows" :colspan="cell.columns"
              :style="{ minWidth: `${Math.min(280, Math.max(56, grid.widths[cell.column] || 90))}px` }">{{ cell.text }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="grid.columns_truncated">预览前 {{ grid.columns }} 列。可下载查看其余列。</p>
    <div v-if="grid.row_count > grid.page_size" class="grid-pages">
      <el-button size="small" :disabled="offset <= 0" @click="emit('offset', Math.max(0, offset - grid.page_size))">上一页</el-button>
      <span>{{ offset + 1 }}–{{ Math.min(offset + grid.page_size, grid.row_count) }} / {{ grid.row_count }} 行</span>
      <el-button size="small" :disabled="offset + grid.page_size >= grid.row_count" @click="emit('offset', offset + grid.page_size)">下一页</el-button>
    </div>
  </div>
</template>

<style scoped lang="scss">
.grid-preview {
  .sheets, .grid-pages { display: flex; align-items: center; gap: 6px; overflow-x: auto; margin: 8px 0; }
  .sheets button {
    flex: none; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
    border: 1px solid var(--line); border-radius: 5px; padding: 5px 8px; color: var(--text-primary);
    background: var(--surface); cursor: pointer;
    &[aria-pressed='true'] { color: var(--el-color-primary); background: var(--surface-hover); }
  }
  .grid-scroll { overflow: auto; max-height: min(64dvh, 680px); }
  @media (max-width: 767px) {
    .grid-scroll { max-height: min(56dvh, 540px); }
  }
  table { border-collapse: separate; border-spacing: 0; font-size: 12px; }
  th, td { padding: 5px 7px; border-right: 1px solid var(--line); border-bottom: 1px solid var(--line); max-width: 280px; white-space: pre-wrap; }
  th { position: sticky; background: var(--surface-muted); font-weight: 500; min-width: 34px; }
  thead th { top: 0; z-index: 2; }
  tbody th { left: 0; z-index: 1; }
  thead th:first-child { left: 0; z-index: 3; }
}
</style>
