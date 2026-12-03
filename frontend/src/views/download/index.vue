<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { Download, Finished, Monitor, Cellphone } from '@element-plus/icons-vue'
import { listPublishedClients } from '@/api/settings/clientDownloads'
import type { ClientPlatform, PublicClientRelease } from '@/types/clientDownloads'

const records = ref<PublicClientRelease[]>([])
const loading = ref(true)
const failed = ref(false)
const controller = new AbortController()
const labels: Record<ClientPlatform, string> = { 'windows-host': 'Windows 主程序', 'windows-remote': 'Windows 远程桌面', android: 'Android' }

/** Render a compact size label for downloaded files. */
function sizeLabel(size: number): string {
  if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`
  return `${Math.ceil(size / 1024)} KB`
}

/** Load only the published catalog exposed to unauthenticated visitors. */
async function load(): Promise<void> {
  loading.value = true
  failed.value = false
  try { records.value = await listPublishedClients(controller.signal) }
  catch { if (!controller.signal.aborted) failed.value = true }
  finally { loading.value = false }
}
onMounted(() => {
  document.title = '客户端下载 · 渡鸦'
  void load()
})
onUnmounted(() => controller.abort())
</script>

<template>
  <main class="download-page">
    <div class="download-content">
      <header>
        <a class="back-link" href="/">← 返回登录</a>
        <h1>渡鸦客户端下载</h1>
      </header>
      <p v-if="loading" role="status">正在读取发布内容…</p>
      <p v-else-if="failed" role="alert">暂时无法读取安装包列表。<button type="button" class="retry" @click="load">重试</button></p>
      <p v-else-if="!records.length" role="status">暂无已发布的客户端。</p>
      <ul v-else class="release-grid">
        <li v-for="item in records" :key="item.id" class="release-card">
          <el-icon class="release-icon" aria-hidden="true"><component :is="item.platform === 'android' ? Cellphone : Monitor" /></el-icon>
          <h2>{{ item.title }}</h2>
          <p class="release-meta">
            {{ labels[item.platform] }}<template v-if="item.version"> · {{ item.version }}</template><template v-if="item.visibility !== 'showcase' && item.size"> · {{ sizeLabel(item.size) }}</template>
          </p>
          <p v-if="item.notes" class="release-notes">{{ item.notes }}</p>
          <footer>
            <a v-if="item.visibility !== 'showcase' && item.downloadPath" class="download-button" :href="item.downloadPath" :download="item.name" :aria-label="`下载 ${item.title}`">
              <el-icon aria-hidden="true"><Download /></el-icon>下载安装包
            </a>
            <span v-else class="showcase"><el-icon aria-hidden="true"><Finished /></el-icon>仅展示</span>
            <details v-if="item.visibility !== 'showcase' && item.sha256"><summary>SHA-256 校验值</summary><code>{{ item.sha256 }}</code></details>
          </footer>
        </li>
      </ul>
    </div>
  </main>
</template>

<style scoped lang="scss">
.download-page {
  --download-surface: #f5f5f7;
  --release-surface: #fff;
  --release-text: #1d1d1f;
  --release-secondary: #606068;
  --release-line: #dedee3;
  --release-accent: #005fbd;
  --release-action-text: #fff;
  --release-icon-surface: #e9f2ff;
  --release-shadow: 0 12px 32px #00000012;
  height: 100dvh;
  overflow: auto;
  background: var(--download-surface);
  color: var(--release-text);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
  @media (prefers-color-scheme: dark) {
    --download-surface: #151516;
    --release-surface: #212124;
    --release-text: #f5f5f7;
    --release-secondary: #b6b6bf;
    --release-line: #39393e;
    --release-accent: #8bc4ff;
    --release-action-text: #122235;
    --release-icon-surface: #233750;
    --release-shadow: 0 12px 32px #00000045;
  }
}
.download-content { max-width: 1120px; margin-inline: auto; padding: clamp(24px, 5vw, 64px) clamp(16px, 4vw, 40px); }
header { margin-bottom: 32px; }
h1 { margin: 12px 0 0; font-size: clamp(32px, 5vw, 52px); letter-spacing: -.035em; }
.back-link, .retry { color: var(--release-accent); }
.back-link { display: inline-flex; min-height: 44px; align-items: center; text-decoration: none; }
.retry { background: none; border: 0; }
.release-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 275px), 1fr));
  gap: 16px;
  list-style: none;
  padding: 0;
  margin: 0;
}
.release-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: clamp(20px, 3vw, 28px);
  border: 1px solid var(--release-line);
  border-radius: 20px;
  background: var(--release-surface);
  overflow-wrap: anywhere;
  transition: transform 240ms ease, box-shadow 240ms ease;
  @media (hover: hover) and (prefers-reduced-motion: no-preference) {
    &:hover { transform: translateY(-3px); box-shadow: var(--release-shadow); }
  }
  @media (prefers-reduced-motion: reduce) { transition: none; }
  h2 { font-size: 20px; margin: 0; }
  p { margin: 0; }
  footer { margin-top: auto; padding-top: 8px; }
  details { margin-top: 8px; color: var(--release-secondary); font-size: 12px; }
  summary { cursor: pointer; }
}
.release-icon { width: 40px; height: 40px; font-size: 20px; border-radius: 12px; color: var(--release-accent); background: var(--release-icon-surface); }
.release-meta, .showcase { color: var(--release-secondary); font-size: 13px; }
.release-notes { white-space: pre-wrap; line-height: 1.6; font-size: 14px; }
.download-button, .showcase { display: inline-flex; align-items: center; gap: 6px; }
.download-button {
  min-height: 44px;
  padding-inline: 16px;
  border-radius: 999px;
  color: var(--release-action-text);
  background: var(--release-accent);
  font-size: 14px;
  font-weight: 600;
  text-decoration: none;
}
a:focus-visible, button:focus-visible, summary:focus-visible { outline: 2px solid var(--release-accent); outline-offset: 3px; }
</style>
