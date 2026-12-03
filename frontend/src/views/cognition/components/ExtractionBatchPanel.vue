<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import ExtractionDiagnostic from './ExtractionDiagnostic.vue'
import { listBatchConversations, listExtractionBatches, startExtractionBatch, stopExtractionBatch } from '@/api/cognition'
import type { ExtractionBatch, ExtractionJob } from '@/types/cognition'
/** Batch controls operate on historical scope rather than the last 100 source choices. */
const props = defineProps<{ mode: 'memory' | 'graph'; jobs: ExtractionJob[] }>()
/** Refresh visible extraction jobs after queue progress changes. */
const emit = defineEmits<{ changed: []; cancel: [id: string]; retry: [id: string] }>()
const conversations = ref<{ id: string; title: string; memory_enabled: boolean }[]>([])
const selected = ref<string[]>([])
const tab = ref<'recent' | 'failed'>('recent')
const page = ref(1)
const pageSize = 10
const configuring = ref(false)
const detailId = ref('')
const checked = ref<string[]>([])
const labels: Record<ExtractionJob['status'], string> = { pending: '等待', running: '提取中', completed: '完成', failed: '失败', cancelled: '已停止', interrupted: '上次中断' }
/** Place active jobs before the recent completed history. */
function isActive(job: ExtractionJob): boolean {
	return job.status === 'pending' || job.status === 'running'
}
const recent = computed(() => props.jobs.filter((job) => job.mode === props.mode).sort((a, b) => Number(isActive(b)) - Number(isActive(a)) || b.created_at.localeCompare(a.created_at)))
const failures = computed(() => {
	const seen = new Set<string>()
	return props.jobs
		.filter((job) => job.mode === props.mode)
		.sort((a, b) => b.created_at.localeCompare(a.created_at))
		.filter((job) => {
			const source = `${job.source_kind ?? ''}:${job.source_id}`
			if (!job.source_id || seen.has(source)) return false
			seen.add(source)
			return job.status === 'failed' || job.status === 'interrupted'
		})
})
const rows = computed(() => (tab.value === 'failed' ? failures.value : recent.value))
const visibleRows = computed(() => rows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const detail = computed(() => props.jobs.find((job) => job.id === detailId.value))
const selection = computed(() => visibleRows.value.filter((job) => checked.value.includes(job.id)).map((job) => job.id))
watch(tab, () => {
	page.value = 1
	checked.value = []
})
watch(page, () => {
	checked.value = []
})
watch(
	() => rows.value.length,
	(total) => {
		page.value = Math.min(page.value, Math.max(1, Math.ceil(total / pageSize)))
	}
)
const modes = ref<('memory' | 'graph')[]>([props.mode])
const force = ref(false)
const busy = ref(false)
const error = ref('')
const batches = ref<ExtractionBatch[]>([])
const active = computed(() => batches.value.find((item) => ['pending', 'running'].includes(item.status)))
let timer: ReturnType<typeof setTimeout> | undefined,
	disposed = false
/** Poll only durable status; closing the panel never restarts or repeats a queue. */
async function refresh(): Promise<void> {
	try {
		const items = await listExtractionBatches()
		if (!disposed) {
			const before = JSON.stringify(batches.value)
			batches.value = items
			if (before !== JSON.stringify(items)) emit('changed')
		}
	} catch (failure) {
		if (!disposed) error.value = String(failure)
	}
}
/** Submit an explicit selected scope or all latest failed tasks in these domains. */
async function start(retryIds: string[] = []): Promise<void> {
	if (busy.value || active.value) return
	busy.value = true
	error.value = ''
	try {
		await startExtractionBatch({ conversation_ids: retryIds.length ? [] : selected.value, modes: retryIds.length ? [props.mode] : modes.value, force: !retryIds.length && force.value, retry_failed: !!retryIds.length, job_ids: retryIds })
		await refresh()
		if (retryIds.length) checked.value = []
	} catch (failure) {
		error.value = String(failure)
	} finally {
		busy.value = false
	}
}
/** Stop the queue and its currently awaited extraction. */
async function stop(): Promise<void> {
	busy.value = true
	try {
		await stopExtractionBatch()
		await refresh()
	} catch (failure) {
		error.value = String(failure)
	} finally {
		busy.value = false
	}
}
/** Keep status polling bounded by this component's lifetime. */
async function poll(): Promise<void> {
	await refresh()
	if (!disposed) timer = setTimeout(poll, 2000)
}
onMounted(async () => {
	try {
		const items = await listBatchConversations()
		if (!disposed) conversations.value = items
	} catch (failure) {
		if (!disposed) error.value = String(failure)
	}
	if (!disposed) void poll()
})
onBeforeUnmount(() => {
	disposed = true
	clearTimeout(timer)
})
const canRetry = computed(() => tab.value === 'failed' && !detail.value && !busy.value && !active.value && selection.value.length > 0)
/** Retry only the checked tasks on the current failure page. */
function retrySelected(): void {
	if (canRetry.value) void start(selection.value)
}
/** Confirm the exact number of retryable jobs currently listed. */
async function retryAll(): Promise<void> {
	const ids = failures.value.map((job) => job.id)
	if (!ids.length || busy.value || active.value) return
	try {
		await ElMessageBox.confirm(`重新提取当前列表中的 ${ids.length} 项失败任务？`, '重试全部失败', { type: 'warning' })
	} catch {
		return
	}
	if (!busy.value && !active.value) await start(ids)
}
</script>
<template>
	<section class="extraction-batches">
		<template v-if="detail">
			<el-button text @click="detailId = ''">← 返回任务列表</el-button>
			<h3>{{ detail.title }}</h3>
			<p class="error">{{ detail.error || labels[detail.status] }}</p>
			<el-button v-if="detail.source_id" :disabled="busy || !!active" @click="emit('retry', detail.id)">重新提取</el-button>
			<ExtractionDiagnostic v-if="detail.status === 'failed'" :key="detail.id" :job-id="detail.id" auto-open @changed="emit('changed')" />
		</template>
		<template v-else>
			<el-tabs v-model="tab">
				<el-tab-pane label="最近任务" name="recent" />
				<el-tab-pane :label="`失败待重试（${failures.length}）`" name="failed" />
			</el-tabs>
			<div class="toolbar">
				<template v-if="tab === 'recent'">
					<el-button @click="configuring = !configuring">{{ configuring ? '收起提取配置' : '发起提取' }}</el-button>
					<el-button v-if="active" :disabled="busy" @click="stop">停止批量任务</el-button>
				</template>
				<template v-else>
					<el-button type="primary" :disabled="!canRetry" @click="retrySelected">重试所选</el-button>
					<el-button :disabled="!failures.length || busy || !!active" @click="retryAll">重试全部失败</el-button>
				</template>
			</div>
			<div v-if="tab === 'recent' && configuring" class="configuration">
				<slot />
				<section class="batch-form" aria-label="批量提取对话">
					<h3>批量提取对话</h3>
					<el-select v-model="selected" multiple filterable collapse-tags placeholder="选择已有对话（可多选）" :disabled="busy || !!active">
						<el-option v-for="item in conversations" :key="item.id" :value="item.id" :label="item.title" :disabled="!item.memory_enabled" />
					</el-select>
					<el-checkbox-group v-model="modes" :disabled="busy || !!active">
						<el-checkbox value="memory">长期记忆</el-checkbox>
						<el-checkbox value="graph">知识图谱</el-checkbox>
					</el-checkbox-group>
					<el-checkbox v-model="force" :disabled="busy || !!active">强制重新提取已成功来源</el-checkbox>
					<div class="batch-form-actions">
						<el-button type="primary" :disabled="busy || !!active || !selected.length || !modes.length" @click="start()">开始批量提取</el-button>
					</div>
				</section>
			</div>
			<p v-if="active" role="status">批量提取中 · {{ active.completed + active.failed + active.skipped }} / {{ active.total }}</p>
			<details v-if="tab === 'recent' && batches.length" class="batch-history">
				<summary>最近批量任务记录</summary>
				<section v-for="batch in batches.slice(0, 5)" :key="batch.id">
					<p>{{ new Date(batch.created_at).toLocaleString() }} · 成功 {{ batch.completed }} / 失败 {{ batch.failed }} / 跳过 {{ batch.skipped }}</p>
					<ul v-if="batch.errors.length">
						<li v-for="(issue, index) in batch.errors" :key="index">{{ issue.error }}</li>
					</ul>
				</section>
			</details>
			<p v-if="error" class="error" role="alert">{{ error }}</p>
			<el-checkbox-group v-model="checked" aria-label="选择当前页失败任务">
				<div v-for="job in visibleRows" :key="job.id" class="task-row">
					<el-checkbox v-if="tab === 'failed'" :value="job.id" :aria-label="job.title" />
					<div class="task-main">
						<strong :title="job.title">{{ job.title }}</strong>
						<small>{{ labels[job.status] }} · {{ new Date(job.created_at).toLocaleString() }}</small>
						<small v-if="job.error" class="error" :title="job.error">{{ job.error }}</small>
					</div>
					<el-button v-if="isActive(job)" text :disabled="busy" @click="emit('cancel', job.id)">停止</el-button>
					<el-button v-else-if="job.error || job.status === 'failed'" text @click="detailId = job.id">详情</el-button>
					<el-button v-else-if="job.source_id" text :disabled="busy || !!active" @click="emit('retry', job.id)">重新提取</el-button>
				</div>
			</el-checkbox-group>
			<el-empty v-if="!rows.length" :description="tab === 'failed' ? '暂无可重试任务' : '暂无提取任务'" :image-size="48" />
			<el-pagination v-if="rows.length > pageSize" v-model:current-page="page" :page-size="pageSize" :total="rows.length" layout="prev, pager, next" :pager-count="5" small />
		</template>
	</section>
</template>
<style scoped lang="scss">
.extraction-batches {
	.toolbar,
	.configuration {
		margin-bottom: 12px;
	}
	.toolbar {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		.el-button {
			margin: 0;
		}
	}
	.batch-form {
		margin: 24px 0;
		padding: 18px;
		border: 1px solid var(--line);
		border-radius: 8px;
		h3 {
			margin-top: 0;
		}
		.el-select {
			width: 100%;
			margin-bottom: 8px;
		}
	}
	.batch-form-actions {
		display: flex;
		justify-content: flex-start;
		margin-top: 12px;
	}
	.batch-history {
		margin: 12px 0;
		font-size: 12px;
		summary {
			cursor: pointer;
		}
		ul {
			max-height: 128px;
			overflow: auto;
		}
	}
	.task-row {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 9px 0;
		border-bottom: 1px solid var(--line);
		.el-checkbox,
		.el-button {
			flex-shrink: 0;
			margin: 0;
		}
	}
	.task-main {
		flex: 1;
		min-width: 0;
		// Element Plus checkbox groups use a zero font size to suppress inline spacing.
		font-size: 14px;
		line-height: 1.5;
		strong,
		small {
			display: block;
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}
		small {
			font-size: 12px;
			color: var(--text-muted);
		}
	}
	.el-pagination {
		margin-top: 12px;
	}
}
</style>
