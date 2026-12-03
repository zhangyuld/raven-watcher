import { useRouter, type NavigationFailure } from 'vue-router'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'

/** Main mobile destinations replace each other instead of extending browser history. */
export function useWorkbenchNavigation(): { navigate: (path: '/' | '/settings') => Promise<void | NavigationFailure | undefined> } {
  const router = useRouter()
  const mobile = useMobileLayout()
  /** Keep desktop navigation unchanged and avoid replaying phone tab switches on Back. */
  function navigate(path: '/' | '/settings'): Promise<void | NavigationFailure | undefined> {
    return mobile.value ? router.replace(path) : router.push(path)
  }
  return { navigate }
}
