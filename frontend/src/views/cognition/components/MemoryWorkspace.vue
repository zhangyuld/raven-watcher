<script setup lang="ts">
import CognitionWorkspace from './CognitionWorkspace.vue'
/** Relay draft protection to the settings host. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
</script>
<template><CognitionWorkspace mode="memory" @dirty="emit('dirty', $event)" @busy="emit('busy', $event)" /></template>
