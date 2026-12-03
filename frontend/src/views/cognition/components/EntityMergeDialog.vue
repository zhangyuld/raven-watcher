<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import EntitySelect from './EntitySelect.vue'
import { listEntities, previewEntityMerge, type EntityMergePreview } from '@/api/cognition'
import type { GraphEntity } from '@/types/cognition'
import { entityLabel, ownerLabel } from '@/hooks/cognition/entityLabels'
import { useSettingsStore } from '@/stores/settings'
/** The selected source remains immutable until the parent acknowledges merging. */
const props = defineProps<{ source: GraphEntity; additional?: GraphEntity[]; busy: boolean; error: string }>()
/** The workspace owns persistence and closes only after a successful merge. */
const emit = defineEmits<{ close: []; merge: [target: string, alignScope: boolean] }>()
const settings = useSettingsStore()
const alignScope = ref(false)
/** Dialog-local loading, errors and target selection never enter workspace list state. */
const loading = ref(false)
const error = ref('')
const targets = ref<GraphEntity[]>([])
const target = ref('')
let generation = 0
let previewGeneration = 0
const preview = ref<EntityMergePreview | null>(null)
const previewError = ref('')
/** Reject out-of-order previews when the selected destination changes. */
async function loadPreview(id: string): Promise<void> {
  const current = ++previewGeneration
  preview.value = null
  previewError.value = ''
  alignScope.value = false
  if (!id) return
  try {
    const result = await previewEntityMerge({ sourceId: props.source.id, targetId: id, sourceIds: props.additional?.map(item => item.id) })
    if (current === previewGeneration) preview.value = result
  } catch (failure) {
    if (current === previewGeneration) previewError.value = String(failure)
  }
}
/** Refresh unfiltered confirmed targets and discard stale responses after close. */
async function load(): Promise<void> {
  const current = ++generation
  loading.value = true; error.value = ''
  try {
    const result = await listEntities({ status: 'confirmed', exclude_id: props.source.id })
    if (current === generation) targets.value = result.items.filter(item => item.id !== props.source.id && !props.additional?.some(source => source.id === item.id))
  } catch (failure) { if (current === generation) error.value = String(failure) }
  finally { if (current === generation) loading.value = false }
}
watch(() => props.source.id, () => { target.value = ''; targets.value = []; void load() }, { immediate: true })
watch(target, id => { void loadPreview(id) }, { flush: 'sync' })
onBeforeUnmount(() => { generation++; previewGeneration++ })
</script>
<template>
  <el-dialog model-value title="合并实体" width="min(620px, 92vw)" append-to-body :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy" @close="emit('close')">
    <div v-loading="loading" class="merge-content" element-loading-text="正在读取可合并实体…">
      <div class="merge-source"><span class="muted">待合并实体</span><h3>{{ entityLabel(source, settings.settings?.personas) }}</h3><p class="muted">{{ source.aliases.join('、') || '暂无别名' }}</p></div>
      <ul v-if="additional?.length"><li v-for="item in additional" :key="item.id">{{ entityLabel(item, settings.settings?.personas) }}</li></ul>
      <div class="merge-direction">↓ 合并到</div>
      <el-form label-position="top"><el-form-item label="保留的目标实体"><EntitySelect v-model="target" :initial-options="targets" :exclude-id="source.id" :exclude-ids="additional?.map(item => item.id)" :disabled="loading || busy || !!error" label="保留的目标实体" /></el-form-item></el-form>
      <p v-if="!loading && !error && !targets.length" class="muted">暂无其他已确认实体，可先添加或确认目标实体。</p>
      <p v-if="error || props.error" role="alert" class="error">{{ error || props.error }}</p><el-button v-if="error" text type="primary" @click="load">重新读取</el-button>
      <p v-if="previewError" role="alert" class="error">{{ previewError }}</p>
      <p v-else-if="target && !preview" class="muted">正在核对合并影响…</p>
      <div v-if="preview" class="merge-notice">
        <p v-if="preview.target_owners === null">请先补齐目标实体归属。</p>
        <p v-else>目标检索归属为「{{ ownerLabel(preview.target_owners, settings.settings?.personas) }}」。</p>
        <ul><li v-for="item in preview.sources" :key="item.id">{{ entityLabel({ name: item.name, entity_type: item.type, scope_owners: item.owners }, settings.settings?.personas) }}</li></ul>
        <p v-if="preview.sources.some(item => item.type !== preview?.target_type)">部分实体类型不同，合并后保留目标类型「{{ preview.target_type }}」。</p>
        <template v-if="preview.scope_mismatch && preview.target_owners !== null">
          <el-checkbox v-model="alignScope" :disabled="busy">将归属不同的源实体统一为目标归属</el-checkbox>
          <p v-if="preview.target_owners?.length === 0">目标为通用，合入的来源证据可能被所有人格检索。</p>
        </template>
        <p>涉及 {{ preview.relations }} 条关系，移除 {{ preview.self_loops }} 条自身关系，合并 {{ preview.duplicates }} 条完全重复关系。其余关系保留审核状态。</p>
      </div>
      <div class="merge-notice">保留目标实体，迁移别名和来源证据。请确认两者代表同一对象。</div>
    </div>
    <template #footer><el-button :disabled="busy" @click="emit('close')">取消</el-button><el-button type="primary" :loading="busy" :disabled="loading || !!error || !preview || preview.target_owners === null || (preview.scope_mismatch && !alignScope)" @click="emit('merge', target, alignScope)">确认合并</el-button></template>
  </el-dialog>
</template>
<style scoped lang="scss">
.merge-content { min-height: 280px; .merge-source { border: 1px solid var(--line); border-radius: 10px; padding: 16px; background: var(--surface-muted); h3 { margin: 10px 0; } p { margin-bottom: 0; } } .merge-direction { padding: 14px 0; text-align: center; color: var(--el-color-primary); } .merge-notice { padding: 12px; border-radius: 8px; background: var(--el-color-primary-light-9); font-size: 12px; line-height: 1.7; } }
</style>
