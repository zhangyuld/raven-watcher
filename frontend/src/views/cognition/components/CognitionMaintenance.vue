<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getMaintenance, restoreCognition, runMaintenance, saveMaintenance } from '@/api/cognition'
import type { MaintenanceOverview } from '@/types/cognition'
/** Maintenance is local and reversible; speculative semantic merges remain suggestions. */
defineProps<{ mode: 'memory' | 'graph' }>()
/** Refresh facts after maintenance or archive restoration. */
const emit = defineEmits<{ changed: [] }>()
const data = ref<MaintenanceOverview | null>(null)
const busy = ref(false)
const error = ref('')
/** Read persisted settings and recent maintenance outcomes. */
async function load(): Promise<void> { try { data.value = await getMaintenance() } catch (failure) { error.value = String(failure) } }
/** Keep all maintenance failures local and retain the latest visible result. */
async function perform(action: () => Promise<unknown>): Promise<void> { if (busy.value) return; busy.value = true; error.value = ''; try { await action(); await load(); emit('changed') } catch (failure) { error.value = String(failure) } finally { busy.value = false } }
onMounted(load)
</script>
<template>
  <details open class="cognition-maintenance"><summary>评分、定期维护与归档恢复</summary><p class="muted">评分来自本地证据规则，不代表事实真伪保证。维护不调用模型：规范化压缩、合并确定性重复项、归档过期或长期低分内容；相似但不确定的内容仅给出建议。人工维护、重要标记和恢复的记录受保护。</p>
    <template v-if="data"><div class="maintenance-actions"><el-switch v-model="data.settings.enabled" active-text="应用运行时定期维护" :disabled="busy" /><el-input-number v-model="data.settings.interval_hours" :min="1" :max="168" :disabled="busy" aria-label="维护间隔小时" /><span>小时</span><el-button :disabled="busy" @click="perform(() => saveMaintenance(data!.settings))">保存周期</el-button><el-button type="primary" :loading="busy" @click="perform(runMaintenance)">立即维护</el-button><el-button :disabled="busy" @click="load">刷新维护记录</el-button></div>
      <div v-for="entry in data.history.slice(0,3)" :key="entry.created_at" class="maintenance-result"><p>{{ new Date(entry.created_at).toLocaleString() }} · 压缩{{ entry.compressed }} · 合并{{ entry.merged }} · 归档{{ entry.archived }} · 模型调用{{ entry.model_calls }}</p><details v-if="entry.suggestions.length" open><summary>相似内容建议（请核验后在列表维护）</summary><p v-for="(item,index) in entry.suggestions.filter(item => mode === 'memory' ? item.kind === 'memory' : item.kind !== 'memory')" :key="index">{{ item.label }}</p></details></div>
      <p v-if="!data.archives.length" class="muted">暂无可恢复归档。</p><div v-for="item in data.archives.filter(item => mode === 'memory' ? item.kind === 'memory' : item.kind !== 'memory')" :key="item.id" class="archive-row"><span>{{ item.label }} · {{ item.reason }}</span><el-button size="small" :disabled="busy" @click="perform(() => restoreCognition(item.id))">恢复并保护</el-button></div>
    </template><p v-if="error" class="error" role="alert">{{ error }}</p>
  </details>
</template>
<style scoped lang="scss">
.cognition-maintenance { margin: 16px 0; padding: 12px; border: 1px solid var(--line); border-radius: 8px; summary { cursor: pointer; } .maintenance-actions, .archive-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; } .archive-row { justify-content: space-between; padding: 6px 0; overflow-wrap: anywhere; span { flex: 1; min-width: 0; } } .maintenance-result { font-size: 12px; } }
</style>
