<script setup lang="ts">
/** Read-only retention status belongs beside a fact's name, separately from action buttons. */
defineProps<{ retained?: boolean; retainedByRelation?: boolean }>()
</script>
<template>
  <el-tag v-if="retained" size="small" type="success">长久保留</el-tag>
  <el-tag v-if="retainedByRelation" size="small" type="info" title="为使长久保留的关系保持完整，此实体作为关系端点一并保留；取消对应关系的长久保留后，仍按其他有效来源决定是否保留。">由长久关系保护</el-tag>
</template>
