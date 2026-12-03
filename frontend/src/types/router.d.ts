import 'vue-router'

declare module 'vue-router' {
  /** Display title on page routes; redirects do not require a title. */
  interface RouteMeta { title?: string; public?: boolean }
}
