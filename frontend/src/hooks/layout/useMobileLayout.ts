import { ref, onMounted, onBeforeUnmount, type Ref } from 'vue'
/** Track narrow layouts independently of browser access permissions. */
export function useMobileLayout(): Ref<boolean> {
  const mobile = ref(window.matchMedia('(max-width: 767px)').matches)
  const media = window.matchMedia('(max-width: 767px)')
  /** React to rotation and resizing without changing access capabilities. */
  function update(): void { mobile.value = media.matches }
  onMounted(() => media.addEventListener('change', update))
  onBeforeUnmount(() => media.removeEventListener('change', update))
  return mobile
}
