<script setup lang="ts">
import type { PersonaProfile } from '@/types/settings'
/** Draft collection and selected editor identity. */
defineProps<{ profiles: PersonaProfile[]; selectedId: string; defaultId: string; disabled: boolean; saving: boolean; result: string }>()
/** Draft operations are owned by the workspace. */
const emit = defineEmits<{ select: [id: string]; add: []; copy: []; save: [] }>()
</script>

<template>
  <div class="persona-list">
    <div class="actions"><el-button type="primary" :disabled="disabled || profiles.length >= 50" @click="emit('add')">新增人格</el-button><el-button :disabled="disabled || profiles.length >= 50" @click="emit('copy')">复制</el-button></div>
    <button v-for="profile in profiles" :key="profile.id" class="profile" :class="{ selected: selectedId === profile.id }" :disabled="disabled" :title="profile.name" @click="emit('select', profile.id)"><span class="profile-name">{{ profile.name }}</span><span v-if="profile.id === defaultId" class="default-label">默认</span></button>
    <div class="actions save-actions"><el-button type="primary" :disabled="disabled" :loading="saving" @click="emit('save')">保存全部人格</el-button></div>
    <p v-if="result" class="muted" role="status">{{ result }}</p>
  </div>
</template>

<style scoped lang="scss">
.persona-list { display: flex; flex-direction: column; gap: 6px; min-width: 0; min-height: 0; max-height: 100%; overflow-y: auto; overscroll-behavior: contain; padding: 0 6px 28px 0;
  > * { flex-shrink: 0; }
  .actions { display: flex; flex-wrap: nowrap; gap: 8px; margin-bottom: 8px; :deep(.el-button) { flex: 1; min-width: 0; margin: 0; padding-left: 4px; padding-right: 4px; } }
  .profile { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 10px; height: 36px; min-height: 36px; border: 1px solid var(--line); background: transparent; border-radius: 8px; text-align: left; cursor: pointer;
    &.selected { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
    .profile-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .default-label { font-size: 12px; color: var(--text-muted); flex-shrink: 0; }
  }
}
</style>
