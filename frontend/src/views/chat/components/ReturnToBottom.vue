<script setup lang="ts">
import { Bottom } from '@element-plus/icons-vue'
/** Visibility belongs to scroll geometry; activity belongs to the latest assistant task. */
defineProps<{ visible: boolean; running: boolean }>()
/** Resume following the newest output after an explicit user click. */
defineEmits<{ return: [] }>()
</script>
<template>
  <Transition name="return-bottom">
    <button v-if="visible" class="return-to-bottom" :class="{ streaming: running }" :aria-label="running ? '下方正在输出，返回底部' : '返回底部'" :title="running ? '下方正在输出，点击返回底部' : '返回底部'" @click="$emit('return')"><span v-if="running" class="wave-dots" aria-hidden="true"><i /><i /><i /></span><el-icon v-else><Bottom /></el-icon></button>
  </Transition>
</template>
<style scoped lang="scss">
.return-to-bottom { position: absolute; bottom: 8px; left: 50%; transform: translateX(-50%); z-index: 3; width: 34px; height: 34px; border: 1px solid var(--line); border-radius: 50%; background: var(--surface); color: var(--text-muted); box-shadow: 0 2px 8px #00000008; display: flex; align-items: center; justify-content: center; cursor: pointer; &:hover { color: var(--el-color-primary); border-color: var(--el-color-primary-light-5); } .wave-dots { display: flex; gap: 3px; i { width: 4px; height: 4px; border-radius: 50%; background: currentColor; animation: wave 1s ease-in-out infinite; &:nth-child(2) { animation-delay: .15s; } &:nth-child(3) { animation-delay: .3s; } } } }
@keyframes wave { 0%, 60%, 100% { transform: translateY(0); opacity: .5; } 30% { transform: translateY(-4px); opacity: 1; } }
@media (max-width: 767px) {
  .return-to-bottom {
    background: color-mix(in srgb, var(--surface) 78%, transparent);
    border-color: color-mix(in srgb, var(--line) 70%, transparent);
  }
}
@media (max-width: 767px) and (prefers-reduced-motion: no-preference) {
  .return-bottom-enter-active, .return-bottom-leave-active {
    transition: opacity 160ms ease, transform 160ms ease;
  }
  .return-bottom-enter-from, .return-bottom-leave-to { opacity: 0; transform: translate(-50%, 7px); }
  .return-bottom-leave-active { pointer-events: none; }
}
@media (prefers-reduced-motion: reduce) { .return-to-bottom .wave-dots i { animation: none; } }
</style>
