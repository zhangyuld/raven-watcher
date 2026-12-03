import { webClient, browserRequest, browserSession, restoreBrowserSession, logoutBrowser } from '@/api/desktop/browser'
import type { Account, AccountState, AccountLogin, AccountCreate, AccountUpdate, AccountModerationInput } from '@/types/accounts'

/** Restore the native desktop identity or current cookie-bound remote identity. */
export async function accountState(): Promise<AccountState> {
  if (!webClient) {
    const state = await window.desktop.accountState()
    if (state.workspaceUrl && window.location.origin !== new URL(state.workspaceUrl).origin) {
      window.location.replace(state.workspaceUrl)
      return { ...state, account: null }
    }
    return state
  }
  await restoreBrowserSession()
  return { setup: false, defaultUsername: 'ravenAdmin', account: browserSession.runtime?.account ?? null }
}
/** Login/enrollment credentials submitted only to the selected service. */
interface LoginAccountParams extends AccountLogin {}
/** The enrollment form and username/password login share one typed input. */
export async function loginAccount(value: LoginAccountParams): Promise<void> {
  if (webClient) await browserRequest('/remote/login', value)
  else { const result = await window.desktop.accountLogin(value); window.location.assign(result.workspaceUrl); return }
  window.location.reload()
}
/** Drop the current identity and page-local stores while preserving server-owned tasks. */
export async function logoutAccount(): Promise<void> {
  if (webClient) await logoutBrowser()
  else { const url = await window.desktop.accountLogout(); window.location.assign(url); return }
  window.location.reload()
}
/** List public account names for the desktop administrator. */
export function listAccounts(): Promise<Account[]> { return webClient ? browserRequest<Account[]>('/remote/accounts') : window.desktop.accountList() }
/** Save one account's content policy using the administrator's current session. */
export function setAccountModeration(value: AccountModerationInput): Promise<Account> {
  return webClient ? browserRequest<Account>('/remote/accounts/moderation', value) : window.desktop.accountModeration(value)
}
/** Target account and replacement nickname. */
interface RenameAccountParams { id: string; name: string }
/** Update an account nickname through the administrator session. */
export function renameAccount(value: RenameAccountParams): Promise<Account> {
  return webClient ? browserRequest<Account>('/remote/accounts/rename', value) : window.desktop.accountRename(value)
}
/** Explicit choice about the deleted account's isolated workspace. */
interface DeleteAccountParams { id: string; eraseData: boolean }
/** Delete another account using the administrator-only native bridge. */
export function deleteAccount(value: DeleteAccountParams): ReturnType<typeof window.desktop.accountDelete> {
  return window.desktop.accountDelete(value)
}
/** New local account identity and initial credential. */
interface CreateAccountParams extends AccountCreate {}
/** Admin-only creation uses a fully independent workspace on its first login. */
export function createAccount(value: CreateAccountParams): Promise<Account> {
  return webClient ? browserRequest<Account>('/remote/accounts', value) : window.desktop.accountCreate(value)
}
/** Only the authenticated account's own nickname and password can be replaced. */
interface UpdateAccountParams extends AccountUpdate {}
/** Own profile/password edit; the server binds the identity to the session, never the submitted body. */
export async function updateAccount(value: UpdateAccountParams): Promise<Account> {
  return webClient ? browserRequest<Account>('/remote/account', value) : window.desktop.accountUpdate(value)
}
