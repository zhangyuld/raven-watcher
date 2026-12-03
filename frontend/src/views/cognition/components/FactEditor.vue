<script setup lang="ts">
import { computed, reactive, watch } from 'vue'
import EvidenceDetails from './EvidenceDetails.vue'
import EntitySelect from './EntitySelect.vue'
import ChangeHistory from './ChangeHistory.vue'
import type { PersonaProfile } from '@/types/settings'
import type { MemoryDraft, EntityDraft, RelationDraft, MemoryFact, GraphEntity, GraphRelation } from '@/types/cognition'
/** One module-local editor; entity lists are independently fetched from filtered display lists. */
const props = defineProps<{ kind: 'memory' | 'entity' | 'relation'; fact: MemoryFact | GraphEntity | GraphRelation | null; entities: GraphEntity[]; personas?: PersonaProfile[]; busy: boolean; initial?: Partial<RelationDraft> }>()
/** Parent persists before closing so failed saves retain the complete draft. */
const emit = defineEmits<{ save: [value: MemoryDraft | EntityDraft | RelationDraft]; dirty: [value: boolean] }>()
/** Typed editable state for the three explicit assertion forms. */
interface EditorState extends MemoryDraft, EntityDraft, RelationDraft {
  aliasText: string
  scopeMode: '' | 'shared' | 'persona'
  owners: string[]
}
const state = reactive<EditorState>({ persona_id: '', category: '偏好', key: '', content: '', expires_at: '', name: '', entity_type: '人物', aliases: [], aliasText: '', subject_id: '', predicate: '', object_id: '', note: '', valid_from: '', valid_until: '', scopeMode: 'shared', owners: [] })
Object.assign(state, props.initial)
let baseline = JSON.stringify(state)
/** Canvas endpoints may arrive after the editor shell has mounted. */
watch(() => props.initial, value => { if (value) { Object.assign(state, value); baseline = JSON.stringify(state); emit('dirty', false) } }, { immediate: true })
watch(state, () => emit('dirty', JSON.stringify(state) !== baseline), { deep: true })
watch(() => props.fact, fact => {
  if (fact) Object.assign(state, fact)
  if (fact && 'aliases' in fact) {
    state.aliasText = fact.aliases.join('、')
    state.scopeMode = fact.scope_owners == null ? '' : fact.scope_owners.length ? 'persona' : 'shared'
    state.owners = [...(fact.scope_owners ?? [])]
  }
  baseline = JSON.stringify(state)
  emit('dirty', false)
}, { immediate: true })
const missingScope = computed(() => !state.scopeMode || (state.scopeMode === 'persona' && !state.owners.length))
const retiredOwners = computed(() => state.owners.filter(id => !props.personas?.some(person => person.id === id)))
const scopeError = computed(() => missingScope.value ? '请选择实体归属' : retiredOwners.value.length && state.scopeMode === 'persona' ? '请移除已删除的人格' : '')
const allowed = computed(() => props.entities.filter(item => item.status === 'confirmed' || !!props.fact && ['pending', 'rejected'].includes(props.fact.status) && item.status === 'pending'))
/** Submit only the owning domain's editable fields; no source IDs or statuses are user supplied. */
function save(): void {
  if (props.kind === 'memory') emit('save', { persona_id: state.persona_id ?? '', category: state.category, key: state.key, content: state.content, expires_at: state.expires_at })
  else if (props.kind === 'entity') {
    if (scopeError.value) return
    emit('save', {
      name: state.name, entity_type: state.entity_type,
      aliases: state.aliasText.split(/[、,，\n]/u).map(item => item.trim()).filter(Boolean),
      scope_owners: state.scopeMode === 'shared' ? [] : [...state.owners],
    })
  }
  else emit('save', { subject_id: state.subject_id, predicate: state.predicate, object_id: state.object_id, note: state.note, valid_from: state.valid_from, valid_until: state.valid_until })
}
</script>
<template>
  <el-form id="cognition-fact-editor" label-position="top" :disabled="busy" @submit.prevent="save">
    <template v-if="kind === 'memory'"><el-form-item label="所属人格"><el-select v-model="state.persona_id"><el-option label="用户通用记忆" value="" /><el-option v-for="person in personas ?? []" :key="person.id" :label="person.name" :value="person.id" /><el-option v-if="state.persona_id && !(personas ?? []).some(p => p.id === state.persona_id)" :label="state.persona_id + '（已删除人格）'" :value="state.persona_id" /></el-select></el-form-item><el-form-item label="分类"><el-input v-model="state.category" maxlength="80" /></el-form-item><el-form-item label="记忆键（同分类、同键用于冲突检查）"><el-input v-model="state.key" maxlength="120" /></el-form-item><el-form-item label="事实内容"><el-input v-model="state.content" type="textarea" :rows="4" maxlength="4000" /></el-form-item><el-form-item label="有效期（留空为长期）"><el-date-picker v-model="state.expires_at" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable @clear="state.expires_at = ''" /></el-form-item></template>
    <template v-else-if="kind === 'entity'">
      <el-form-item label="名称"><el-input v-model="state.name" maxlength="120" /></el-form-item>
      <el-form-item label="类型"><el-input v-model="state.entity_type" maxlength="80" /></el-form-item>
      <el-form-item label="归属" required :error="state.scopeMode === 'persona' ? scopeError : undefined">
        <el-select v-model="state.scopeMode" placeholder="归属待补齐，请选择" aria-label="实体归属">
          <el-option value="shared" label="通用" />
          <el-option value="persona" label="指定人格" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="state.scopeMode === 'persona'" label="归属人格" required>
        <el-select v-model="state.owners" multiple aria-label="归属人格">
          <el-option v-for="person in personas ?? []" :key="person.id" :value="person.id" :label="person.name" />
          <el-option v-for="id in retiredOwners" :key="id" :value="id" :label="`${id}（已删除人格）`" />
        </el-select>
      </el-form-item>
      <el-form-item label="别名（顿号或逗号分隔）"><el-input v-model="state.aliasText" type="textarea" :rows="3" /></el-form-item>
    </template>
    <template v-else><el-form-item label="起点实体"><EntitySelect v-model="state.subject_id" :initial-options="allowed" :allow-pending="!!fact && ['pending', 'rejected'].includes(fact.status)" :disabled="busy" label="起点实体" /></el-form-item><el-form-item label="关系"><el-input v-model="state.predicate" maxlength="120" /></el-form-item><el-form-item label="终点实体"><EntitySelect v-model="state.object_id" :initial-options="allowed" :allow-pending="!!fact && ['pending', 'rejected'].includes(fact.status)" :disabled="busy" label="终点实体" /></el-form-item><el-form-item label="补充说明"><el-input v-model="state.note" type="textarea" maxlength="4000" /></el-form-item><el-form-item label="生效时间"><el-date-picker v-model="state.valid_from" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable @clear="state.valid_from = ''" /></el-form-item><el-form-item label="失效时间"><el-date-picker v-model="state.valid_until" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable @clear="state.valid_until = ''" /></el-form-item></template>
    <template v-if="fact && kind !== 'memory'"><EvidenceDetails :key="`evidence:${fact.id}`" :sources="fact.sources" sticky /><ChangeHistory :key="`history:${fact.id}`" :history="fact.history" sticky /></template>
    <p class="muted">手动保存视为你的明确陈述。冲突记忆仍需选择替换旧值或保留并列事实。</p>
  </el-form>
</template>
