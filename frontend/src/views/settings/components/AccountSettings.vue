<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useAccountStore } from '@/stores/account'
import { accountState, createAccount, deleteAccount, listAccounts, logoutAccount, renameAccount, setAccountModeration, updateAccount } from '@/api/accounts'
import { useChatDraftsStore } from '@/stores/chatDrafts'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import type { Account } from '@/types/accounts'

/** Account forms keep passwords ephemeral and isolate list loading from the settings draft. */
interface AccountEditorState { passwordEditing: boolean; name: string; currentPassword: string; password: string; confirmation: string; accounts: Account[]; busy: boolean; error: string; result: string }
interface CreationDraft { username: string; name: string; password: string; confirmation: string; moderationEnabled: boolean }
/** Draft for the administrator's nickname editor. */
interface NicknameDraft { id: string; name: string }
const nickname = ref<NicknameDraft | null>(null)
const nicknameError = ref('')
const renaming = ref(false)
const account = useAccountStore()
const deleting = ref<Account | null>(null)
const eraseData = ref(false)
const creation = ref<CreationDraft | null>(null)
const creationError = ref('')
const creating = ref(false)
const policySaving = ref('')
const state = reactive<AccountEditorState>({ passwordEditing: false, name: account.state.account?.name || '', currentPassword: '', password: '', confirmation: '', accounts: [], busy: false, error: '', result: '' })
/** The desktop administrator sees public account identities only. */
async function load(): Promise<void> {
  if ((webClient && !remoteDesktop) || !account.state.account?.admin) return
  try { state.accounts = await listAccounts() } catch (error) { state.error = String(error) }
}
/** Replace an own password only after confirming it, then return to login. */
async function save(): Promise<void> {
  if (state.busy) return
  state.error = ''; state.result = ''
  if (state.passwordEditing && (!state.currentPassword || !state.password)) { state.error = '请填写当前密码和新密码'; return }
  if (state.passwordEditing && state.password !== state.confirmation) { state.error = '两次新密码不一致'; return }
  state.busy = true
  try {
    account.state.account = await updateAccount({ name: state.name, currentPassword: state.currentPassword, password: state.passwordEditing ? state.password : undefined })
    if (state.passwordEditing) window.location.reload()
    else {
      const updated = account.state.account
      state.name = updated.name
      state.accounts = state.accounts.map(entry => entry.id === updated.id ? updated : entry)
      state.result = '账户信息已保存'
    }
  } catch (error) { state.error = String(error) }
  finally { state.busy = false; state.currentPassword = ''; state.password = ''; state.confirmation = '' }
}
/** Hide password controls and discard sensitive drafts when cancelling. */
function togglePassword(): void {
  state.passwordEditing = !state.passwordEditing
  state.currentPassword = ''; state.password = ''; state.confirmation = ''; state.error = ''; state.result = ''
}
/** Start or cancel account creation independently of the own-profile editor. */
function openCreation(): void {
  creationError.value = ''
  creation.value = { username: '', name: '', password: '', confirmation: '', moderationEnabled: true }
}
/** Cancel and discard the current credentials draft. */
function closeCreation(): void {
  if (!creating.value) creation.value = null
}
/** New accounts start empty and receive an independent workspace on their first login. */
async function create(): Promise<void> {
  const draft = creation.value
  if (!draft || creating.value) return
  creationError.value = ''
  if (!draft.username.trim() || !draft.name.trim() || !draft.password || !draft.confirmation) {
    creationError.value = '请填写账号、昵称、密码和确认密码'
    return
  }
  if (draft.password !== draft.confirmation) { creationError.value = '新账户两次密码不一致'; return }
  creating.value = true
  try {
    const { username, name, password, moderationEnabled } = draft
    const item = await createAccount({ username: username.trim(), name: name.trim(), password, moderationEnabled })
    state.accounts = [...state.accounts, item]
    creation.value = null
    state.result = '账户已创建，可在电脑或手机登录'
  } catch (error) { creationError.value = String(error) }
  finally { creating.value = false }
}
/** Prefill the selected account nickname. */
function openNickname(item: Account): void {
  nicknameError.value = ''
  nickname.value = { id: item.id, name: item.name }
}
/** Close the editor after the current save finishes. */
function closeNickname(): void {
  if (!renaming.value) nickname.value = null
}
/** Save the nickname and update the visible account identity. */
async function saveNickname(): Promise<void> {
  if (!nickname.value || renaming.value) return
  const { id, name } = nickname.value
  if (!name.trim()) { nicknameError.value = '请填写昵称'; return }
  nicknameError.value = ''
  renaming.value = true
  try {
    const updated = await renameAccount({ id, name: name.trim() })
    state.accounts = state.accounts.map(entry => entry.id === updated.id ? updated : entry)
    if (account.state.account?.id === updated.id) {
      account.state.account = updated
      state.name = updated.name
    }
    nickname.value = null
  } catch (error) { nicknameError.value = String(error) }
  finally { renaming.value = false }
}
/** Present the data deletion choice before submitting a specific account. */
function confirmDeletion(item: Account): void {
  if (state.busy) return
  eraseData.value = false
  deleting.value = item
}
/** Remove the account after confirmation and report any incomplete filesystem cleanup. */
async function remove(): Promise<void> {
  const item = deleting.value
  if (!item || state.busy) return
  state.busy = true
  state.error = ''
  state.result = ''
  try {
    const result = await deleteAccount({ id: item.id, eraseData: eraseData.value })
    state.accounts = state.accounts.filter(entry => entry.id !== item.id)
    deleting.value = null
    if (result.cleanupFailed) state.error = `账户已删除，部分数据未能移除，剩余目录为 ${result.archive}`
    else state.result = result.dataRemoved ? '账户及其数据已删除' : result.archive ? `账户已删除，数据归档到 ${result.archive}` : '账户已删除'
  } catch (error) { state.error = String(error) }
  finally { state.busy = false }
}
/** Save the active draft before clearing account-local UI state. */
async function exit(): Promise<void> {
  if (state.busy) return
  state.busy = true; state.error = ''
  try { await useChatDraftsStore().flush(); await logoutAccount() }
  catch (error) { state.error = String(error); state.busy = false }
}
/** Fetch the latest own nickname on settings entry without remounting the authenticated application. */
async function restoreProfile(): Promise<void> {
  state.busy = true
  try {
    const latest = await accountState()
    account.state.account = latest.account
    state.name = latest.account?.name || ''
    await load()
  } catch (error) { state.error = String(error) }
  finally { state.busy = false }
}
onMounted(restoreProfile)

