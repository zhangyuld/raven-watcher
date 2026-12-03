/** Keep credentials out of localStorage, URLs and console output. */
const password = document.getElementById('password')
const repeat = document.getElementById('repeat')
document.getElementById('confirmation').hidden = !window.migrationPassword.confirm
document.getElementById('password-form').addEventListener('submit', async event => {
  event.preventDefault()
  if (window.migrationPassword.confirm && password.value !== repeat.value) { document.getElementById('error').textContent = '两次密码不一致'; return }
  try { await window.migrationPassword.submit(password.value); password.value = ''; repeat.value = '' }
  catch { document.getElementById('error').textContent = '提交失败，请重试' }
})
