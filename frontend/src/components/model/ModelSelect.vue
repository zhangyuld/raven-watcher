<script setup lang="ts">
import { computed } from 'vue'
import type { ModelGroup } from '@/types/settings'
/** Grouped remote catalog with a manual fallback for compatible gateways. */
const props = defineProps<{ modelValue: string; groups: ModelGroup[]; disabled?: boolean; loading?: boolean; teleported?: boolean }>()
/** Publish the selected or manually entered model ID. */
defineEmits<{ 'update:modelValue': [value: string] }>()
const missingCurrent = computed(() => props.modelValue && !props.groups.some((group) => group.models.some((model) => model.id === props.modelValue)))
</script>

<template>
	<el-select :model-value="modelValue" filterable allow-create default-first-option :teleported="teleported ?? true" :disabled="disabled" :loading="loading" placeholder="选择或输入模型 ID" aria-label="模型选择" @update:model-value="$emit('update:modelValue', $event)">
		<el-option v-if="missingCurrent" :label="modelValue" :value="modelValue" />
		<el-option-group v-for="group in groups" :key="group.label" :label="group.label"><el-option v-for="model in group.models" :key="model.id" :label="model.id" :value="model.id" /></el-option-group>
	</el-select>
</template>
