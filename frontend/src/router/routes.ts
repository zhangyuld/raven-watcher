import type { RouteRecordRaw } from 'vue-router'

/** Static desktop routes preserve existing URLs and settings-tab redirects. */
export const routes: RouteRecordRaw[] = [
  { path: '/download', name: 'download', component: () => import('@/views/download/index.vue'), meta: { title: '客户端下载', public: true } },
  { path: '/', name: 'chat', component: () => import('@/views/chat/index.vue'), meta: { title: '对话' } },
  { path: '/settings', name: 'settings', component: () => import('@/views/settings/index.vue'), meta: { title: '设置' } },
  { path: '/tools', redirect: { name: 'settings', query: { tab: 'tools' } } },
  { path: '/skills', redirect: { name: 'settings', query: { tab: 'skills' } } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]
