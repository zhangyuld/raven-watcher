import { createApp } from 'vue'
import { setupPlugins } from '@/plugins'
import App from '@/layout/BrowserAccess.vue'
import { installBrowserBridge } from '@/api/desktop/browser'
import { router } from '@/router'
import '@/styles/index.scss'
import '@/styles/mobile.scss'

installBrowserBridge()
const app = createApp(App)
setupPlugins(app)
app.use(router).mount('#app')
