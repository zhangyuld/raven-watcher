const address = document.querySelector('#address')
const result = document.querySelector('#result')
const button = document.querySelector('form button')
const mode = document.querySelector('#mode')
const modeHelp = document.querySelector('#mode-help')

/** Keep the explanation aligned with the mode currently selected in the form. */
function updateModeHelp() {
  modeHelp.textContent = mode.value === 'web' ? '直接加载主机网页，可用于连接旧版主机。' : '使用客户端内置的界面，连接主机获取数据。'
}
mode.addEventListener('change', updateModeHelp)

document.querySelector('.window-bar').addEventListener('click', event => {
  const action = event.target.dataset.action
  if (action) window.ravenServerSetup.windowAction(action).catch(error => { result.textContent = error.message })
})

window.ravenServerSetup.address().then(value => {
  if (!address.value) address.value = value.origin
  mode.value = value.mode
  updateModeHelp()
  if (!result.textContent) result.textContent = value.error
}).catch(() => {})

document.querySelector('form').addEventListener('submit', async event => {
  event.preventDefault()
  button.disabled = true
  result.textContent = '正在连接…'
  try {
    await window.ravenServerSetup.connect(address.value, mode.value)
  } catch (error) {
    result.textContent = error.message.replace(/^Error invoking remote method '[^']+': (Error: )?/, '')
  } finally {
    button.disabled = false
  }
})
