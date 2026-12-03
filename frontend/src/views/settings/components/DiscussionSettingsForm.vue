<script setup lang="ts">
import type { ConnectionProfile, DiscussionSettings } from '@/types/settings'
import PersonaModelBinding from './PersonaModelBinding.vue'
/** Discussion policy is independent from persona appearance and stored credentials. */
const props = defineProps<{ modelValue: DiscussionSettings; connections: ConnectionProfile[]; disabled?: boolean }>()
/** Publish a plain policy snapshot to the general-settings draft. */
const emit = defineEmits<{ 'update:modelValue': [value: DiscussionSettings] }>()
/** Update only the edited discussion preference. */
function update(value: Partial<DiscussionSettings>): void { emit('update:modelValue', { ...props.modelValue, ...value }) }
</script>
<template>
  <section class="general-section discussion-settings">
    <div class="discussion-heading"><h3 title="最多3个人格参与；新请求先回应，随后按语境和轮次收束。">多人讨论</h3><label>每轮最多发言次数 <el-input-number size="small" :model-value="modelValue.max_turns" :min="1" :max="30" :disabled="disabled" @update:model-value="update({ max_turns: $event ?? 8 })" /></label></div>
    <PersonaModelBinding :connection-id="modelValue.connection_id" :model="modelValue.model" :connections="connections" :disabled="disabled" label="讨论调度模型" @update:connection-id="update({ connection_id: $event, model: '' })" @update:model="update({ model: $event })" />
  </section>
</template>
<style scoped lang="scss">
.discussion-settings { .discussion-heading { display: flex; align-items: center; justify-content: flex-start; flex-wrap: wrap; gap: 16px; margin-bottom: 12px; h3 { margin: 0; cursor: help; } label { display: flex; align-items: center; gap: 8px; font-size: 13px; } .el-input-number { width: 110px; } } .model-binding { margin-bottom: 0; } }
</style>
