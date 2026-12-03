const statusText = document.querySelector('#status')
const retry = document.querySelector('#retry')

/** Refresh the private host's setup status without exposing its connection credentials. */
async function refresh() {
  const host = window.go?.main?.Host
  if (!host) return
  try {
    const state = await host.Status()
    if (state.phase === 'ready') {
      location.replace('/workspace')
      return
    }
    if (state.message) statusText.textContent = state.message
    retry.hidden = state.phase !== 'failed'
  } catch (error) { statusText.textContent = String(error) }
}

retry.addEventListener('click', async () => {
  await window.go.main.Host.Retry()
  await refresh()
})
document.querySelector('#hide').addEventListener('click', () => window.runtime.WindowHide())
window.addEventListener('DOMContentLoaded', () => {
  void refresh()
  setInterval(refresh, 400)
}, { once: true })
