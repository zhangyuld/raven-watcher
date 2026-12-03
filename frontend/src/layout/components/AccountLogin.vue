<script setup lang="ts">
import { reactive, ref } from 'vue'
import { ArrowRight, Connection, Download, Loading, Warning } from '@element-plus/icons-vue'
import { useAccountStore } from '@/stores/account'
import { loginAccount } from '@/api/accounts'
import { androidShell, openAndroidAction } from '@/api/desktop/android'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import ravenLogo from '@/assets/branding/raven.png'
import ravenDarkLogo from '@/assets/branding/raven-dark.png'
import WindowControls from './WindowControls.vue'

/** Passwords are ephemeral and cleared after every submit attempt. */
interface LoginFormState { username: string; password: string; confirmation: string; saving: boolean; error: string }
const account = useAccountStore()
const form = reactive<LoginFormState>({ username: 'ravenAdmin', password: '', confirmation: '', saving: false, error: '' })
const serviceError = ref<string>('')
/** Show a localized error without Electron transport wrappers or stack lines. */
function loginErrorMessage(error: string): string {
  const [message] = error.trim().replace(/^(?:(?:Error:|Error invoking remote method '[^']+':)\s*)+/, '').split(/\r?\n/, 1)
  return message && /\p{Script=Han}/u.test(message) ? message.trim() : '登录失败，请重试'
}
/** First-run owner creation requires confirmation; ordinary login never creates an account. */
async function submit(): Promise<void> {
  if (form.saving) return
  form.error = ''
  if (account.state.setup && form.password !== form.confirmation) { form.error = '两次密码不一致'; return }
  form.saving = true
  try { await loginAccount({ username: form.username.trim(), password: form.password }) }
  catch (error) { form.error = String(error) }
  finally { form.saving = false; form.password = ''; form.confirmation = '' }
}
/** Open service settings while the remote client is signed out. */
async function changeService(): Promise<void> {
  serviceError.value = ''
  try {
    if (androidShell) openAndroidAction('address')
    else await window.ravenRemoteDesktop?.serviceAction('address')
  } catch (error) { serviceError.value = loginErrorMessage(String(error)) }
}
</script>
<template>
  <WindowControls v-if="remoteDesktop || !webClient" />
  <main class="account-login" :class="{ 'is-desktop': remoteDesktop || !webClient }">
    <section class="login-card" aria-labelledby="login-title">
      <header class="login-header">
        <div class="login-brand">
          <span class="brand-mark" aria-hidden="true">
            <img class="mark-light" :src="ravenLogo" width="28" height="28" alt="" />
            <img class="mark-dark" :src="ravenDarkLogo" width="28" height="28" alt="" />
          </span>
          <span class="brand-name">渡鸦 <span>Raven-Watcher</span></span>
        </div>
        <h1 id="login-title">{{ account.state.setup ? '设置管理员账户' : '登录账户' }}</h1>
        <p v-if="account.state.setup">设置 ravenAdmin 密码后，现有聊天、模型与知识数据会备份并归入此账户。</p>
      </header>

      <div class="login-body" :aria-busy="!account.state.ready">
        <div v-if="!account.state.ready" class="login-state" role="status">
          <span class="state-icon"><el-icon class="connection-spinner" aria-hidden="true"><Loading /></el-icon></span>
          <p>正在连接…</p>
        </div>
        <div v-else-if="account.state.error" class="login-state">
          <span class="state-icon is-error"><el-icon aria-hidden="true"><Warning /></el-icon></span>
          <p role="alert">{{ loginErrorMessage(account.state.error) }}</p>
          <el-button type="primary" @click="account.initialize">重试</el-button>
        </div>
        <form v-else class="login-form" @submit.prevent="submit">
          <div class="login-field">
            <label for="login-username">用户名</label>
            <el-input id="login-username" v-model="form.username" aria-label="用户名" autocomplete="username" :disabled="form.saving || account.state.setup" maxlength="32" />
          </div>
          <div class="login-field">
            <label for="login-password">账户密码</label>
            <el-input id="login-password" v-model="form.password" aria-label="账户密码" type="password" :autocomplete="account.state.setup ? 'new-password' : 'current-password'" placeholder="6–12 位密码" show-password :disabled="form.saving" />
          </div>
          <div v-if="account.state.setup" class="login-field">
            <label for="login-confirmation">确认密码</label>
            <el-input id="login-confirmation" v-model="form.confirmation" aria-label="确认密码" type="password" autocomplete="new-password" show-password :disabled="form.saving" />
          </div>
          <p v-if="form.error" class="login-error" role="alert">{{ loginErrorMessage(form.error) }}</p>
          <el-button class="login-submit" type="primary" native-type="submit" :loading="form.saving" :disabled="!form.username || !form.password">
            {{ account.state.setup ? '设置账户并进入' : '登录' }}
            <el-icon v-if="!form.saving" aria-hidden="true"><ArrowRight /></el-icon>
          </el-button>
        </form>
      </div>

      <footer v-if="webClient" class="login-footer">
        <button v-if="remoteDesktop || androidShell" class="login-link" type="button" @click="changeService">
          <el-icon aria-hidden="true"><Connection /></el-icon> 修改服务地址
        </button>
        <a class="login-link" href="/download" target="_blank" rel="noopener noreferrer">
          <el-icon aria-hidden="true"><Download /></el-icon> 查看客户端下载
        </a>
        <p v-if="serviceError" class="login-error" role="alert">{{ serviceError }}</p>
      </footer>
    </section>
  </main>
</template>
<style scoped lang="scss">
.account-login {
  --login-tint: color-mix(in srgb, var(--el-color-primary) 7%, var(--surface));
  display: flex;
  box-sizing: border-box;
  flex-direction: column;
  height: 100dvh;
  overflow-y: auto;
  padding: max(20px, env(safe-area-inset-top)) max(16px, env(safe-area-inset-right))
    max(20px, env(safe-area-inset-bottom)) max(16px, env(safe-area-inset-left));
  background: radial-gradient(ellipse at 50% 0%, var(--login-tint), transparent 72%), var(--surface-muted);
  &.is-desktop { height: calc(100dvh - var(--workbench-window-bar-height, 36px)); }
}
.login-card {
  box-sizing: border-box;
  flex: none;
  width: min(100%, 400px);
  margin: auto;
  padding: clamp(22px, 5vw, 32px);
  border: 1px solid var(--line);
  border-radius: 22px;
  background: var(--surface);
  box-shadow: 0 1px 2px rgb(0 0 0 / 4%), 0 20px 54px -32px rgb(20 35 54 / 30%);
}
.login-header {
  h1 { margin: 20px 0 0; font-size: 26px; font-weight: 650; line-height: 1.25; }
  p { margin: 10px 0 0; color: var(--text-muted); font-size: 13px; line-height: 1.6; }
}
.login-brand {
  display: flex;
  align-items: center;
  gap: 11px;
}
.brand-mark {
  display: grid;
  flex: none;
  place-items: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface-muted);
  img { display: block; object-fit: contain; }
  .mark-dark { display: none; }
}
.brand-name {
  font-size: 14px;
  font-weight: 650;
  span { margin-left: 3px; color: var(--text-muted); font-size: 12px; font-weight: 500; }
}
.login-body {
  display: grid;
  min-height: 208px;
  margin-top: 24px;
}
.login-form {
  display: grid;
  align-content: start;
  gap: 15px;
  :deep(.el-input) { --el-input-height: 42px; --el-input-border-radius: 9px; }
}
.login-field {
  display: grid;
  gap: 6px;
  label { font-size: 13px; font-weight: 550; line-height: 1.35; }
}
.login-submit {
  width: 100%;
  height: 42px;
  margin-top: 2px;
  border-radius: 10px;
  font-weight: 600;
  .el-icon { margin-left: 5px; }
}
.login-error {
  margin: 0;
  color: var(--el-color-danger);
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.login-state {
  display: grid;
  justify-items: center;
  align-content: center;
  gap: 12px;
  padding: 12px;
  text-align: center;
  p { margin: 0; color: var(--text-muted); font-size: 14px; line-height: 1.5; overflow-wrap: anywhere; }
}
.state-icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: var(--login-tint);
  color: var(--el-color-primary);
  &.is-error { color: var(--el-color-danger); background: var(--el-color-danger-light-9); }
}
.connection-spinner { animation: connection-spin 1s linear infinite; }
@keyframes connection-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .connection-spinner { animation: none; } }
.login-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 2px 12px;
  margin-top: 20px;
  padding-top: 13px;
  border-top: 1px solid var(--line);
  .login-error { flex-basis: 100%; }
}
.login-link {
  display: inline-flex;
  min-height: 36px;
  align-items: center;
  gap: 5px;
  padding: 0;
  border: 0;
  background: none;
  color: var(--text-muted);
  font: inherit;
  font-size: 12px;
  text-decoration: none;
  cursor: pointer;
  &:hover, &:focus-visible { color: var(--el-color-primary); text-decoration: underline; }
}
@media (max-height: 520px) {
  .account-login {
    padding-top: max(12px, env(safe-area-inset-top));
    padding-bottom: max(12px, env(safe-area-inset-bottom));
  }
  .login-card { padding-block: 20px; }
  .brand-mark { width: 34px; height: 34px; }
  .login-header h1 { margin-top: 12px; font-size: 24px; }
  .login-body { min-height: 172px; margin-top: 16px; }
  .login-form {
    gap: 10px;
    :deep(.el-input) { --el-input-height: 36px; }
  }
  .login-field { gap: 4px; }
  .login-submit { height: 36px; }
  .login-footer { margin-top: 12px; padding-top: 7px; }
  .login-link { min-height: 32px; }
}
html.dark {
  .login-card { box-shadow: 0 18px 48px -26px rgb(0 0 0 / 65%); }
  .brand-mark {
    .mark-light { display: none; }
    .mark-dark { display: block; }
  }
}
</style>
