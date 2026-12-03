const address = document.querySelector('#address')
const result = document.querySelector('#result')
const form = document.querySelector('form')
const connect = form.querySelector('button[type="submit"], button:not([type])')
const native = window.go.main.App

document.querySelector('.window-bar').addEventListener('click', event => {
  const action = event.target.dataset.action
  if (action) window.runtime[action]()
})

native.GetConnection().then(value => {
  if (!address.value) address.value = value.origin
}).catch(error => { result.textContent = String(error) })

form.addEventListener('submit', async event => {
  event.preventDefault()
  connect.disabled = true
  result.textContent = '正在连接…'
  try {
    await native.Connect(address.value)
    location.replace('/')
  } catch (error) {
    result.textContent = String(error)
  } finally {
    connect.disabled = false
  }
})

document.querySelector('#open-web').addEventListener('click', async () => {
  if (!address.reportValidity()) return
  try { await native.OpenWeb(address.value) }
  catch (error) { result.textContent = String(error) }
})
