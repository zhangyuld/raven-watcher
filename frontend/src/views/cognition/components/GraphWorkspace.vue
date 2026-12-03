<script setup lang="ts">
import CognitionWorkspace from './CognitionWorkspace.vue'
/** Relay draft protection to the settings host. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
</script>
<template><CognitionWorkspace mode="graph" @dirty="emit('dirty', $event)" @busy="emit('busy', $event)" /></template>
