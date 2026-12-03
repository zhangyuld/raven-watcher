import { defineStore } from 'pinia'
import { reactive } from 'vue'
import { accountState } from '@/api/accounts'
import type { Account } from '@/types/accounts'

/** Authenticated account metadata is shared; passwords remain local to each form. */
interface AccountPageState { ready: boolean; setup: boolean; account: Account | null; error: string; defaultUsername: string }
export const useAccountStore = defineStore('account', () => {
  const state = reactive<AccountPageState>({ ready: false, setup: false, account: null, error: '', defaultUsername: 'ravenAdmin' })
  /** Keep the workspace unmounted until first-run enrollment or login restoration completes. */
  async function initialize(): Promise<void> {
    state.ready = false; state.error = ''
    try { Object.assign(state, await accountState()) }
    catch (error) { state.error = String(error); state.account = null }
    finally { state.ready = true }
  }
  return { state, initialize }
})
