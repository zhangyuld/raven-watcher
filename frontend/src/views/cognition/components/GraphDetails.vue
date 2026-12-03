<script setup lang="ts">
import { entityLabel } from '@/hooks/cognition/entityLabels'
import { useSettingsStore } from '@/stores/settings'
import { onBeforeUnmount, reactive, watch } from 'vue'
import { listRelations } from '@/api/cognition'
import type { CognitionPage, CognitionPageChange, GraphEntity, GraphRelation, FactStatus } from '@/types/cognition'
import EvidenceDetails from './EvidenceDetails.vue'
import ChangeHistory from './ChangeHistory.vue'
import CognitionPagination from './CognitionPagination.vue'
import GraphRetentionControl from './GraphRetentionControl.vue'
import FactRetentionStatus from './FactRetentionStatus.vue'
/** Selected live node or edge, regardless of whether it was chosen from the graph or list. */
const props = defineProps<{ fact: GraphEntity | GraphRelation | null; busy: boolean; error?: string; revision: number }>()
/** Editing remains owned by the workspace's existing typed editor. */
defineEmits<{ close: []; edit: [fact: GraphEntity | GraphRelation]; remove: [fact: GraphEntity | GraphRelation]; addRelation: [fact: GraphEntity]; selectRelation: [fact: GraphRelation]; retentionChange: [fact: GraphEntity | GraphRelation]; importanceChange: [fact: GraphEntity | GraphRelation]; merge: [fact: GraphEntity] }>()
/** Node-local relationship page and independent request status. */
interface RelationsState {
	page: CognitionPage<GraphRelation>
	loading: boolean
	error: string
}
const relations = reactive<RelationsState>({ page: { items: [], total: 0, page: 1, page_size: 50 }, loading: false, error: '' })
const labels: Record<FactStatus, string> = { pending: '候选待确认', confirmed: '已确认', rejected: '已拒绝', superseded: '已替换', expired: '已过期' }
let generation = 0
/** Load all directions and statuses independently of canvas and management-list filters. */
async function loadRelations(change?: CognitionPageChange): Promise<void> {
	const fact = props.fact
	if (!fact || !('name' in fact)) return
	const ticket = ++generation
	relations.loading = true
	relations.error = ''
	try {
		const page = await listRelations({ entity_id: fact.id, page: change?.page ?? relations.page.page, page_size: change?.pageSize ?? relations.page.page_size })
		if (ticket === generation) relations.page = page
	} catch (error) {
		if (ticket === generation) relations.error = String(error)
	} finally {
		if (ticket === generation) relations.loading = false
	}
}
watch(
	() => props.fact?.id,
	() => {
		generation++
		relations.page = { items: [], total: 0, page: 1, page_size: 50 }
		relations.error = ''
		relations.loading = false
		void loadRelations()
	},
	{ immediate: true }
)
watch(
	() => props.revision,
	() => {
		void loadRelations()
	}
)
onBeforeUnmount(() => {
	generation++
})
const settings = useSettingsStore()
</script>
<template>
	<el-drawer class="fact-drawer" body-class="drawer-body" :model-value="!!fact" title="图谱详情" size="min(640px, 92vw)" header-class="management-drawer-header" append-to-body :close-on-click-modal="false" :close-on-press-escape="false" @update:model-value="!$event && $emit('close')">
		<div v-if="fact" class="graph-details">
			<template v-if="'name' in fact">
				<h3 class="fact-title"><span>{{ entityLabel(fact, settings.settings?.personas) }}</span><FactRetentionStatus :retained="fact.retained" :retained-by-relation="fact.retained_by_relation" /></h3>
				<p>别名：{{ fact.aliases.join('、') || '无' }}</p>
				<section class="related-relations" aria-label="关联关系">
					<div class="relations-heading">
						<h4>关联关系 · {{ relations.page.total }}</h4>
						<el-button size="small" type="primary" :disabled="busy || fact.status !== 'confirmed'" @click="$emit('addRelation', fact)">添加关系</el-button>
					</div>
					<p v-if="relations.loading" class="muted">正在加载关联关系…</p>
					<p v-else-if="relations.error" class="error" role="alert">
						{{ relations.error }}
						<el-button text @click="loadRelations()">重试</el-button>
					</p>
					<p v-else-if="!relations.page.total" class="muted">暂无关联关系。</p>
					<article v-for="item in relations.page.items" :key="item.id" class="relation-item">
						<button class="relation-link" @click="$emit('selectRelation', item)">{{ item.subject_entity ? entityLabel(item.subject_entity, settings.settings?.personas) : item.subject }} → {{ item.predicate }} → {{ item.object_entity ? entityLabel(item.object_entity, settings.settings?.personas) : item.object }}</button>
						<FactRetentionStatus :retained="item.retained" />
						<el-tag size="small">{{ labels[item.status] }}</el-tag>
						<p v-if="item.note" class="muted">{{ item.note }}</p>
					</article>
					<CognitionPagination v-if="relations.page.total > 0" :page="relations.page.page" :page-size="relations.page.page_size" :total="relations.page.total" :disabled="relations.loading || busy" :jump="false" label="实体关联关系分页" @change="loadRelations($event)" />
				</section>
			</template>
			<template v-else>
				<h3 class="fact-title"><span>{{ fact.subject_entity ? entityLabel(fact.subject_entity, settings.settings?.personas) : fact.subject }} → {{ fact.predicate }} → {{ fact.object_entity ? entityLabel(fact.object_entity, settings.settings?.personas) : fact.object }}</span><FactRetentionStatus :retained="fact.retained" /></h3>
				<p>{{ fact.note || '暂无关系说明' }}</p>
				<p>有效时间：{{ fact.valid_from || '不限' }} — {{ fact.valid_until || '不限' }}</p>
			</template>
			<EvidenceDetails :key="`evidence:${fact.id}`" :sources="fact.sources" sticky />
			<ChangeHistory :key="`history:${fact.id}`" :history="fact.history" sticky />
			<p v-if="error" class="error" role="alert">{{ error }}</p>
		</div>
		<template #footer>
			<div v-if="fact" class="graph-detail-actions management-drawer-footer" aria-label="图谱详情操作">
				<el-button size="small" type="primary" :disabled="busy" @click="$emit('edit', fact)">编辑{{ 'name' in fact ? '实体' : '关系' }}</el-button>
				<el-button v-if="'name' in fact && fact.status === 'confirmed'" size="small" :disabled="busy" @click="$emit('merge', fact)">合并</el-button>
				<GraphRetentionControl :retained="fact.retained" :eligible="fact.status === 'confirmed'" :disabled="busy" @change="$emit('retentionChange', fact)" />
				<el-button size="small" :disabled="busy" @click="$emit('importanceChange', fact)">{{ fact.quality?.pinned ? '取消重要标记' : '标为重要' }}</el-button>
				<el-button size="small" type="danger" plain :disabled="busy" @click="$emit('remove', fact)">删除{{ 'name' in fact ? '实体' : '关系' }}</el-button>
				<el-button size="small" @click="$emit('close')">关闭</el-button>
			</div>
		</template>
	</el-drawer>
</template>
<style scoped lang="scss">
:global(.fact-drawer .drawer-body) {
	padding-top: 0;
}
.graph-detail-actions {
	display: flex;
	flex-wrap: wrap;
	align-items: center;
	gap: 8px;
	border-top: 1px solid var(--line);
	padding-top: 12px;
	.el-button {
		margin: 0;
	}
}
.graph-details {
	.fact-title { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
	overflow-wrap: anywhere;
	p {
		white-space: pre-wrap;
	}
	.relations-heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		h4 {
			margin: 0;
		}
	}
	.related-relations {
		margin: 20px 0;
	}
	.relation-item {
		padding: 8px 0;
		border-bottom: 1px solid var(--line);
		.el-tag {
			margin-left: 8px;
		}
		p {
			margin: 4px 0;
		}
	}
	.relation-link {
		border: 0;
		padding: 0;
		background: transparent;
		color: var(--el-color-primary);
		text-align: left;
		cursor: pointer;
	}
}
</style>
