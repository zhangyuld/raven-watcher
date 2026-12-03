/** Exercise the exact Android Blob-transfer asset in Chromium with native-style private MessagePorts. */
const { chromium } = require('playwright')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')

/** Read and execute the production script without reimplementing its transfer behavior. */
async function main() {
  const source = await fs.readFile(path.join(__dirname, '../android/app/src/main/assets/download-bridge.js'), 'utf8')
  const browser = await chromium.launch({ channel: process.env.RAVEN_TEST_BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true })
  try {
    const page = await browser.newPage()
    const results = await page.evaluate(async source => {
      const install = (0, eval)(source)
      /** Simulate the native embedder: no Window source, only the one-use transferred port. */
      async function transfer(content, limit, invalidFirst = false) {
        const url = URL.createObjectURL(new Blob([content], { type: 'text/plain' }))
        const token = crypto.getRandomValues(new Uint32Array(4)).join('-')
        install(token, url, limit)
        if (invalidFirst) {
          const rejected = new MessageChannel()
          window.dispatchEvent(new MessageEvent('message', { data: 'invalid-token', source: null, ports: [rejected.port2] }))
          rejected.port1.close()
        }
        const channel = new MessageChannel()
        const result = new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error('Port timed out')), 5000)
          channel.port1.onmessage = event => { clearTimeout(timer); channel.port1.close(); resolve(JSON.parse(event.data)) }
        })
        window.dispatchEvent(new MessageEvent('message', { data: token, source: null, ports: [channel.port2] }))
        const response = await result
        URL.revokeObjectURL(url)
        return response
      }
      return [await transfer('渡鸦 attachment', 4096, true), await transfer('too long', 1), await transfer('', 10)]
    }, source)
    assert.equal(Buffer.from(results[0].data.split(',')[1], 'base64').toString('utf8'), '渡鸦 attachment')
    assert.equal(results[1].error, true)
    assert.ok(results[2].data.startsWith('data:text/plain;base64,'))
    console.log('Android download bridge passed: exact UTF-8 payload, native null-source port, wrong token ignored, oversize rejection and empty file.')
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
