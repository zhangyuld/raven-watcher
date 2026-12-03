<script setup lang="ts">
/** Explicit retention flags from a server-confirmed entity or relationship. */
defineProps<{ retained?: boolean; disabled: boolean; eligible: boolean; bordered?: boolean }>()
/** The workspace confirms and serializes all writes. */
defineEmits<{ change: [] }>()
</script>
<template>
  <el-button v-if="eligible || retained" :text="!bordered" :plain="bordered" :class="{ 'retention-button': bordered }" size="small" :disabled="disabled" @click="$emit('change')">{{ retained ? '取消长久保留' : '设为长久保留' }}</el-button>
</template>
<style scoped lang="scss">
.retention-button {
  border: 1px solid var(--el-button-border-color, var(--el-border-color));
}
</style>
