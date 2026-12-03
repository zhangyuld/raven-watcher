<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Check } from '@element-plus/icons-vue'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import type { PersonaProfile } from '@/types/settings'
import { MULTI_PERSONA_DISCUSSION_ENABLED } from '@/config/features'
/** Conversation participants; an untouched old conversation follows the default personality. */
const props = defineProps<{ profiles: PersonaProfile[]; defaultId: string; selectedId?: string; selectedIds?: string[]; disabled: boolean }>()
/** Membership changes apply to the next scheduled speaker. */
const emit = defineEmits<{ change: [ids: string[]] }>()
const mobile = useMobileLayout()
/** Mobile sheet visibility is independent from the persisted conversation membership. */
const mobileOpen = ref<boolean>(false)
const selected = computed(() => {
  const ids = props.selectedIds?.length ? props.selectedIds : props.selectedId ? [props.selectedId] : [props.defaultId]
  const available = ids.filter(id => props.profiles.some(item => item.id === id))
  const valid = available.length ? available : [props.defaultId]
  return MULTI_PERSONA_DISCUSSION_ENABLED ? valid : valid.slice(0, 1)
})
const names = computed(() => selected.value.map(id => props.profiles.find(item => item.id === id)?.name).filter(Boolean).join('、'))
watch(mobile, value => { if (!value) mobileOpen.value = false })
/** Keep at least one member even when the final selected tag is removed. */
function change(ids: string[]): void { const valid = ids.length ? ids : [props.defaultId]; emit('change', MULTI_PERSONA_DISCUSSION_ENABLED ? valid : valid.slice(0, 1)) }
/** Dismiss the input keyboard before opening the isolated modal sheet. */
function openMobile(): void {
  if (props.disabled) return
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
  mobileOpen.value = true
}
/** Keep one to three members and prevent parallel changes while the parent persists its selection. */
function unavailable(id: string): boolean {
  if (!MULTI_PERSONA_DISCUSSION_ENABLED) return props.disabled
  return props.disabled || (selected.value.includes(id) ? selected.value.length === 1 : selected.value.length >= 3)
}
/** Publish mobile membership changes through the same conversation action used on desktop. */
function toggle(id: string): void {
  if (unavailable(id)) return
  if (!MULTI_PERSONA_DISCUSSION_ENABLED) { change([id]); mobileOpen.value = false; return }
  change(selected.value.includes(id) ? selected.value.filter(value => value !== id) : [...selected.value, id])
}
</script>
<template>
  <el-button v-if="mobile" class="persona-selector persona-trigger" text size="small" :disabled="disabled" :title="names" aria-label="切换对话人格" @click="openMobile"><span class="persona-label">{{ names || '选择人格' }}</span></el-button>
  <el-select v-else-if="!MULTI_PERSONA_DISCUSSION_ENABLED" class="persona-selector persona-select" :data-persona-name="names || '选择人格'" popper-class="chat-persona-popover" size="small" :title="names" :model-value="selected[0]" :disabled="disabled" aria-label="切换对话人格" @update:model-value="change([$event])"><el-option v-for="profile in profiles" :key="profile.id" :value="profile.id" :label="profile.name" /></el-select>
  <el-select v-else class="persona-selector persona-select" :data-persona-name="names || '选择人格'" popper-class="chat-persona-popover" :class="{ multiple: selected.length > 1 }" size="small" multiple collapse-tags collapse-tags-tooltip :multiple-limit="3" :max-collapse-tags="1" :title="names" :model-value="selected" :disabled="disabled" aria-label="切换对话人格" @update:model-value="change"><template #header><small class="muted">选择1～3个人格，按语境自动讨论</small></template><el-option v-for="profile in profiles" :key="profile.id" :value="profile.id" :label="profile.name" /></el-select>
  <el-drawer v-if="mobile" v-model="mobileOpen" class="chat-persona-drawer" direction="btt" size="auto" title="选择对话人格" append-to-body destroy-on-close :lock-scroll="true">
    <p class="persona-sheet-hint">{{ MULTI_PERSONA_DISCUSSION_ENABLED ? `已选 ${selected.length}/3 · 至少保留一个人格` : '每个对话选择一个人格' }}</p>
    <div class="persona-sheet-options" role="group" aria-label="对话人格">
      <button v-for="profile in profiles" :key="profile.id" type="button" class="persona-sheet-option" :class="{ 'is-selected': selected.includes(profile.id) }" :aria-pressed="selected.includes(profile.id)" :disabled="unavailable(profile.id)" @click="toggle(profile.id)"><span>{{ profile.name }}</span><el-icon v-if="selected.includes(profile.id)"><Check /></el-icon></button>
    </div>
    <template #footer><el-button type="primary" @click="mobileOpen = false">完成</el-button></template>
  </el-drawer>
</template>
<style scoped lang="scss">
.persona-selector { min-width: 0; max-width: 128px; flex: 0 1 auto; }
.persona-select {
  display: inline-grid;
  grid-template-columns: minmax(0, 1fr);
  width: max-content;
  font-size: 12px;
  // Element Plus positions the selected label absolutely, so reserve its text width here.
  &::before {
    content: attr(data-persona-name);
    grid-area: 1 / 1;
    visibility: hidden;
    padding-inline: 4px;
    white-space: nowrap;
  }
  :deep(.el-select__wrapper) {
    grid-area: 1 / 1;
    min-height: 26px;
    padding: 2px 4px;
    background: transparent;
    box-shadow: none;
    font-size: inherit;
    line-height: 18px;
  }
}
.persona-selector :deep(.el-select__suffix) { display: none; }
.persona-trigger { width: auto; margin: 0; padding: 2px 4px; .persona-label { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } :deep(> span) { min-width: 0; display: flex; align-items: center; } }
.persona-sheet-hint { margin: 0 0 10px; font-size: 12px; color: var(--text-muted); }
.persona-sheet-options { display: flex; flex-direction: column; gap: 6px; }
.persona-sheet-option { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 44px; padding: 10px 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); color: var(--text-primary); text-align: left; span { min-width: 0; overflow-wrap: anywhere; } &.is-selected { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); .el-icon { color: var(--el-color-primary); } } &:disabled { cursor: default; &:not(.is-selected) { opacity: .45; } } }
</style>
