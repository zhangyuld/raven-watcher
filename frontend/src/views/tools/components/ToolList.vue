<script setup lang="ts">
import { ref } from 'vue'
import type { Tool, ToolAccess } from '@/types/tools'
/** Registered capabilities and update lock. */
defineProps<{ tools: Tool[]; disabled: boolean }>()
/** User activation request, confirmed by the feature container. */
defineEmits<{ toggle: [tool: Tool]; access: [tool: Tool, value: ToolAccess] }>()
const expandedName = ref<Tool['name'] | null>(null)
/** Expand only if the collapsed row hides description text or metadata. */
function toggleDetails(tool: Tool, event: MouseEvent): void {
	if (expandedName.value === tool.name) {
		expandedName.value = null
		return
	}
	const row = event.currentTarget as HTMLElement
	const description = row.querySelector<HTMLElement>('.tool-description')
	const truncated = !!description && description.scrollWidth > description.clientWidth
	const hasMetadata = (!tool.builtin && !!tool.version) || !!tool.validation || (tool.access === 'admin' && !tool.shareable)
	if (truncated || /[\r\n]/.test(tool.description.trim()) || hasMetadata) expandedName.value = tool.name
}
</script>
<template>
	<section class="panel">
		<h2>可复用工具</h2>
		<div v-for="tool in tools" :key="tool.name" class="tool" @click="toggleDetails(tool, $event)">
			<div class="tool-heading">
				<button type="button" class="details-trigger" :aria-expanded="expandedName === tool.name"
					:aria-controls="`tool-details-${tool.name}`">
					<span>{{ tool.display_name || tool.name }}</span>
				</button>
				<el-tag v-if="tool.builtin" size="small" type="info" effect="plain">内置</el-tag>
				<el-tag size="small" :type="tool.enabled ? 'primary' : 'info'" effect="plain">{{ tool.enabled ? '已启用' : '未启用' }}</el-tag>
			</div>
			<div class="tool-controls" @click.stop>
				<el-select v-if="tool.access_editable" class="tool-access" size="small"
					:model-value="tool.access" :aria-label="`${tool.name} 的使用权限`" :disabled="disabled" @change="$emit('access', tool, $event)">
					<el-option label="仅管理员" value="admin" />
					<el-option label="全用户" value="all" :disabled="!tool.shareable" />
				</el-select>
				<el-tag v-else-if="tool.access" size="small" effect="plain">{{ tool.access === 'all' ? '全用户' : '仅管理员' }}</el-tag>
				<el-button v-if="!tool.builtin || tool.configurable" class="tool-toggle" size="small" :disabled="disabled" @click="$emit('toggle', tool)">{{ tool.enabled ? '停用' : tool.kind === 'workflow' ? '启用流程' : tool.risk === 'high' ? '确认后启用' : tool.builtin ? '启用' : '审查后启用' }}</el-button>
			</div>
			<div :id="`tool-details-${tool.name}`" class="tool-details" :class="{ 'is-expanded': expandedName === tool.name }">
				<p class="muted tool-description">{{ tool.description }}</p>
				<template v-if="expandedName === tool.name">
					<small v-if="!tool.builtin || tool.validation" class="muted">
						{{ tool.kind === 'workflow' ? `受控流程 · ${tool.version}` : tool.builtin ? '' : tool.version }}
						<template v-if="tool.validation">· 已通过 {{ tool.validation.steps }} 步试运行 · {{ tool.validation.tested_at }}</template>
					</small>
					<p v-if="tool.access === 'admin' && !tool.shareable" class="muted">本机脚本仅限主机本地管理员使用。</p>
				</template>
			</div>
		</div>
		<p v-if="!tools.length" class="muted">暂无工具。</p>
	</section>
</template>
<style scoped lang="scss">
.tool {
	display: grid;
	grid-template-columns: minmax(0, 1fr) auto;
	align-items: center;
	gap: 4px 12px;
	padding: 8px 0;
	border-bottom: 1px solid var(--line);
	.tool-heading { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
	.details-trigger {
		display: inline-flex;
		align-items: center;
		min-width: 0;
		padding: 2px 0;
		border: 0;
		background: transparent;
		color: inherit;
		font: inherit;
		font-weight: 600;
		cursor: pointer;
		span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
		&:hover { color: var(--el-color-primary); }
	}
	.tool-toggle { flex-shrink: 0; margin-left: auto; }
	.tool-controls { display: flex; align-items: center; gap: 8px; }
	.tool-access { width: 106px; }
	.tool-details {
		grid-column: 1 / -1;
		max-inline-size: 80%;
		overflow-wrap: anywhere;
		p { margin: 0 0 4px; font-size: 12px; white-space: pre-wrap; }
		&:not(.is-expanded) p { margin: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
		small + p { margin-top: 4px; }
	}
	&:last-child {
		border-bottom: 0;
	}
}
</style>
