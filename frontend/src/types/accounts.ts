/** Public identity never includes a password hash, cookie or backend credential. */
export interface Account { id: string; username: string; name: string; admin: boolean; moderationEnabled?: boolean }
export interface AccountModerationInput { id: string; enabled: boolean }
/** Desktop-only first-run enrollment state. */
export interface AccountState { setup: boolean; defaultUsername: string; workspaceUrl?: string; account: Account | null }
/** Local form submitted to account login or desktop enrollment. */
export interface AccountLogin { username: string; password: string; name?: string }
/** Administrator-selected policy is saved together with the new account. */
export interface AccountCreate extends AccountLogin { moderationEnabled?: boolean }
/** Own profile edits require the current password when replacing a credential. */
export interface AccountUpdate { name: string; currentPassword?: string; password?: string }

/** Native navigation keeps each account on its own trusted same-origin service. */
export interface AccountLoginResult { account: Account; workspaceUrl: string }
