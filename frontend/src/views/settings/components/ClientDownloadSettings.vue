<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { copyText } from '@/api/desktop/shell'
import { changeClientRelease, chooseClientInstaller, readClientCatalog, saveClientDownloadOrigin, saveClientRelease } from '@/api/settings/clientDownloads'
import type { ClientCatalog, ClientPlatform, ClientRelease, ClientReleaseInput, ClientReleaseOperation } from '@/types/clientDownloads'

/** Installer staging protects settings navigation while native IO is in progress. */
const emit = defineEmits<{ busy: [value: boolean] }>()
/** Editing a draft continues to show the current public snapshot until publication. */
interface ReleaseEditor { value: ClientReleaseInput; filename: string }
const catalog = ref<ClientCatalog>({ origin: '', releases: [] })
const origin = ref('')
const editor = ref<ReleaseEditor | null>(null)
const busy = ref(false)
const issue = ref('')
const editorIssue = ref('')
const status = ref('')
const maxSortOrder = Number.MAX_SAFE_INTEGER
const valid = computed(() => {
	const item = editor.value
	return !!(item?.value.title.trim() && item.value.platform &&
		item.value.sortOrder != null && Number.isSafeInteger(item.value.sortOrder) && item.value.sortOrder >= 0 &&
		(item.value.visibility === 'showcase' || item.filename))
})
const labels: Record<ClientPlatform, string> = { 'windows-host': 'Windows 主程序', 'windows-remote': 'Windows 远程桌面', android: 'Android' }
watch(busy, value => emit('busy', value))

/** Restore local catalog metadata and the saved URL prefix. */
async function load(): Promise<void> {
	busy.value = true
	issue.value = ''
	try {
		catalog.value = await readClientCatalog()
		origin.value = catalog.value.origin
	} catch (error) { issue.value = String(error) }
	finally { busy.value = false }
}
onMounted(load)

