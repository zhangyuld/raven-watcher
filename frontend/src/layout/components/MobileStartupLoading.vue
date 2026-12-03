<script setup lang="ts">
import ravenLogo from '@/assets/branding/raven.png'
import ravenDarkLogo from '@/assets/branding/raven-dark.png'
</script>

<template>
  <main class="startup-loading" role="status" aria-label="正在恢复会话">
    <div class="startup-lockup">
      <img class="startup-logo" :src="ravenLogo" alt="" />
      <img class="startup-logo startup-logo-dark" :src="ravenDarkLogo" alt="" />
      <span class="startup-dots" aria-hidden="true"><i /><i /><i /></span>
      <span class="startup-status">正在恢复会话</span>
      <p>巡阅万千世界，维系诸界秩序</p>
    </div>
  </main>
</template>

<style scoped lang="scss">
@mixin dark-startup-material {
  --startup-background: linear-gradient(#171e26, #131920);
  --startup-text: #e7edf5;
  --startup-caption: #b4c0ce;
  --startup-indicator: #a8caee;
  .startup-logo { display: none; }
  .startup-logo-dark { display: block; }
}

.startup-loading {
  display: grid; place-items: center; box-sizing: border-box; min-height: 100dvh;
  padding: max(24px, env(safe-area-inset-top)) 24px max(24px, env(safe-area-inset-bottom));
  background: var(--startup-background, linear-gradient(var(--surface), var(--surface-muted)));
  color: var(--startup-text, var(--text-primary));
}
.startup-lockup {
  display: grid; justify-items: center; max-width: 100%; text-align: center;
  p { margin: 22px 0 0; font-size: 14px; line-height: 1.6; letter-spacing: .05em; }
}
.startup-logo { width: 124px; height: 124px; max-width: 100%; object-fit: contain; }
.startup-logo-dark { display: none; }
html.dark .startup-loading { @include dark-startup-material; }
@media (prefers-color-scheme: dark) {
  .startup-loading { @include dark-startup-material; }
}
.startup-dots {
  display: flex; align-items: center; gap: 6px; height: 14px; margin-top: 26px;
  i { width: 6px; height: 6px; border-radius: 50%; background: var(--startup-indicator, var(--el-color-primary)); opacity: .62; }
  @media (prefers-reduced-motion: no-preference) {
    i { animation: startup-dot 1000ms ease-in-out infinite; }
    i:nth-child(2) { animation-delay: 140ms; }
    i:nth-child(3) { animation-delay: 280ms; }
  }
}
.startup-status { margin-top: 10px; color: var(--startup-caption, var(--text-muted)); font-size: 12px; }
@keyframes startup-dot {
  0%, 60%, 100% { opacity: .55; transform: translateY(0); }
  30% { opacity: 1; transform: translateY(-4px); }
}
</style>