/** Commit an individual switch and keep the previous value on failure. */
async function saveModeration(item: Account, enabled: boolean): Promise<void> {
  if (state.busy || policySaving.value) return
  policySaving.value = item.id
  state.error = ''; state.result = ''
  try {
    const updated = await setAccountModeration({ id: item.id, enabled })
    state.accounts = state.accounts.map(entry => entry.id === updated.id ? updated : entry)
    if (account.state.account?.id === updated.id) account.state.account = updated
  } catch (error) { state.error = String(error) }
  finally { policySaving.value = '' }
}
</script>
<template>
  <section class="account-settings">
    <h2 class="settings-module-title">账号</h2>
    <p>{{ account.state.account?.username }} <small class="muted">{{ account.state.account?.admin ? '管理员' : '普通账户' }}</small></p>
    <el-form label-position="top" @submit.prevent="save">
      <el-input v-model="state.name" class="nickname-input" placeholder="昵称" aria-label="账户昵称" maxlength="80" :disabled="state.busy" />
      <div v-if="state.passwordEditing" class="password-fields">
        <el-form-item label="当前密码"><el-input v-model="state.currentPassword" aria-label="当前账户密码" type="password" autocomplete="current-password" show-password :disabled="state.busy" /></el-form-item>
        <el-form-item label="新密码"><el-input v-model="state.password" aria-label="新账户密码" type="password" autocomplete="new-password" show-password :disabled="state.busy" /></el-form-item>
        <el-form-item label="确认新密码"><el-input v-model="state.confirmation" aria-label="确认新账户密码" type="password" autocomplete="new-password" show-password :disabled="state.busy" /></el-form-item>
      </div>
      <div class="account-actions"><el-button type="primary" :loading="state.busy" @click="save">{{ state.passwordEditing ? '保存密码' : '保存昵称' }}</el-button><el-button :disabled="state.busy" @click="togglePassword">{{ state.passwordEditing ? '取消修改密码' : '修改密码' }}</el-button><el-button :disabled="state.busy" @click="exit">退出 / 切换账户</el-button></div>
    </el-form>
    <template v-if="account.state.account?.admin">
      <div class="account-heading"><h3>账户管理</h3><el-button type="primary" plain :disabled="state.busy" @click="openCreation">新增账号</el-button></div>
      <el-table :data="state.accounts" row-key="id" aria-label="账户列表" class="account-table">
        <el-table-column prop="username" label="账号" min-width="64" show-overflow-tooltip />
        <el-table-column prop="name" label="昵称" min-width="48" show-overflow-tooltip />
        <el-table-column label="强制校验" width="92" align="center">
          <template #default="{ row: item }">
            <el-switch :model-value="item.moderationEnabled ?? !item.admin" :loading="policySaving === item.id"
              :disabled="state.busy || !!policySaving" :aria-label="`强制内容校验 ${item.username}`"
              @change="saveModeration(item, $event === true)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110" align="center">
          <template #default="{ row: item }">
            <el-button size="small" type="primary" link :disabled="state.busy || !!policySaving" @click="openNickname(item)">编辑</el-button>
            <el-button v-if="!webClient && item.id !== account.state.account?.id && item.id !== 'legacy'"
              size="small" type="danger" link :disabled="state.busy" @click="confirmDeletion(item)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-dialog :model-value="!!nickname" title="编辑昵称" width="min(420px, 92vw)" append-to-body
        :show-close="!renaming" :close-on-click-modal="!renaming" :close-on-press-escape="!renaming" @update:model-value="!$event && closeNickname()">
        <el-form v-if="nickname" @submit.prevent="saveNickname">
          <el-input v-model="nickname.name" aria-label="昵称" maxlength="80" :disabled="renaming" />
          <el-alert v-if="nicknameError" :title="nicknameError" type="error" :closable="false" />
        </el-form>
        <template #footer>
          <el-button :disabled="renaming" @click="closeNickname">取消</el-button>
          <el-button type="primary" :loading="renaming" @click="saveNickname">保存</el-button>
        </template>
      </el-dialog>
      <el-dialog :model-value="!!creation" title="新增账号" width="min(520px, 92vw)" append-to-body destroy-on-close
        :close-on-click-modal="false" :close-on-press-escape="!creating" :show-close="!creating" @update:model-value="!$event && closeCreation()">
        <el-form v-if="creation" id="create-account" class="create-account-form" label-position="top" @submit.prevent="create">
          <el-form-item label="账号"><el-input v-model="creation.username" aria-label="新账户用户名" maxlength="32" :disabled="creating" /></el-form-item>
          <el-form-item label="昵称"><el-input v-model="creation.name" aria-label="新账号昵称" maxlength="80" :disabled="creating" /></el-form-item>
          <el-form-item label="密码"><el-input v-model="creation.password" aria-label="新账户初始密码" type="password" autocomplete="new-password" show-password :disabled="creating" /></el-form-item>
          <el-form-item label="确认密码"><el-input v-model="creation.confirmation" aria-label="确认初始密码" type="password" autocomplete="new-password" show-password :disabled="creating" /></el-form-item>
          <el-form-item label="强制内容校验"><el-switch v-model="creation.moderationEnabled" aria-label="新账号强制内容校验" :disabled="creating" /></el-form-item>
          <p v-if="creationError" class="creation-error" role="alert">{{ creationError }}</p>
        </el-form>
        <template #footer>
          <el-button :disabled="creating" @click="closeCreation">取消新增</el-button>
          <el-button type="primary" native-type="submit" form="create-account" :loading="creating">创建账户</el-button>
        </template>
      </el-dialog>
    </template>
    <p v-if="state.error" class="error" role="alert">{{ state.error }}</p><p v-if="state.result" role="status">{{ state.result }}</p>
    <el-dialog :model-value="!!deleting" title="删除账户" width="min(480px, 92vw)" append-to-body :show-close="!state.busy" :close-on-click-modal="!state.busy" :close-on-press-escape="!state.busy" @close="deleting = null">
      <p>删除「{{ deleting?.username }}」后，该账户会退出登录。</p>
      <el-checkbox v-model="eraseData" :disabled="state.busy">同时永久删除账户数据</el-checkbox>
      <p class="muted">{{ eraseData ? '聊天、附件、知识库、模型密钥和该账户的其他本地数据将永久移除。' : '账户数据将保留在本地归档中。' }}</p>
      <p v-if="state.error" class="error" role="alert">{{ state.error }}</p>
      <template #footer>
        <el-button :disabled="state.busy" @click="deleting = null">取消</el-button>
        <el-button type="danger" :loading="state.busy" @click="remove">{{ eraseData ? '删除账户及数据' : '仅删除账户' }}</el-button>
      </template>
    </el-dialog>
  </section>
</template>
<style scoped lang="scss">
.account-table {
  width: 100%;

  :deep(.cell) {
    padding-inline: 8px;
  }
}

.create-account-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: 12px;
  .creation-error { grid-column: 1 / -1; margin: 0; color: var(--el-color-danger); }
  @media (max-width: 540px) { grid-template-columns: minmax(0, 1fr); }
}
.account-settings {
  .nickname-input { width: 100%; margin-bottom: 12px; }
  .account-heading { display: flex; align-items: center; gap: 12px; margin: 24px 0 12px; h3 { margin: 0; } }
  .password-fields { display: flex; flex-wrap: wrap; gap: 12px; > * { flex: 1 1 220px; min-width: 0; } }
  .account-actions { display: flex; flex-wrap: wrap; gap: 8px; .el-button { margin: 0; } }
}
</style>
