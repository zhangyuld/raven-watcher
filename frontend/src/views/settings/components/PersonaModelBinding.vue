<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RefreshLeft } from '@element-plus/icons-vue'
import type { ConnectionProfile, ModelGroup } from '@/types/settings'
import ModelSelect from '@/components/model/ModelSelect.vue'
import { listModels } from '@/api/settings'
/** A model override contains references only; credentials remain in the saved connection. */
const props = defineProps<{ connectionId: string; model: string; connections: ConnectionProfile[]; disabled?: boolean; label?: string }>()
/** Changing the provider clears the old provider's model selection. */
const emit = defineEmits<{ 'update:connectionId': [value: string]; 'update:model': [value: string] }>()
const groups = ref<ModelGroup[]>([])
const loading = ref(false)
const error = ref('')
let requestRevision = 0
const connectionsForChat = computed(() => props.connections.filter(item => !item.image_only))
const connection = computed(() => connectionsForChat.value.find(item => item.id === props.connectionId))
const explanation = '跟随模式使用当前对话的连接和模型；独立指定时复用所选连接的密钥。重置后需保存对应设置。'
/** Invalidate stale catalogs and errors, including switching away and back to the same connection. */
function clearCatalog(): void { requestRevision++; groups.value = []; error.value = ''; loading.value = false }
/** Fetch this saved connection's model catalog without exposing its key. */
async function fetchModels(): Promise<void> {
  if (!connection.value) return
  loading.value = true; error.value = ''
  const identity = props.connectionId
  const revision = ++requestRevision
  try { const result = await listModels({ connection: { ...connection.value } }); if (revision === requestRevision && identity === props.connectionId) groups.value = result }
  catch (reason) { if (revision === requestRevision && identity === props.connectionId) error.value = String(reason) }
  finally { if (revision === requestRevision) loading.value = false }
}
/** Start a fresh model choice when the selected connection changes. */
function changeConnection(value: string): void { clearCatalog(); emit('update:connectionId', value) }
/** The parent clears connection/model together through its existing provider-change handler. */
function reset(): void { changeConnection('') }
watch(() => props.connectionId, clearCatalog)
onBeforeUnmount(() => { requestRevision++ })
</script>
<template>
  <section class="panel model-binding">
    <div class="binding-row">
      <h3 :title="explanation">{{ label || '人格使用的模型' }}</h3>
      <el-select class="binding-connection" size="small" :model-value="connectionId" :empty-values="[null, undefined]" placeholder="跟随对话模型" :disabled="disabled" :aria-label="`${label || '人格模型'}连接`" @update:model-value="changeConnection"><el-option value="" label="跟随对话模型" /><el-option v-for="item in connectionsForChat" :key="item.id" :value="item.id" :label="item.name" /></el-select>
      <ModelSelect v-if="connectionId" class="binding-model" size="small" :model-value="model" :groups="groups" :disabled="disabled" :loading="loading" @update:model-value="emit('update:model', $event)" />
      <span v-else class="follow-state muted" :title="explanation">使用当前对话模型</span>
      <div class="binding-actions">
        <el-button size="small" :loading="loading" :disabled="disabled || !connection" @click="fetchModels">获取模型</el-button>
        <el-button class="binding-reset" size="small" text type="primary" :icon="RefreshLeft" :disabled="disabled || (!connectionId && !model)" title="恢复跟随对话模型（保存后生效）" @click="reset">重置</el-button>
      </div>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </section>
</template>
<style scoped lang="scss">
.model-binding {
  padding: 12px;
  margin-bottom: 16px;
  .binding-row { display: grid; grid-template-columns: max-content minmax(130px, .9fr) minmax(150px, 1.2fr) max-content max-content; align-items: center; gap: 8px; }
  .binding-actions { display: contents; }
  h3 { margin: 0; font-size: 13px; white-space: nowrap; cursor: help; }
  .el-select { width: 100%; min-width: 0; }
  .el-button { margin-left: 0; }
  .follow-state { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .error { margin: 8px 0 0; font-size: 12px; overflow-wrap: anywhere; }
}
@media (max-width: 767px) {
  .model-binding {
    .binding-row { grid-template-columns: minmax(0, 1fr); gap: 10px; }
    h3, .follow-state { white-space: normal; overflow-wrap: anywhere; }
    .binding-connection, .binding-model { width: 100%; min-width: 0; }
    .binding-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
  }
}
</style>
