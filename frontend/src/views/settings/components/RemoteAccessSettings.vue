<script setup lang="ts">
import { getRemoteAccess, saveRemoteAccess } from '@/api/desktop/remote'
import { onMounted, reactive } from 'vue'
import type { RemoteAccessStatus } from '@/types/desktop'
/** Desktop-only browser listener editor; passwords never appear in returned state. */
const state = reactive<{ status: RemoteAccessStatus | null; enabled: boolean; port: number; password: string; busy: boolean; error: string }>({ status: null, enabled: false, port: 8765, password: '', busy: false, error: '' })
/** Restore saved browser-access preferences. */
async function load(): Promise<void> { try { state.status = await getRemoteAccess(); state.enabled = state.status.enabled; state.port = state.status.port } catch (error) { state.error = String(error) } }
/** Save access settings and start or stop the loopback gateway. */
async function save(): Promise<void> {
  state.busy = true; state.error = ''
  try { state.status = await saveRemoteAccess({ value: { enabled: state.enabled, port: state.port, password: undefined } }); state.password = '' }
  catch (error) { state.error = String(error) }
  finally { state.busy = false }
}
onMounted(load)
</script>
<template>
  <section class="general-section remote-access">
    <h3>浏览器与手机访问</h3><p class="muted">使用账户用户名和密码登录，24小时内保持登录。</p>
    <el-form class="remote-access-form" label-position="top">
      <el-form-item label="启用访问"><el-switch v-model="state.enabled" aria-label="启用浏览器访问" :disabled="state.busy" /></el-form-item>
      <el-form-item label="本机端口"><el-input-number v-model="state.port" :min="1024" :max="65535" :disabled="state.busy" /></el-form-item>
    </el-form>
    <p class="muted">手机使用各自账户登录；如需修改密码，请在上方账户设置中操作。</p>
    <el-button type="primary" :loading="state.busy" @click="save">保存访问设置</el-button>
    <p v-if="state.error || state.status?.error" class="error">{{ state.error || state.status?.error }}</p>
    <p v-if="state.status?.running" role="status">正在监听 {{ state.status.url }}</p>
    <p class="muted">本机入口仅监听127.0.0.1。手机通过cloudflared提供的HTTPS地址访问；渡鸦和cloudflared都需保持运行。无需自有域名或登录，可使用Quick Tunnel生成临时地址；浏览器聊天通过HTTP长轮询逐步展示，仅输出期间请求。每次启动临时地址可能改变。开发时先运行npm run build:frontend更新浏览器页面。</p>
    <code v-if="state.status">cloudflared tunnel --url {{ state.status.url }}</code>
  </section>
</template>
<style scoped lang="scss">
@use '../styles/inlineForm' as form;
.remote-access-form { @include form.inline-form; }
.remote-access { code { display: block; margin-top: 12px; overflow-wrap: anywhere; } }
</style>
