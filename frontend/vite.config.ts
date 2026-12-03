import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'

/** Compile local desktop assets without a runtime dependency on the Vite server. */
export default defineConfig({
  root: fileURLToPath(new URL('.', import.meta.url)),
  base: './',
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  plugins: [vue(), {
    name: 'raven-development-csp', apply: 'serve',
    /** Permit local backend requests and Vite's socket only in the development document. */
    transformIndexHtml(html) { return html.replace("connect-src 'self' blob:;", "connect-src 'self' blob: http://127.0.0.1:* ws://127.0.0.1:*;") },
  }],
  server: { host: '127.0.0.1' },
  build: { outDir: 'dist', emptyOutDir: true },
})
