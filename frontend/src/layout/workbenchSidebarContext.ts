import type { InjectionKey, Ref } from 'vue'

/** Lets the active chat temporarily compact the navigation without changing its saved preference. */
export const workbenchSidebarCompactKey: InjectionKey<Ref<boolean>> = Symbol('workbenchSidebarCompact')
