<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { openDataFolder } from '@/api/desktop/shell'
import { listSkills, setSkillEnabled } from '@/api/skills'
import { getAutomaticCapability, saveAutomaticCapability } from '@/api/settings/automatic'
import type { Skill } from '@/types/skills'
/** Report immediate-save operations to the settings navigation guard. */
const emit = defineEmits<{ busy: [value: boolean] }>()
/** Skill page discovery and activation state. */
interface SkillsPageState {
	skills: Skill[]
	loading: boolean
	saving: boolean
	error: string
	autoMatch: boolean | null
}
const state = reactive<SkillsPageState>({ skills: [], loading: false, saving: false, error: '', autoMatch: null })
const expandedId = ref<Skill['id'] | null>(null)
/** Expand only when the single-line description hides content. */
function toggleDetails(skill: Skill, event: MouseEvent): void {
	if (expandedId.value === skill.id) {
		expandedId.value = null
		return
	}
	const row = event.currentTarget as HTMLElement
	const description = row.querySelector<HTMLElement>('.skill-description')
	const truncated = !!description && description.scrollWidth > description.clientWidth
	if (truncated || /[\r\n]/.test(skill.description.trim())) expandedId.value = skill.id
}
watch(
	computed(() => state.loading || state.saving),
	(value) => emit('busy', value),
	{ immediate: true }
)
/** Refresh skill metadata after adding local SKILL.md resources. */
async function load(): Promise<void> {
	state.loading = true
	state.error = ''
	try {
		const [skills, matching] = await Promise.all([listSkills(), getAutomaticCapability('skills')])
		state.skills = skills
		state.autoMatch = matching.enabled
	} catch (error) {
		state.error = String(error)
	} finally {
		state.loading = false
	}
}
/** Save the automatic skill selection mode. */
async function setAutomatic(enabled: boolean): Promise<void> {
	state.saving = true
	state.error = ''
	try {
		state.autoMatch = (await saveAutomaticCapability({ capability: 'skills', enabled })).enabled
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Persist skill activation without affecting an already running task. */
async function toggle(skill: Skill): Promise<void> {
	state.saving = true
	try {
		await setSkillEnabled({ id: skill.id, enabled: !skill.enabled })
		await load()
	} catch (error) {
		state.error = String(error)
	} finally {
		state.saving = false
	}
}
/** Open the user data directory where custom skills are installed. */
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
		<h1 class="settings-module-title">技能</h1>
		<p class="intro settings-module-description">用任务方法和参考资源塑造助手的工作方式。</p>
		<div class="matching-toolbar">
			<el-switch :model-value="state.autoMatch ?? false" :disabled="state.autoMatch === null || state.saving || state.loading"
				active-text="自动匹配技能" aria-label="自动匹配技能" aria-describedby="skill-matching-help" @change="setAutomatic($event === true)" />
			<div class="matching-toolbar-actions">
				<el-button :loading="state.loading" :disabled="state.saving" @click="load">刷新技能</el-button>
				<el-button @click="openFolder">打开数据目录</el-button>
			</div>
		</div>
		<p id="skill-matching-help" class="muted">开启自动匹配后，未手动选技能时，本轮最多自动加载两个已启用的技能。</p>
		<p class="muted">将技能放入数据目录的 skills/技能名/SKILL.md。在对话输入区手动选择本次需要的技能。首期加载 SKILL.md 正文；关联参考和脚本的自动读取后续接入。</p>
		<p v-if="state.error" class="error">{{ state.error }}</p>
		<section v-for="skill in state.skills" :key="skill.id" class="panel skill-row" @click="toggleDetails(skill, $event)">
			<h2>
				<button type="button" class="details-trigger" :aria-expanded="expandedId === skill.id"
					:aria-controls="`skill-details-${skill.id}`">
					<span>{{ skill.name }}</span>
				</button>
			</h2>
			<el-button :disabled="state.saving || state.loading" @click.stop="toggle(skill)">{{ skill.enabled ? '停用' : '启用' }}</el-button>
			<p :id="`skill-details-${skill.id}`" class="muted skill-description" :class="{ 'is-expanded': expandedId === skill.id }">{{ skill.description }}</p>
		</section>
		<p v-if="!state.skills.length && !state.loading" class="muted">暂无技能，添加后点击刷新。</p>
	</div>
</template>
<style scoped lang="scss">
@use '@/views/settings/styles/matchingToolbar';

.skill-row {
	display: grid;
	grid-template-columns: minmax(0, 1fr) auto;
	align-items: center;
	gap: 4px 12px;
	padding: 10px 0;
	margin: 0;
	border: 0;
	border-bottom: 1px solid var(--line);
	border-radius: 0;
	h2 { margin: 0; font-size: 14px; }
	p {
		grid-column: 1 / -1;
		max-inline-size: 80%;
		margin: 0;
		font-size: 12px;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		&:not(.is-expanded) { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
	}
	.details-trigger {
		display: inline-flex;
		align-items: center;
		max-width: 100%;
		padding: 2px 0;
		border: 0;
		background: transparent;
		color: inherit;
		font: inherit;
		cursor: pointer;
		span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
		&:hover { color: var(--el-color-primary); }
	}
}
</style>
