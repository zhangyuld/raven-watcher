<script setup lang="ts">
import { onMounted, onBeforeUnmount } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import { Loading } from '@element-plus/icons-vue'
import App from '@/App.vue'
import AccountLogin from './components/AccountLogin.vue'
import MobileStartupLoading from './components/MobileStartupLoading.vue'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { useAccountStore } from '@/stores/account'
import { webClient, browserSession } from '@/api/desktop/browser'
const account = useAccountStore()
const route = useRoute()
const mobile = useMobileLayout()
const standaloneDownload = window.location.pathname === '/download'
/** Recheck persisted identity after a native credential revision or login deadline is rejected. */
function expired(): void { if (!webClient && account.state.ready && account.state.account) void account.initialize() }
onMounted(() => {
  if (standaloneDownload) return
  window.addEventListener('raven:account-expired', expired)
  void account.initialize()
})
onBeforeUnmount(() => window.removeEventListener('raven:account-expired', expired))
</script>
<template>
  <RouterView v-if="standaloneDownload || route.meta.public" />
  <MobileStartupLoading v-else-if="webClient && mobile && !account.state.ready" />
  <main v-else-if="webClient && !account.state.ready" class="session-restoring" role="status">
    <el-icon class="is-loading" aria-hidden="true"><Loading /></el-icon>
    <span>正在恢复会话</span>
  </main>
  <App v-else-if="account.state.ready && account.state.account && (!webClient || browserSession.authenticated)" />
  <AccountLogin v-else />
</template>

<style scoped lang="scss">
.session-restoring {
  display: flex; justify-content: center; align-items: center; gap: 8px;
  min-height: 100dvh; color: var(--text-muted); font-size: 14px;
  @media (prefers-reduced-motion: reduce) { .is-loading { animation: none; } }
}
</style>
