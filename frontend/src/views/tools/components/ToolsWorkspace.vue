<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { openDataFolder } from '@/api/desktop/shell'
import { ElMessageBox } from 'element-plus'
import { listTools, saveCandidate, setToolAccess, setToolEnabled } from '@/api/tools'
import { getAutomaticCapability, saveAutomaticCapability } from '@/api/settings/automatic'
import type { Tool, ToolAccess, ToolDraft } from '@/types/tools'
import ToolEditor from '@/views/tools/components/ToolEditor.vue'
import ToolList from '@/views/tools/components/ToolList.vue'
import WorkspaceRules from './WorkspaceRules.vue'
import { webClient } from '@/api/desktop/browser'
import { useAccountStore } from '@/stores/account'
const account = useAccountStore()
/** Report draft and operation state to the settings container. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
const editor = ref<InstanceType<typeof ToolEditor> | null>(null)
/** Tool page data and operation feedback. */
interface ToolsPageState {
	tools: Tool[]
	loading: boolean
	saving: boolean
	error: string
	result: string
	autoMatch: boolean | null
}
const state = reactive<ToolsPageState>({ tools: [], loading: false, saving: false, error: '', result: '', autoMatch: null })
watch(
	computed(() => state.loading || state.saving),
	(value) => emit('busy', value),
	{ immediate: true }
)
/** Reload candidate metadata from disk. */
async function load(): Promise<void> {
	state.loading = true
	state.error = ''
	try {
		const [tools, matching] = await Promise.all([listTools(), getAutomaticCapability('tools')])
		state.tools = tools
		state.autoMatch = matching.enabled
	} catch (error) {
		state.error = String(error)
	} finally {
		state.loading = false
	}
}
/** Save the automatic tool selection mode. */
async function setAutomatic(enabled: boolean): Promise<void> {
	state.saving = true
	state.error = ''
	try {
		state.autoMatch = (await saveAutomaticCapability({ capability: 'tools', enabled })).enabled
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Save a syntax-checked candidate without activating it. */
async function save(draft: ToolDraft): Promise<void> {
	state.saving = true
	state.error = ''
	state.result = ''
	try {
		state.result = (await saveCandidate({ draft })).message
		editor.value?.markSaved()
		await load()
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Ask for explicit trust before allowing a local script to execute on this computer. */
async function toggle(tool: Tool): Promise<void> {
	if (!tool.enabled && (tool.risk === 'high' || !tool.builtin && tool.kind !== 'workflow')) {
		try {
			await ElMessageBox.confirm(tool.builtin ? '此工具能够删除工作目录中的文件或执行本地 Python 脚本。仅在需要时启用，执行 Python 的审计限制不等于完整安全沙箱。' : '请先在数据目录中审查该工具源码。启用后脚本可访问当前用户的文件和网络；独立进程不提供安全沙箱。确认信任该脚本后再启用。', `启用 ${tool.name}`, { confirmButtonText: '确认启用', cancelButtonText: '取消', type: 'warning' })
		} catch {
			return
		}
	}
	state.saving = true
	state.error = ''
	try {
		await setToolEnabled({ name: tool.name, enabled: !tool.enabled })
		await load()
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Save a permission change independently of tool activation. */
async function changeAccess(tool: Tool, access: ToolAccess): Promise<void> {
	if (state.saving || tool.access === access) return
	state.saving = true
	state.error = ''
	try {
		await setToolAccess({ name: tool.name, access })
		await load()
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Open local source storage for candidate review and customization. */
async function openFolder(): Promise<void> {
	try {
		await openDataFolder()
	} catch (error) {
		state.error = String(error)
	}
}
onMounted(load)
</script>
<template>
	<div class="page">
		<h1 class="settings-module-title">工具</h1>
		<p class="intro settings-module-description">通用联网能力与可复用的任务流程。</p>
		<div class="matching-toolbar">
			<el-switch :model-value="state.autoMatch ?? false" :disabled="state.autoMatch === null || state.saving || state.loading"
				active-text="自动匹配工具" aria-label="自动匹配工具" aria-describedby="tool-matching-help" @change="setAutomatic($event === true)" />
			<div class="matching-toolbar-actions">
				<el-button :loading="state.loading" :disabled="state.saving" @click="load">刷新工具</el-button>
				<el-button @click="openFolder">打开数据目录</el-button>
			</div>
		</div>
		<p id="tool-matching-help" class="muted">关闭自动匹配后，本轮只提供手动选中的工具。通用设置中的工具调用开关仍需开启。</p>
		<p class="muted">通用搜索与网页读取在“联网搜索”中配置。内置文档、表格和图表工具可按需停用；文件默认保存到数据目录的 workspaces 文件夹。删除文件和执行 Python 默认关闭。模型生成的 Python 仍保存为禁用候选，需审查后启用。</p>
		<p v-if="state.error" class="error">{{ state.error }}</p>
		<p v-if="state.result" role="status">{{ state.result }}</p>
		<WorkspaceRules v-if="!webClient && account.state.account?.admin" />
		<ToolList :tools="state.tools" :disabled="state.saving || state.loading" @toggle="toggle" @access="changeAccess" />
		<ToolEditor ref="editor" :saving="state.saving" @save="save" @dirty="emit('dirty', $event)" />
	</div>
</template>
<style scoped lang="scss">
@use '@/views/settings/styles/matchingToolbar';
</style>
