<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import type { MemoryRestorePreview } from '@/types/memory'
/** Validated archive preview; the parent owns requests, failures and closing. */
const props = defineProps<{ preview: MemoryRestorePreview | null; busy: boolean; error: string }>()
/** Confirm an explicit owner mapping or dismiss without changing canonical memory. */
const emit = defineEmits<{ close: []; restore: [value: { preview_id: string; mapping: Record<string, string>; create_personas: boolean }] }>()
const mapping = reactive<Record<string, string>>({})
const createMissing = ref(false)
watch(() => props.preview, value => {
  Object.keys(mapping).forEach(key => delete mapping[key])
  value?.owners.forEach(owner => { mapping[owner.id] = owner.id })
  createMissing.value = false
})
/** Send ordinary serializable data, never the reactive mapping proxy. */
function restore(): void { if (props.preview) emit('restore', { preview_id: props.preview.preview_id, mapping: { ...mapping }, create_personas: createMissing.value }) }
</script>
<template>
  <el-dialog :model-value="!!preview" title="恢复记忆预览" width="min(700px, 92vw)" :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy" append-to-body @close="emit('close')">
    <template v-if="preview">
      <p>共 {{ preview.total }} 条；新增 {{ preview.counts.new }}，可更新 {{ preview.counts.updated }}，冲突 {{ preview.counts.conflicts }}，跳过 {{ preview.counts.skipped }}，含删除标记 {{ preview.counts.deleted }}。</p>
      <p class="muted">统计按原归属预览，重新映射后重新合并。相同或较旧版本、同版本冲突及本地删除标记保留本地数据。执行前自动备份；恢复原文无需 Embedding。</p>
      <el-form label-position="top" :disabled="busy">
        <el-form-item v-for="owner in preview.owners" :key="owner.id" :label="`${owner.name} · ${owner.count} 条 → 归属`">
          <el-select v-model="mapping[owner.id]" filterable>
            <el-option label="用户通用记忆" value="" />
            <el-option v-for="person in preview.personas" :key="person.id" :value="person.id" :label="person.name" />
            <el-option v-if="owner.id && !preview.personas.some(p => p.id === owner.id)" :value="owner.id" :label="`${owner.name}（缺失，需创建）`" />
          </el-select>
        </el-form-item>
        <el-checkbox v-model="createMissing">创建缺失人格（仅恢复名称，模型与人格提示词需自行配置）</el-checkbox>
      </el-form>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
    </template>
    <template #footer><el-button :disabled="busy" @click="emit('close')">取消</el-button><el-button type="primary" :loading="busy" @click="restore">备份并恢复</el-button></template>
  </el-dialog>
</template>