/** Initialize a new draft or edit a copy without changing the published metadata. */
function edit(release?: ClientRelease): void {
	editorIssue.value = ''
	const draft = release?.draft
	const defaultOrder = release ? catalog.value.releases.indexOf(release) + 1 : catalog.value.releases.length + 1
	editor.value = {
		value: { id: release?.id, title: draft?.title ?? '', version: draft?.version ?? '', platform: draft?.platform ?? '',
			notes: draft?.notes ?? '', visibility: draft?.visibility ?? 'download', sortOrder: draft?.sortOrder ?? defaultOrder },
		filename: draft?.artifact?.name ?? '',
	}
}
/** Store the opaque selection returned by the main process. */
async function choose(): Promise<void> {
	if (!editor.value) return
	busy.value = true
	try {
		const selected = await chooseClientInstaller()
		if (selected) {
			editor.value.filename = selected.name
			editor.value.value.fileToken = selected.token
		}
	} catch (error) { editorIssue.value = String(error) }
	finally { busy.value = false }
}
/** Copy and hash the native file before committing the draft. */
async function save(): Promise<void> {
	if (!editor.value || !valid.value || busy.value) return
	busy.value = true
	editorIssue.value = ''
	try {
		catalog.value = await saveClientRelease({ ...editor.value.value })
		editor.value = null
		status.value = '发布草稿已保存。'
	} catch (error) { editorIssue.value = String(error) }
	finally { busy.value = false }
}
/** Apply explicit publication, withdrawal or deletion. */
async function change(release: ClientRelease, operation: ClientReleaseOperation): Promise<void> {
	if (operation === 'remove') {
		try {
			await ElMessageBox.confirm('删除后，下载页将移除该条目，已分享的直链也会失效。', '删除发布条目？',
				{ type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
		} catch { return }
	}
	busy.value = true
	issue.value = ''
	try {
		catalog.value = await changeClientRelease({ id: release.id, operation })
		status.value = { publish: '已发布到下载页。', unpublish: '已下架。', remove: '已删除发布条目。' }[operation]
	} catch (error) { issue.value = String(error) }
	finally { busy.value = false }
}
/** Save the administrator-provided public address used for copied links. */
async function saveOrigin(): Promise<void> {
	busy.value = true
	issue.value = ''
	try {
		catalog.value = await saveClientDownloadOrigin(origin.value)
		origin.value = catalog.value.origin
		status.value = '下载站点地址已保存。'
	} catch (error) { issue.value = String(error) }
	finally { busy.value = false }
}
/** Copy a link to the exact published artifact revision. */
async function copy(release: ClientRelease): Promise<void> {
	const artifact = release.published?.artifact
	if (!catalog.value.origin || !artifact || release.published?.visibility === 'showcase') return
	try {
		await copyText(`${catalog.value.origin}/downloads/files/${release.id}/${artifact.id}`)
		status.value = '已复制下载直链。'
	} catch (error) { issue.value = String(error) }
}
</script>

<template>
	<section aria-label="发布">
		<div class="release-heading">
			<h2 class="settings-module-title is-inline">发布</h2>
			<el-button size="small" plain type="primary" :disabled="busy" @click="edit()">新增发布</el-button>
		</div>
		<p class="muted">条目发布后会显示在客户端下载页。可选择开放下载或仅展示。</p>
		<div class="origin-row">
			<el-input v-model="origin" :disabled="busy" aria-label="下载站点地址" placeholder="https://你的域名" />
			<el-button :disabled="busy || origin === catalog.origin" @click="saveOrigin">保存下载地址</el-button>
		</div>
		<p v-if="issue" class="error" role="alert">{{ issue }}</p>
		<p v-if="status" class="muted" role="status">{{ status }}</p>
		<p v-if="!busy && !catalog.releases.length" class="muted">暂无发布条目。</p>
		<ul v-else class="release-list">
			<li v-for="(release, index) in catalog.releases" :key="release.id">
				<div class="release-summary">
					<strong>{{ release.draft.title }}</strong>
					<span class="muted">
						{{ labels[release.draft.platform] }}<template v-if="release.draft.version"> · {{ release.draft.version }}</template>
						· 排序 {{ release.draft.sortOrder ?? index + 1 }}
						<template v-if="release.draft.visibility === 'showcase'"> · 仅展示</template>
						<template v-if="release.draft.artifact"> · {{ release.draft.artifact.name }}</template>
					</span>
					<small class="muted">{{ release.published ? (release.published.visibility === 'showcase' ? '已发布 · 仅展示' : '已发布 · 开放下载') : '未发布' }}</small>
				</div>
				<div class="release-actions">
					<el-button text size="small" :disabled="busy" @click="edit(release)">编辑</el-button>
					<el-button text type="primary" size="small" :disabled="busy" @click="change(release, 'publish')">{{ release.published ? '更新发布' : '发布' }}</el-button>
					<el-button v-if="release.published?.artifact && release.published.visibility !== 'showcase'" text size="small" :disabled="busy || !catalog.origin" @click="copy(release)">复制直链</el-button>
					<el-button v-if="release.published" text size="small" :disabled="busy" @click="change(release, 'unpublish')">下架</el-button>
					<el-button text type="danger" size="small" :disabled="busy" @click="change(release, 'remove')">删除</el-button>
				</div>
			</li>
		</ul>
		<el-dialog :model-value="!!editor" :title="editor?.value.id ? '编辑发布' : '新增发布'" width="min(560px, 92vw)"
			append-to-body :show-close="!busy" :close-on-click-modal="!busy" :close-on-press-escape="!busy" @update:model-value="!$event && (editor = null)">
			<el-form v-if="editor" label-position="top" :disabled="busy" @submit.prevent="save">
				<el-form-item label="显示名称"><el-input v-model="editor.value.title" maxlength="80" /></el-form-item>
				<el-form-item label="版本（选填）"><el-input v-model="editor.value.version" maxlength="32" /></el-form-item>
				<el-form-item label="排序">
					<el-input-number v-model="editor.value.sortOrder" :min="0" :max="maxSortOrder" :step="1" step-strictly aria-label="排序" />
					<span class="sort-hint muted">数字越小越靠前</span>
				</el-form-item>
				<el-form-item label="适用平台">
					<el-select v-model="editor.value.platform" placeholder="请选择平台" aria-label="适用平台">
						<el-option v-for="(label, platform) in labels" :key="platform" :label="label" :value="platform" />
					</el-select>
				</el-form-item>
				<el-form-item label="发布方式">
					<el-radio-group v-model="editor.value.visibility">
						<el-radio value="download">开放下载</el-radio>
						<el-radio value="showcase">仅展示</el-radio>
					</el-radio-group>
				</el-form-item>
				<el-form-item :label="editor.value.visibility === 'showcase' ? '功能介绍' : '更新说明'"><el-input v-model="editor.value.notes" type="textarea" :rows="3" maxlength="2000" /></el-form-item>
				<el-form-item :label="editor.value.visibility === 'showcase' ? '安装文件（选填，后台留存）' : '安装文件'">
					<el-button @click="choose">{{ editor.filename ? '替换文件' : '选择安装包' }}</el-button>
					<span class="selected-filename">{{ editor.filename }}</span>
				</el-form-item>
				<p v-if="editorIssue" class="error" role="alert">{{ editorIssue }}</p>
			</el-form>
			<template #footer>
				<el-button :disabled="busy" @click="editor = null">取消</el-button>
				<el-button type="primary" :loading="busy" :disabled="!valid" @click="save">保存草稿</el-button>
			</template>
		</el-dialog>
	</section>
</template>

<style scoped lang="scss">
.release-heading, .origin-row, .release-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.release-heading { .el-button { margin-inline-start: auto; } }
.origin-row { margin-block: 12px; .el-input { width: min(100%, 360px); } }
.release-list {
	list-style: none;
	margin: 12px 0 0;
	padding: 0;
	li {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 8px 16px;
		flex-wrap: wrap;
		padding: 10px 0;
		border-top: 1px solid var(--line);
	}
	.release-summary { display: grid; min-width: 0; gap: 2px; overflow-wrap: anywhere; }
	.el-button { margin: 0; }
}
.selected-filename { margin-inline-start: 8px; overflow-wrap: anywhere; }
.sort-hint { margin-inline-start: 8px; }
</style>
