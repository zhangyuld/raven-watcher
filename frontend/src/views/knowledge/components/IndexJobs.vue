<script setup lang="ts">
import type { KnowledgeJob } from '@/types/knowledge'
/** Durable progress belongs to the collection, independent of page navigation. */
defineProps<{ jobs: KnowledgeJob[]; busy: boolean }>()
/** Request task transitions; the server decides whether each transition is valid. */
defineEmits<{ cancel: [id: string]; retry: [id: string]; dismiss: [id: string]; refresh: [] }>()
const labels: Record<KnowledgeJob['status'], string> = { pending: '等待中', running: '建立索引', completed: '完成', failed: '失败', cancelled: '已取消', interrupted: '上次运行中断' }
</script>
<template>
	<section class="index-jobs">
		<div class="heading">
			<h2>索引任务</h2>
			<el-button text :disabled="busy" @click="$emit('refresh')">刷新</el-button>
		</div>
		<p class="muted">展示运行中的任务及最近 24 小时结束的记录。移除记录不影响资料和索引。</p>
		<p v-if="!jobs.length" class="muted">最近 24 小时暂无任务记录。</p>
		<div v-for="job in jobs" :key="job.id" class="job">
			<div class="summary">
				<strong :title="job.name">{{ job.name }}</strong>
				<span>{{ labels[job.status] }} · {{ job.progress }}%</span>
				<span class="muted job-time">{{ new Date(job.created_at).toLocaleString() }}</span>
			</div>
			<el-progress v-if="job.status === 'running' || job.status === 'pending'" :percentage="job.progress" :show-text="false" class="job-progress" />
			<span v-if="job.error" class="error job-error" :title="job.error">{{ job.error }}</span>
			<div class="job-actions">
			<el-button v-if="job.status === 'running' || job.status === 'pending'" text :disabled="busy" @click="$emit('cancel', job.id)">取消</el-button>
			<el-button v-if="['failed', 'cancelled', 'interrupted'].includes(job.status)" text type="primary" :disabled="busy" @click="$emit('retry', job.id)">重试</el-button>
			<el-button v-if="!['pending', 'running'].includes(job.status)" text size="small" :disabled="busy" @click="$emit('dismiss', job.id)">移除记录</el-button>
			</div>
		</div>
	</section>
</template>
<style scoped lang="scss">
.index-jobs {
	margin-top: 28px;
	.heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
	}
	.job {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 8px 0;
		min-width: 0;
		border-bottom: 1px solid var(--line);
		.summary {
			display: flex;
			flex: 1;
			min-width: 0;
			flex-wrap: nowrap;
			gap: 8px;
			font-size: 12px;
			strong { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
			span { flex-shrink: 0; white-space: nowrap; }
		}
		.job-actions { display: flex; flex-shrink: 0; margin-left: auto; gap: 4px; .el-button { margin: 0; height: 24px; padding: 4px 6px; font-size: 12px; } }
		.job-progress { width: 56px; flex-shrink: 0; }
		.error { max-width: 24%; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
			font-size: 12px;
			line-height: 1.7;
		}
	}
}
</style>
