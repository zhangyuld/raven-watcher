<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import * as api from '@/api/cognition'
import { remoteDesktop } from '@/api/desktop/browser'
import { entityLabel } from '@/hooks/cognition/entityLabels'
import { useCognition } from '@/hooks/cognition/useCognition'
import type { MemoryFact, GraphEntity, GraphRelation, MemoryDraft, EntityDraft, RelationDraft, FactStatus, GraphTabsState, GraphTab } from '@/types/cognition'
import ExtractionPanel from './ExtractionPanel.vue'
import ExtractionBatchPanel from './ExtractionBatchPanel.vue'
import CognitionMaintenance from './CognitionMaintenance.vue'
import QualityControls from './QualityControls.vue'
import FactProvenance from './FactProvenance.vue'
import GraphCanvas from './GraphCanvas.vue'
import GraphDetails from './GraphDetails.vue'
import FactEditor from './FactEditor.vue'
import EntityMergeDialog from './EntityMergeDialog.vue'
import MemoryMaintenance from './memory/MemoryMaintenance.vue'
import { useSettingsStore } from '@/stores/settings'
import CognitionFilterBar from './CognitionFilterBar.vue'
import CognitionPagination from './CognitionPagination.vue'
import GraphRetentionControl from './GraphRetentionControl.vue'
import GraphImportPanel from './GraphImportPanel.vue'
import RecallScopeManager from './RecallScopeManager.vue'
import RetrievalTestPanel from './RetrievalTestPanel.vue'
import { setGraphRetention, getGraphFact } from '@/api/cognition/graphManagement'
import { useFactBatch } from '@/hooks/cognition/useFactBatch'
import type { FactBatchAction, FactKind } from '@/types/cognition'
import FactBatchToolbar from './FactBatchToolbar.vue'
import FactRetentionStatus from './FactRetentionStatus.vue'
import MemoryImportPanel from './memory/MemoryImportPanel.vue'
/** Each settings tab owns an independent domain workspace and local filters. */
const props = defineProps<{ mode: 'memory' | 'graph' }>()
/** Integrate unsaved drafts and active writes with the settings navigation guard. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
/** The three graph views retain independent filters and parent scroll positions. */
const tasksPanel = ref(false)
const maintenancePanel = ref(false)
const graphTabs = reactive<GraphTabsState>({ active: 'graph', filters: { graph: { query: '', statuses: [] }, entities: { query: '', statuses: [] }, relations: { query: '', statuses: [] } }, scroll: { graph: { top: 0, left: 0 }, entities: { top: 0, left: 0 }, relations: { top: 0, left: 0 } } })
const root = ref<HTMLElement>()
const settingsStore = useSettingsStore()
const graphOwners = computed(() => settingsStore.settings?.personas ?? [])
/** Resolve stored persona IDs for graph list labels, including historical owners. */
function graphOwnerLabel(owners: string[]): string {
	if (!owners.length) return '通用'
	return owners.map((id) => graphOwners.value.find((owner) => owner.id === id)?.name ?? id).join('、')
}
const memoryBusy = ref(false)
const importBusy = ref(false)
const scopeBusy = ref(false)
const memoryDirty = ref(false)
const { state, loadSources, load, loadPage, searchList, scheduleListSearch, loadGraph, perform, extract } = useCognition(props.mode, props.mode === 'graph' ? () => graphTabs.filters : undefined, () => graphTabs.active, !remoteDesktop)
const batchKind = computed<FactKind | null>(() => (props.mode === 'memory' ? 'memory' : graphTabs.active === 'entities' ? 'entity' : graphTabs.active === 'relations' ? 'relation' : null))
const batchRecords = computed(() => (batchKind.value === 'memory' ? state.memories.items : batchKind.value === 'entity' ? state.entities.items : batchKind.value === 'relation' ? state.relations.items : []))
const batch = useFactBatch({ state, kind: () => batchKind.value, records: () => batchRecords.value, context: () => JSON.stringify([batchKind.value, state.personaId, state.query, state.statuses, graphTabs.filters, state.memories.page, state.memories.page_size, state.entities.page, state.entities.page_size, state.relations.page, state.relations.page_size]), reload: load })
/** Refresh drawer contents after a confirmed operation may have removed graph records. */
async function executeBatch(action: FactBatchAction): Promise<void> {
	const result = await batch.execute(action)
	if (!result) return
	if (detailId.value && !detail.value) detailId.value = ''
	await refreshSelectedDetail()
}
/** Keep graph viewport state mounted and restore this tab's position after changing panels. */
async function switchGraphTab(value: string | number): Promise<void> {
	const next = String(value).replace(/^cognition-/, '')
	if (!['graph', 'entities', 'relations'].includes(next) || state.busy) return
	const viewport = root.value?.closest<HTMLElement>('.settings-tabs > .el-tabs__content')
	if (viewport) graphTabs.scroll[graphTabs.active] = { top: viewport.scrollTop, left: viewport.scrollLeft }
	graphTabs.active = next as GraphTab
	await load()
	detailId.value = ''
	await nextTick()
	if (graphTabs.active === next && viewport) viewport.scrollTo(graphTabs.scroll[graphTabs.active])
}
/** Editor and merge dialogs are kept out of the server result state. */
const editor = ref<{ kind: 'memory' | 'entity' | 'relation'; fact: MemoryFact | GraphEntity | GraphRelation | null } | null>(null)
const allEntities = ref<GraphEntity[]>([])
const editorDirty = ref(false)
const mergeSource = ref<GraphEntity | null>(null)
const mergeAdditional = ref<GraphEntity[]>([])
/** Initial endpoints supplied by an entity detail action. */
const relationInitial = ref<Partial<RelationDraft>>()
/** One live detail selection shared by graph and list entries. */
const detailId = ref('')
const detailExtra = ref<GraphEntity | GraphRelation | null>(null)
const detailRevision = ref(0)
/** Refresh the selected record even when it is outside the current list and graph. */
async function refreshSelectedDetail(): Promise<void> {
	detailRevision.value++
	if (detailExtra.value) {
		try {
			detailExtra.value = await getGraphFact({ kind: 'name' in detailExtra.value ? 'entity' : 'relation', id: detailExtra.value.id })
		} catch {
			detailExtra.value = null
			detailId.value = ''
		}
	}
}
/** Apply importance changes through the same mutation lock as other detail actions. */
async function changeImportance(fact: MemoryFact | GraphEntity | GraphRelation): Promise<void> {
	if (await perform(() => api.pinCognition({ id: fact.id, pinned: !fact.quality?.pinned }))) await refreshSelectedDetail()
}
/** Confirm source-independent retention and refresh any off-page selected relationship. */
async function changeRetention(fact: MemoryFact | GraphEntity | GraphRelation): Promise<void> {
	if (state.busy) return
	const enabled = !fact.retained
	const description = enabled ? ('category' in fact ? '此记忆将独立保留，不随原对话删除或因低分自动淘汰。有效期仍控制是否参与检索。' : 'name' in fact ? '此实体将独立保留，删除原对话后仍可检索。' : '此关系及两端实体将独立保留，删除原对话后仍可检索。') : '取消这条记录的独立保护；若原来源已删除且无其他有效来源，记录及相关关系可能被清理。有独立人工来源或其他长久关系保护的记录继续保留。'
	try {
		await ElMessageBox.confirm(description, enabled ? '长久保留' : '取消长久保留', { confirmButtonText: '确认', cancelButtonText: '取消' })
	} catch {
		return
	}
	if (await perform(() => setGraphRetention({ kind: 'category' in fact ? 'memory' : 'name' in fact ? 'entity' : 'relation', id: fact.id, enabled }))) {
		await refreshSelectedDetail()
	}
}
const detail = computed(() => [...(detailExtra.value ? [detailExtra.value] : []), ...state.entities.items, ...state.relations.items].find((item) => item.id === detailId.value) ?? null)
/** Read provenance only for the clicked canvas record, ignoring stale selections. */
async function selectCanvasFact(id: string): Promise<void> {
	detailId.value = id
	detailExtra.value = null
	try {
		const fact = await getGraphFact({ id, kind: state.graph.entities.some((node) => node.id === id) ? 'entity' : 'relation' })
		if (detailId.value === id) detailExtra.value = fact
	} catch (error) {
		if (detailId.value === id) {
			detailId.value = ''
			state.error = String(error)
		}
	}
}
/** Open the existing editor after closing the selected record drawer. */
async function editDetail(fact: GraphEntity | GraphRelation): Promise<void> {
	detailId.value = ''
	await edit('name' in fact ? 'entity' : 'relation', fact)
}
const labels: Record<FactStatus, string> = { pending: '候选待确认', confirmed: '已确认', rejected: '已拒绝', superseded: '已替换', expired: '已过期' }
const autoSave = computed(() => (props.mode === 'memory' ? state.settings.auto_save_memory : state.settings.auto_save_graph))
watch(
	() => state.busy || memoryBusy.value || importBusy.value || scopeBusy.value,
	(value) => emit('busy', value)
)
watch(
	() => editorDirty.value || memoryDirty.value,
	(value) => emit('dirty', value)
)
/** Open editors with a separate unfiltered set of selectable confirmed endpoints. */
async function edit(kind: 'memory' | 'entity' | 'relation', fact: MemoryFact | GraphEntity | GraphRelation | null = null): Promise<void> {
	relationInitial.value = undefined
	if (kind === 'relation') {
		if (
			!(await perform(async () => {
				allEntities.value = (await api.listEntities({ status: fact && ['pending', 'rejected'].includes(fact.status) ? '' : 'confirmed', eligible: true })).items
			}, ''))
		)
			return
	}
	editor.value = { kind, fact }
	editorDirty.value = false
}
/** Preserve input on a failed save; clear it only after API acknowledgement. */
async function save(value: MemoryDraft | EntityDraft | RelationDraft): Promise<void> {
	const selected = editor.value
	if (!selected) return
	const id = selected.fact?.id
	const success = await perform(async () => {
		return selected.kind === 'memory' ? api.saveMemory({ id, value: value as MemoryDraft }) : selected.kind === 'entity' ? api.saveEntity({ id, value: value as EntityDraft }) : api.saveRelation({ id, value: value as RelationDraft })
	})
	if (success) {
		editor.value = null
		editorDirty.value = false
		detailRevision.value++
	}
}
/** Ask before discarding the only editable copy of a draft. */
async function closeEditor(done: () => void): Promise<void> {
	if (state.busy) return
	if (editorDirty.value) {
		try {
			await ElMessageBox.confirm('丢弃当前未保存的修改？', '关闭编辑', { confirmButtonText: '丢弃', cancelButtonText: '继续编辑' })
		} catch {
			return
		}
	}
	editor.value = null
	editorDirty.value = false
	done()
}
/** User confirmation applies to evidence currently visible on the candidate card. */
async function review(kind: 'memory' | 'entity' | 'relation', id: string, action: 'confirm' | 'replace' | 'keep' | 'reject'): Promise<void> {
	if (kind === 'relation' && action !== 'reject') {
		try {
			await ElMessageBox.confirm('确认此关系也会确认其两端的待确认实体，请核验名称和来源证据。', '确认关系', { confirmButtonText: '确认', cancelButtonText: '取消' })
		} catch {
			return
		}
	}
	await perform(() => api.reviewFact({ kind, id, action }))
}
/** Explain forgetting before deleting fact-owned evidence and unsupported descendants. */
async function remove(kind: 'memory' | 'entity' | 'relation', id: string): Promise<void> {
	if (state.busy) return
	const notice = kind === 'entity' ? '删除此实体会同时移除与它连接的关系。' : kind === 'relation' ? '删除此关系，不直接删除两端实体。' : ''
	try {
		await ElMessageBox.confirm(notice + '删除此记录，同时清理仅由它支持的派生记录与引用。有其他独立来源的事实会保留。', '删除记录', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' })
	} catch {
		return
	}
	if ((await perform(() => api.deleteFact({ kind, id }), '记录已删除')) && detailId.value === id) detailId.value = ''
}
/** Route drawer deletion through the same confirmed mutation as list actions. */
async function removeDetail(fact: GraphEntity | GraphRelation): Promise<void> {
	await remove('name' in fact ? 'entity' : 'relation', fact.id)
}
/** Start a relationship with the displayed entity as its editable origin. */
async function addRelation(fact: GraphEntity): Promise<void> {
	if (state.busy) return
	await edit('relation')
	if (editor.value?.kind === 'relation') relationInitial.value = { subject_id: fact.id }
}
/** Open a relationship even when it is outside the currently displayed graph or list page. */
function selectRelation(fact: GraphRelation): void {
	detailExtra.value = fact
	detailId.value = fact.id
}
/** Show the merge shell immediately; it owns target loading and failures. */
async function openMerge(source: GraphEntity): Promise<void> {
	mergeAdditional.value = []
	mergeSource.value = source
	state.error = ''
}
/** Capture the currently selected entities from this page only. */
function openBatchMerge(): void {
	const sources = state.entities.items.filter((item) => batch.selected.value.includes(item.id))
	const [source, ...additional] = sources
	if (!source || !additional.length || sources.some((item) => !['pending', 'confirmed'].includes(item.status))) return
	mergeAdditional.value = additional
	mergeSource.value = source
	state.error = ''
}
/** Apply the explicit endpoint/alias/evidence merge. */
async function merge(target: string, alignScope: boolean): Promise<void> {
	if (!mergeSource.value || !target) return
	if (await perform(() => api.mergeEntities({ sourceId: mergeSource.value!.id, targetId: target, sourceIds: mergeAdditional.value.map((item) => item.id), alignScope }))) {
		mergeSource.value = null
		batch.clear()
	}
}
/** Stop one extraction without cancelling an unrelated chat reply. */
async function cancelJob(id: string): Promise<void> {
	await perform(() => api.cancelExtraction(id), '提取已停止')
}
/** Retry only the explicitly selected durable job. */
async function retryJob(id: string): Promise<void> {
	await perform(() => api.retryExtraction(id), '重新提取已开始')
}
/** Save one switch against fresh settings so the other tab's switches are not overwritten. */
async function toggle(key: 'memory_enabled' | 'graph_enabled' | 'automatic_memory' | 'automatic_graph' | 'auto_save_memory' | 'auto_save_graph', enabled: unknown): Promise<void> {
	await perform(async () => {
		const settings = await api.getCognitionSettings()
		await api.saveCognitionSettings({ ...settings, [key]: !!enabled })
	})
}
</script>
<template>
	<div ref="root" class="cognition-workspace">
		<h2 class="settings-module-title">{{ mode === 'memory' ? '长期记忆' : '知识图谱' }}</h2>
		<p class="muted settings-module-description">本地 SQLite 保存，仅已确认且有效的事实参与对话检索，无需 Embedding 模型。</p>
		<div v-if="!remoteDesktop" class="cognition-toolbar">
			<MemoryImportPanel v-if="mode === 'memory'" :disabled="state.busy || memoryBusy" @changed="load" @busy="importBusy = $event">
				<template #before><el-button :disabled="state.busy || state.loading || importBusy || memoryBusy" @click="load">刷新</el-button></template>
			</MemoryImportPanel>
			<GraphImportPanel v-else :disabled="state.busy || scopeBusy" @changed="load" @busy="importBusy = $event">
				<template #before><el-button :disabled="state.busy || state.loading || importBusy || scopeBusy" @click="load">刷新</el-button></template>
			</GraphImportPanel>
			<div class="cognition-actions">
				<RetrievalTestPanel :key="mode" :domain="mode" />
				<el-button @click="tasksPanel = true">提取任务</el-button>
				<el-button @click="maintenancePanel = true">维护</el-button>
				<RecallScopeManager v-if="mode === 'graph'" domain="graph" :disabled="state.busy || importBusy" @busy="scopeBusy = $event" @changed="load" />
			</div>
		</div>
		<p v-if="state.error" class="error" role="alert">{{ state.error }}</p>
		<p v-if="state.result" class="muted">{{ state.result }}</p>
		<el-drawer v-model="tasksPanel" title="提取任务" size="min(680px, 94vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false">
			<ExtractionBatchPanel :mode="mode" :jobs="state.jobs" @changed="load" @cancel="cancelJob" @retry="retryJob">
				<ExtractionPanel v-model:source-key="state.sourceKey" :mode="mode" :auto-save="autoSave" :sources="state.sources" :busy="state.busy || state.loading" @sources="loadSources" @extract="extract" />
			</ExtractionBatchPanel>
    <template #footer><div class="management-drawer-footer"><el-button @click="tasksPanel = false">关闭</el-button></div></template>
		</el-drawer>
		<el-drawer v-model="maintenancePanel" title="维护" size="min(680px, 94vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false" :show-close="!memoryBusy">
			<section aria-label="提取与检索">
				<h3>提取与检索</h3>
				<div class="switches">
					<el-switch :model-value="mode === 'memory' ? state.settings.memory_enabled : state.settings.graph_enabled" :disabled="state.busy || state.loading" active-text="对话可检索已确认事实" @change="toggle(mode === 'memory' ? 'memory_enabled' : 'graph_enabled', $event)" />
					<el-switch :model-value="mode === 'memory' ? state.settings.automatic_memory : state.settings.automatic_graph" :disabled="state.busy || state.loading" active-text="所有对话自动提取" @change="toggle(mode === 'memory' ? 'automatic_memory' : 'automatic_graph', $event)" />
					<el-switch :model-value="autoSave" :disabled="state.busy || state.loading" active-text="提取后自动入库" @change="toggle(mode === 'memory' ? 'auto_save_memory' : 'auto_save_graph', $event)" />
				</div>
				<p class="muted">{{ autoSave ? '通过来源校验后自动保存并参与检索，重复内容合并，冲突保留供事后审核。人工修改或删除的内容不会被自动覆盖或恢复。' : '提取结果暂存在候选区，人工确认后参与检索。' }} 用户消息会发送给当前在线对话模型提取，助手回复不作为事实。</p>
			</section>
			<MemoryMaintenance v-if="mode === 'memory'" @changed="load" @busy="memoryBusy = $event" @dirty="memoryDirty = $event" />
			<CognitionMaintenance :mode="mode" @changed="load" />
    <template #footer><div class="management-drawer-footer"><el-button :disabled="memoryBusy" @click="maintenancePanel = false">关闭</el-button></div></template>
		</el-drawer>
		<div v-if="mode === 'memory'" class="memory-search" role="search" aria-label="长期记忆检索">
			<el-select v-model="state.personaId" class="memory-owner-filter" :empty-values="[null, undefined]" aria-label="筛选记忆人格" :disabled="state.busy || state.loading" @change="scheduleListSearch('memories')">
				<el-option label="全部人格与通用记忆" value="__all__" />
				<el-option label="用户通用记忆" value="" />
				<el-option v-for="person in settingsStore.settings?.personas ?? []" :key="person.id" :value="person.id" :label="person.name" />
			</el-select>
			<CognitionFilterBar :value="state" :disabled="state.busy || state.loading" @change="Object.assign(state, $event)" @search="searchList('memories')" @dropdown-change="scheduleListSearch('memories')" />
		</div>
		<template v-if="mode === 'memory'">
			<p v-if="state.loading" class="muted" role="status">正在读取…</p>
			<div class="section-heading">
				<h3>记忆 · {{ state.memories.total }}</h3>
				<el-button type="primary" :disabled="state.busy" @click="edit('memory')">添加记忆</el-button>
			</div>
			<p v-if="!state.loading && !state.memories.total" class="muted">暂无匹配记忆。可手动录入，或选择来源提取候选。</p>
			<FactBatchToolbar :selected="batch.selected.value.length" :total="state.memories.items.length" :all="batch.all.value" :indeterminate="batch.indeterminate.value" :allowed="batch.allowed.value" :disabled="state.loading || state.busy" @all="batch.toggleAll" @clear="batch.clear" @action="executeBatch" />
			<article v-for="fact in state.memories.items" :key="fact.id" :class="{ 'is-selected': batch.selected.value.includes(fact.id) }">
				<el-checkbox class="fact-select" :model-value="batch.selected.value.includes(fact.id)" :aria-label="`选择记忆 ${fact.key}`" :disabled="state.busy || state.loading" @change="batch.toggle(fact.id, !!$event)" />
				<div class="fact-info">
					<div class="fact-heading">
						<el-tag class="fact-owner" size="small" type="info" effect="plain" :title="graphOwnerLabel(fact.persona_id ? [fact.persona_id] : [])">{{ graphOwnerLabel(fact.persona_id ? [fact.persona_id] : []) }}</el-tag>
						<strong>{{ fact.category }} / {{ fact.key }}</strong>
						<FactRetentionStatus :retained="fact.retained" />
						<el-tag size="small">{{ labels[fact.status] }}</el-tag>
					</div>
					<details v-if="fact.content.length > 180" class="fact-summary">
						<summary>{{ fact.content.slice(0, 180) }}…</summary>
						<p class="fact-text">{{ fact.content }}</p>
					</details>
					<p v-else class="fact-text">{{ fact.content }}</p>
					<p v-if="fact.expires_at" class="muted">有效期至 {{ fact.expires_at }}</p>
					<div v-if="fact.conflicts.length" class="conflicts">
						<strong>相同分类和键的已有事实</strong>
						<p v-for="conflict in fact.conflicts" :key="conflict.id">{{ conflict.content }}</p>
					</div>
				</div>
				<div class="fact-controls">
					<div class="fact-control-row fact-info-row">
						<QualityControls :quality="fact.quality" />
						<FactProvenance :sources="fact.sources" :history="fact.history" :disabled="state.busy" />
					</div>
					<div class="fact-control-row">
						<el-button v-if="fact.status === 'confirmed' || fact.status === 'expired'" size="small" :disabled="state.busy" @click="changeImportance(fact)">{{ fact.quality?.pinned ? '取消重要标记' : '标为重要' }}</el-button>
						<GraphRetentionControl v-if="fact.status === 'confirmed' || fact.status === 'expired'" bordered :retained="fact.retained" :eligible="['confirmed', 'expired'].includes(fact.status)" :disabled="state.busy" @change="changeRetention(fact)" />
						<el-button size="small" :disabled="state.busy" @click="edit('memory', fact)">编辑</el-button>
						<el-button size="small" :disabled="state.busy" @click="remove('memory', fact.id)">删除</el-button>
						<template v-if="fact.status === 'pending'">
							<el-button v-if="!fact.conflicts.length" type="primary" size="small" :disabled="state.busy" @click="review('memory', fact.id, 'confirm')">确认</el-button>
							<template v-else>
								<el-button type="primary" size="small" :disabled="state.busy" @click="review('memory', fact.id, 'replace')">替换旧值</el-button>
								<el-button size="small" :disabled="state.busy" @click="review('memory', fact.id, 'keep')">保留并列事实</el-button>
							</template>
							<el-button size="small" :disabled="state.busy" @click="review('memory', fact.id, 'reject')">拒绝</el-button>
						</template>
					</div>
				</div>
			</article>
			<CognitionPagination :page="state.memories.page" :page-size="state.memories.page_size" :total="state.memories.total" :disabled="state.loading || state.busy" label="长期记忆分页" @change="loadPage('memories', $event)" />
		</template>
		<template v-else>
			<GraphDetails :fact="detail" :busy="state.busy" :error="state.error" :revision="detailRevision" @close="((detailId = ''), (detailExtra = null))" @edit="editDetail" @remove="removeDetail" @add-relation="addRelation" @select-relation="selectRelation" @retention-change="changeRetention" @importance-change="changeImportance" @merge="openMerge" />
			<el-tabs class="graph-tabs" :model-value="`cognition-${graphTabs.active}`" @update:model-value="switchGraphTab">
				<el-tab-pane label="图谱" name="cognition-graph" :disabled="state.busy">
					<CognitionFilterBar :value="graphTabs.filters.graph" graph-only :disabled="state.busy || state.loading" @change="Object.assign(graphTabs.filters.graph, $event)" @search="loadGraph" />
					<GraphCanvas :graph="state.graph" :selected-id="detailId" :request-loading="state.loading" @select="selectCanvasFact" />
				</el-tab-pane>
				<el-tab-pane label="实体" name="cognition-entities" :disabled="state.busy">
					<CognitionFilterBar :value="graphTabs.filters.entities" :owners="graphOwners" :disabled="state.busy || state.loading" @change="Object.assign(graphTabs.filters.entities, $event)" @search="searchList('entities')" @dropdown-change="scheduleListSearch('entities')" />
					<div class="section-heading">
						<h3>实体 · {{ state.entities.total }}</h3>
						<el-button type="primary" :disabled="state.busy" @click="edit('entity')">添加实体</el-button>
					</div>
					<p v-if="!state.entities.total && !state.loading" class="muted">暂无匹配实体。</p>
					<FactBatchToolbar :selected="batch.selected.value.length" :total="state.entities.items.length" :all="batch.all.value" :indeterminate="batch.indeterminate.value" :allowed="batch.allowed.value" :disabled="state.loading || state.busy" @all="batch.toggleAll" @clear="batch.clear" @action="executeBatch">
						<template #actions>
							<el-button v-if="batch.selected.value.length > 1" size="small" type="primary" plain :disabled="state.loading || state.busy || state.entities.items.some((item) => batch.selected.value.includes(item.id) && !['pending', 'confirmed'].includes(item.status))" @click="openBatchMerge">合并所选</el-button>
						</template>
					</FactBatchToolbar>
					<article v-for="fact in state.entities.items" :key="fact.id" :class="{ 'is-selected': batch.selected.value.includes(fact.id) }">
						<el-checkbox class="fact-select" :model-value="batch.selected.value.includes(fact.id)" :aria-label="`选择实体 ${fact.name}`" :disabled="state.busy || state.loading" @change="batch.toggle(fact.id, !!$event)" />
						<div class="fact-info">
							<div class="fact-heading">
								<button class="detail-link" @click="detailId = fact.id">{{ entityLabel(fact, graphOwners) }}</button>
								<FactRetentionStatus :retained="fact.retained" :retained-by-relation="fact.retained_by_relation" />
								<el-tag size="small">{{ labels[fact.status] }}</el-tag>
							</div>
							<p class="muted">别名：{{ fact.aliases.join('、') || '无' }}</p>
						</div>
						<div class="fact-controls">
							<div class="fact-control-row fact-info-row">
								<QualityControls :quality="fact.quality" />
								<FactProvenance :sources="fact.sources" :history="fact.history" :disabled="state.busy" />
							</div>
							<div class="fact-control-row">
								<el-button v-if="fact.status === 'confirmed'" size="small" :disabled="state.busy" @click="changeImportance(fact)">{{ fact.quality?.pinned ? '取消重要标记' : '标为重要' }}</el-button>
								<GraphRetentionControl v-if="fact.status === 'confirmed'" bordered :retained="fact.retained" :eligible="fact.status === 'confirmed'" :disabled="state.busy" @change="changeRetention(fact)" />
								<el-button size="small" :disabled="state.busy" @click="edit('entity', fact)">编辑</el-button>
								<el-button v-if="fact.status === 'confirmed' || fact.status === 'pending'" size="small" :disabled="state.busy" @click="openMerge(fact)">合并</el-button>
								<el-button size="small" :disabled="state.busy" @click="remove('entity', fact.id)">删除</el-button>
								<template v-if="fact.status === 'pending'">
									<el-button type="primary" size="small" :disabled="state.busy" @click="review('entity', fact.id, 'confirm')">确认</el-button>
									<el-button size="small" :disabled="state.busy" @click="review('entity', fact.id, 'reject')">拒绝</el-button>
								</template>
							</div>
						</div>
					</article>
					<CognitionPagination :page="state.entities.page" :page-size="state.entities.page_size" :total="state.entities.total" :disabled="state.loading || state.busy" label="实体分页" @change="loadPage('entities', $event)" />
				</el-tab-pane>
				<el-tab-pane label="关系" name="cognition-relations" :disabled="state.busy">
					<CognitionFilterBar :value="graphTabs.filters.relations" :owners="graphOwners" :disabled="state.busy || state.loading" @change="Object.assign(graphTabs.filters.relations, $event)" @search="searchList('relations')" @dropdown-change="scheduleListSearch('relations')" />
					<div class="section-heading">
						<h3>关系 · {{ state.relations.total }}</h3>
						<el-button type="primary" :disabled="state.busy" @click="edit('relation')">添加关系</el-button>
					</div>
					<p v-if="!state.relations.total && !state.loading" class="muted">暂无匹配关系。</p>
					<FactBatchToolbar :selected="batch.selected.value.length" :total="state.relations.items.length" :all="batch.all.value" :indeterminate="batch.indeterminate.value" :allowed="batch.allowed.value" :disabled="state.loading || state.busy" @all="batch.toggleAll" @clear="batch.clear" @action="executeBatch" />
					<article v-for="fact in state.relations.items" :key="fact.id" :class="{ 'is-selected': batch.selected.value.includes(fact.id) }">
						<el-checkbox class="fact-select" :model-value="batch.selected.value.includes(fact.id)" :aria-label="`选择关系 ${fact.subject} ${fact.predicate} ${fact.object}`" :disabled="state.busy || state.loading" @change="batch.toggle(fact.id, !!$event)" />
						<div class="fact-info">
							<div class="fact-heading">
								<el-tag v-if="fact.scope_owners" class="fact-owner" size="small" type="info" effect="plain" :title="graphOwnerLabel(fact.scope_owners)">{{ graphOwnerLabel(fact.scope_owners) }}</el-tag>
								<button class="detail-link" @click="detailId = fact.id">{{ fact.subject_entity ? entityLabel(fact.subject_entity, graphOwners) : fact.subject }} → {{ fact.predicate }} → {{ fact.object_entity ? entityLabel(fact.object_entity, graphOwners) : fact.object }}</button>
								<FactRetentionStatus :retained="fact.retained" />
								<el-tag size="small">{{ labels[fact.status] }}</el-tag>
							</div>
							<p class="relation-note" :title="fact.note">{{ fact.note }}</p>
							<p class="muted">有效时间：{{ fact.valid_from || '不限' }} — {{ fact.valid_until || '不限' }}</p>
						</div>
						<div class="fact-controls">
							<div class="fact-control-row fact-info-row">
								<QualityControls :quality="fact.quality" />
								<FactProvenance :sources="fact.sources" :history="fact.history" :disabled="state.busy" />
							</div>
							<div class="fact-control-row">
								<el-button v-if="fact.status === 'confirmed'" size="small" :disabled="state.busy" @click="changeImportance(fact)">{{ fact.quality?.pinned ? '取消重要标记' : '标为重要' }}</el-button>
								<GraphRetentionControl v-if="fact.status === 'confirmed'" bordered :retained="fact.retained" :eligible="fact.status === 'confirmed'" :disabled="state.busy" @change="changeRetention(fact)" />
								<el-button size="small" :disabled="state.busy" @click="edit('relation', fact)">编辑</el-button>
								<el-button size="small" :disabled="state.busy" @click="remove('relation', fact.id)">删除</el-button>
								<template v-if="fact.status === 'pending'">
									<el-button type="primary" size="small" :disabled="state.busy" @click="review('relation', fact.id, 'confirm')">确认关系与两端实体</el-button>
									<el-button size="small" :disabled="state.busy" @click="review('relation', fact.id, 'reject')">拒绝</el-button>
								</template>
							</div>
						</div>
					</article>
					<CognitionPagination :page="state.relations.page" :page-size="state.relations.page_size" :total="state.relations.total" :disabled="state.loading || state.busy" label="关系分页" :jump="false" @change="loadPage('relations', $event)" />
				</el-tab-pane>
			</el-tabs>
		</template>
		<el-dialog :model-value="!!editor" class="cognition-fact-dialog" title="编辑事实" width="min(640px, 90vw)" :before-close="closeEditor" align-center append-to-body>
			<FactEditor v-if="editor" :kind="editor.kind" :initial="relationInitial" :fact="editor.fact" :entities="allEntities" :personas="settingsStore.settings?.personas ?? []" :busy="state.busy" @save="save" @dirty="editorDirty = $event" />
			<p v-if="state.error" class="error">{{ state.error }}</p>
			<template #footer>
				<el-button :disabled="state.busy" @click="closeEditor(() => {})">取消</el-button>
				<el-button type="primary" native-type="submit" form="cognition-fact-editor" :loading="state.busy">保存</el-button>
			</template>
		</el-dialog>
		<EntityMergeDialog v-if="mergeSource" :source="mergeSource" :additional="mergeAdditional" :busy="state.busy" :error="state.error" @close="mergeSource = null" @merge="merge" />
	</div>
</template>
<style scoped lang="scss">
.switches {
	display: flex;
	flex-wrap: wrap;
	align-items: center;
	gap: 12px 24px;
	margin: 16px 0;
	@media (max-width: 480px) { flex-direction: column; align-items: flex-start; }
}
.cognition-toolbar {
	display: grid;
	grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
	align-items: start;
	gap: 8px 16px;
	margin-bottom: 10px;
	@media (max-width: 767px) {
		grid-template-columns: minmax(0, 1fr);
	}
}
.cognition-actions {
	display: flex;
	flex-wrap: wrap;
	justify-content: flex-end;
	gap: 8px;
	.el-button {
		margin: 0;
	}
	@media (max-width: 767px) {
		justify-content: flex-start;
	}
}
.memory-search {
	display: flex;
	align-items: center;
	flex-wrap: wrap;
	gap: 10px;
	margin: 12px 0;
	.memory-owner-filter {
		flex: 0 0 200px;
		width: 200px;
		margin: 0;
	}
	:deep(.filters) {
		flex: 1 1 560px;
		min-width: 0;
		margin: 0;
		flex-wrap: nowrap;
		gap: 8px;
		.el-select {
			flex: 0 0 130px;
			width: 130px;
		}
		.el-input {
			flex: 1;
			min-width: 150px;
		}
		.el-button {
			flex-shrink: 0;
			margin: 0;
		}
	}
}
@media (max-width: 767px) {
	.memory-search {
		.memory-owner-filter {
			flex: 1 1 100%;
		}
		:deep(.filters) {
			flex-wrap: wrap;
		}
	}
}

:global(.cognition-fact-dialog) {
	display: flex;
	flex-direction: column;
	max-height: 80vh;
	margin: 16px auto;
}
:global(.cognition-fact-dialog .el-dialog__body) {
	min-height: 0;
	overflow-y: auto;
}
:global(.cognition-fact-dialog .el-dialog__header),
:global(.cognition-fact-dialog .el-dialog__footer) {
	flex: 0 0 auto;
}
.memory-owner-filter {
	width: 220px;
	margin: 12px 0;
}
.cognition-workspace {
	.graph-tabs {
		overflow-anchor: none;
		:deep(> .el-tabs__header) {
			position: sticky;
			top: 0;
			z-index: 2;
			background: var(--surface);
		}
		:deep(.el-tabs__nav) {
			padding: 3px;
			gap: 2px;
			border-radius: 10px;
			background: var(--surface-muted);
		}
		:deep(.el-tabs__active-bar),
		:deep(.el-tabs__nav-wrap::after) {
			display: none;
		}
		:deep(.el-tabs__item) {
			padding-inline: 16px;
			height: 34px;
			border-radius: 7px;
			color: var(--text-muted);
			&:hover {
				color: var(--text-primary);
			}
			&.is-active {
				background: var(--surface-hover);
				color: var(--text-primary);
				font-weight: 600;
			}
			&:focus-visible {
				outline: 2px solid var(--el-color-primary);
				outline-offset: -2px;
			}
			@media (max-width: 767px) {
				height: 44px;
			}
		}
	}
	.filters,
	.section-heading,
	.fact-heading {
		display: flex;
		gap: 12px;
		align-items: center;
		flex-wrap: wrap;
	}
	.filters {
		.el-input {
			flex: 1;
			min-width: 150px;
		}
		.el-select {
			width: 140px;
		}
	}
	.section-heading {
		justify-content: space-between;
		margin-top: 24px;
	}
	article {
		&.is-selected {
			border-color: var(--el-color-primary);
			background: var(--el-color-primary-light-9);
		}
		.fact-select {
			flex: 0 0 auto;
			align-self: flex-start;
			margin: 0;
		}
		display: flex;
		align-items: center;
		gap: 16px;
		.fact-info {
			flex: 1;
			min-width: 0;
		}
		.fact-heading {
			flex-wrap: nowrap;
			gap: 8px;
			strong,
			.detail-link {
				min-width: 0;
				overflow: hidden;
				text-overflow: ellipsis;
				white-space: nowrap;
			}
			.el-tag {
				flex-shrink: 0;
			}
		}
		border: 1px solid var(--line);
		border-radius: 8px;
		margin: 8px 0;
		padding: 10px 12px;
		overflow-wrap: anywhere;
		.detail-link {
			border: 0;
			background: transparent;
			padding: 0;
			color: inherit;
			font: inherit;
			font-weight: 600;
			text-align: left;
			cursor: pointer;
			&:hover {
				color: var(--el-color-primary);
			}
		}
		p {
			margin: 6px 0;
			font-size: 13px;
		}
		.fact-summary {
			font-size: 13px;
			margin: 6px 0;
			summary {
				cursor: pointer;
			}
		}
		.relation-note {
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}
		.fact-text {
			white-space: pre-wrap;
			user-select: text;
		}
		.conflicts {
			border-left: 2px solid var(--el-color-primary);
			padding-left: 12px;
			margin-bottom: 16px;
			font-size: 13px;
		}
		.fact-owner {
			max-width: min(32%, 10em);
			:deep(.el-tag__content) {
				min-width: 0;
				overflow: hidden;
				text-overflow: ellipsis;
			}
		}
		.fact-controls {
			display: flex;
			flex-direction: column;
			align-items: flex-end;
			gap: 4px;
			max-width: 100%;
		}
		.fact-control-row {
			display: flex;
			align-items: center;
			justify-content: flex-end;
			flex-wrap: wrap;
			gap: 8px;
			.el-button { margin: 0; }
		}
		.fact-info-row {
			flex-wrap: nowrap;
		}
		@media (max-width: 767px) {
			flex-wrap: wrap;
			.fact-info { flex-basis: calc(100% - 44px); }
			.fact-controls { margin-inline-start: auto; }
		}
	}
}
</style>
