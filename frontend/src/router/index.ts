import { createRouter, createWebHashHistory, createWebHistory } from 'vue-router'
import { routes } from '@/router/routes'

/** Desktop routes use hash history so refresh never falls through to backend API paths. */
export const router = createRouter({
  history: window.location.pathname === '/download' ? createWebHistory('/') : createWebHashHistory(),
  routes,
})
