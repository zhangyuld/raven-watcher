<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { getEntity, listEntities } from '@/api/cognition'
import type { GraphEntity } from '@/types/cognition'
import { useSettingsStore } from '@/stores/settings'
import { entityLabel } from '@/hooks/cognition/entityLabels'
/** Independent endpoint search; initial values are only a cache, never the complete option set. */
const props = withDefaults(defineProps<{ modelValue: string; initialOptions?: GraphEntity[]; allowPending?: boolean; excludeId?: string; excludeIds?: string[]; disabled?: boolean; label: string }>(), { initialOptions: () => [], allowPending: false, excludeId: '', excludeIds: () => [], disabled: false })
/** Publish only a chosen identity; the owning editor retains its draft and validates on save. */
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const settings = useSettingsStore()
/** Local picker pagination and request state. */
interface PickerState { query: string; items: GraphEntity[]; total: number; page: number; loading: boolean; error: string }
const state = reactive<PickerState>({ query: '', items: [], total: 0, page: 1, loading: false, error: '' })
const selected = ref<GraphEntity | null>(null)
let generation = 0, selectionGeneration = 0, timer: ReturnType<typeof setTimeout> | undefined
const options = computed(() => [...new Map([...(selected.value ? [selected.value] : []), ...state.items].filter(item => item.id !== props.excludeId && !props.excludeIds.includes(item.id)).map(item => [item.id, item])).values()])
/** Page through every eligible entity, independently from the workspace's entity list. */
async function load(page = 1): Promise<void> {
  const ticket = ++generation
  state.loading = true; state.error = ''
  try {
    const result = await listEntities({ query: state.query, status: props.allowPending ? '' : 'confirmed', eligible: true, exclude_id: props.excludeId, page, page_size: 50 })
    if (ticket === generation) { state.items = result.items; state.total = result.total; state.page = result.page }
  } catch (error) { if (ticket === generation) state.error = String(error) }
  finally { if (ticket === generation) state.loading = false }
}
/** Coalesce typing while discarding earlier search results immediately. */
function search(query: string): void { state.query = query; generation++; clearTimeout(timer); timer = setTimeout(() => { void load() }, 200) }
/** Keep saved endpoint labels visible even when they are outside the current result page. */
async function resolveSelected(id: string): Promise<void> {
  const ticket = ++selectionGeneration
  selected.value = null
  if (!id) return
  const cached = [...props.initialOptions, ...state.items].find(item => item.id === id)
  if (cached) { selected.value = cached; return }
  try { const entity = await getEntity({ id }); if (ticket === selectionGeneration) selected.value = entity }
  catch (error) { if (ticket === selectionGeneration) state.error = String(error) }
}
/** Retain a selected label before the parent applies its next controlled value. */
function choose(id: string): void { selected.value = options.value.find(item => item.id === id) ?? null; emit('update:modelValue', id) }
watch(() => props.modelValue, id => { void resolveSelected(id) }, { immediate: true })
watch(() => props.initialOptions, value => { if (!state.query && state.page === 1 && !state.items.length) state.items = value.filter(item => item.id !== props.excludeId) }, { immediate: true })
onBeforeUnmount(() => { generation++; selectionGeneration++; clearTimeout(timer) })
</script>
<template>
  <div class="entity-select">
    <el-select :model-value="modelValue" filterable remote :remote-method="search" :loading="state.loading" :disabled="disabled" :aria-label="label" placeholder="搜索并选择实体" style="width: 100%" @update:model-value="choose" @visible-change="$event && load()">
      <el-option v-for="item in options" :key="item.id" :value="item.id" :label="entityLabel(item, settings.settings?.personas)" />
      <template #footer><div class="entity-options-page"><span>共 {{ state.total }} 个 · 第 {{ state.page }} 页</span><el-button size="small" :disabled="state.loading || state.page <= 1" @click.stop="load(state.page - 1)">上一页</el-button><el-button size="small" :disabled="state.loading || state.page * 50 >= state.total" @click.stop="load(state.page + 1)">下一页</el-button></div></template>
    </el-select>
    <p v-if="state.error" class="error" role="alert">{{ state.error }} <el-button text type="primary" @click="load(state.page)">重新读取</el-button></p>
  </div>
</template>
<style scoped lang="scss">
.entity-select { width: 100%; min-width: 0; .error { margin: 6px 0; font-size: 12px; } }
.entity-options-page { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 12px; span { margin-right: auto; } .el-button { margin: 0; } }
</style>
