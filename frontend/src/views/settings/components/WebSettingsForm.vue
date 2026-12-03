<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useSettingsStore } from '@/stores/settings'
import { saveWebSettings, testWebSettings } from '@/api/settings/web'
import type { WebEditorState } from '@/types/settings'
/** Local draft and operation state reported to the independent search settings tab. */
const emit = defineEmits<{ dirty: [value: boolean]; busy: [value: boolean] }>()
const preferences = useSettingsStore()
const baseline = ref('')
const state = reactive<WebEditorState>({ draft: null, loading: true, saving: false, testing: false, error: '', result: '' })
const busy = computed(() => state.loading || state.saving || state.testing)
const dirty = computed(() => !!state.draft && JSON.stringify(state.draft) !== baseline.value)
watch(() => state.saving || state.testing, (value) => emit('busy', value), { immediate: true })
watch(dirty, (value) => emit('dirty', value), { immediate: true })
/** Restore non-secret settings; keep key availability separate from the editable draft. */
async function load(): Promise<void> {
	state.loading = true
	state.error = ''
	try {
		if (!preferences.settings) await preferences.load()
		state.draft = preferences.settings ? { ...preferences.settings.web } : null
		baseline.value = JSON.stringify(state.draft)
	} catch (error) {
		state.error = String(error)
	} finally {
		state.loading = false
	}
}
/** Save or test the same draft while preventing concurrent edits and requests. */
async function submit(test: boolean): Promise<void> {
	if (!state.draft || busy.value) return
	state.testing = test
	state.saving = !test
	state.error = ''
	state.result = ''
	try {
		const params = { settings: { ...state.draft } }
		if (test) state.result = (await testWebSettings(params)).message
		else {
			preferences.settings = await saveWebSettings(params)
			baseline.value = JSON.stringify(state.draft)
			state.result = '联网设置已保存，后续任务将使用此配置。请同时在通用设置中启用工具调用。'
		}
	} catch (error) {
		state.error = String(error)
	} finally {
		state.testing = false
		state.saving = false
	}
}
onMounted(load)
</script>

<template>
	<section class="web-settings" aria-label="联网搜索">
		<h2 class="settings-module-title">联网搜索</h2>
		<p class="muted settings-module-description">天气、新闻和资料查询共用 DDGS、百度与 Bing，无需搜索密钥。搜索摘要可由模型继续读取来源核验。</p>
		<p v-if="state.loading" class="muted">正在读取联网配置…</p>
		<el-form v-if="state.draft" class="web-fields" label-position="top" :disabled="busy">
			<el-form-item label="启用联网"><el-switch v-model="state.draft!.enabled" /></el-form-item>
			<el-form-item label="首选搜索引擎">
				<el-select v-model="state.draft!.engine" aria-label="首选搜索引擎">
					<el-option label="自动（DDGS → 百度 → Bing）" value="auto" />
					<el-option label="DDGS" value="ddgs" />
					<el-option label="百度" value="baidu" />
					<el-option label="Bing" value="bing" />
				</el-select>
			</el-form-item>
			<el-form-item label="失败后切换引擎"><el-switch v-model="state.draft!.fallback" :disabled="state.draft!.engine === 'auto'" /></el-form-item>
			<el-form-item label="DDGS 检索后端">
				<el-select v-model="state.draft!.ddgs_backend" aria-label="DDGS 检索后端"><el-option v-for="item in ['auto', 'bing', 'duckduckgo', 'brave']" :key="item" :label="item" :value="item" /></el-select>
			</el-form-item>
			<el-form-item label="检索地区"><el-input v-model="state.draft!.region" aria-label="检索地区" placeholder="cn-zh" /></el-form-item>
			<p class="muted">自动模式按顺序尝试，获得结果后结束。遇到超时、限流或页面无法解析时，会在当前对话消息内说明实际情况。</p>
			<div class="limits">
				<el-form-item label="请求超时（秒）"><el-input-number v-model="state.draft!.timeout" :min="5" :max="90" /></el-form-item>
				<el-form-item label="每次最多结果"><el-input-number v-model="state.draft!.max_results" :min="1" :max="10" /></el-form-item>
			</div>
		</el-form>
		<p v-if="state.error" class="error">{{ state.error }}</p>
		<p v-if="state.result" role="status">{{ state.result }}</p>
		<div v-if="state.draft" class="actions">
			<el-button type="primary" :disabled="busy" :loading="state.saving" @click="submit(false)">保存联网设置</el-button>
			<el-button :disabled="busy" :loading="state.testing" @click="submit(true)">测试搜索连接</el-button>
		</div>
		<el-button v-else-if="!state.loading" @click="load">重新加载联网配置</el-button>
	</section>
</template>

<style scoped lang="scss">
@use '../styles/inlineForm' as form;
.web-fields { @include form.inline-form(144px); }
.web-settings {
	.limits {
		display: block;
	}
	.el-select {
		width: min(400px, 100%);
	}
    :deep(.el-form-item__content > .el-input) { max-width: 400px; }
}
@media (max-width: 767px) { .web-settings .el-select { width: 100%; } }
</style>
