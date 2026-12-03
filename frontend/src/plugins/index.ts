import type { App } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'

/** Register application-local plugins before installing the router. */
export function setupPlugins(app: App): void { app.use(createPinia()); app.use(ElementPlus) }
