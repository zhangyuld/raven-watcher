/** Deliver one task event through the desktop pet or the native notification center. */
function createTaskNotifier({ Notification, title, getPet, available, onError }) {
  const seen = new Set()
  const visible = new Set()
  const labels = { approval: '有任务等待审批', completed: '对话回复已完成', failed: '任务执行失败' }

  /** Validate the event and suppress replays on the same desktop. */
  async function notify(scope, value, open) {
    const validId = id => typeof id === 'string' && /^[a-z0-9_-]{1,64}$/i.test(id)
    if (!available() || !Object.hasOwn(labels, value?.status) || !validId(value.run) ||
        !validId(value.conversation) || (value.status === 'approval' && !validId(value.approval))) return
    const key = JSON.stringify([scope, value.run, value.status, value.approval])
    if (seen.has(key)) return
    seen.add(key)
    if (seen.size > 512) seen.delete(seen.values().next().value)
    try {
      if (await getPet()?.notifyTask(value.status) || !available() || !Notification.isSupported()) return
      const notice = new Notification({ title, body: labels[value.status] })
      visible.add(notice)
      const release = () => visible.delete(notice)
      notice.once('close', release)
      notice.once('failed', release)
      notice.once('click', () => {
        release()
        Promise.resolve().then(() => open(value.conversation)).catch(onError)
      })
      notice.show()
    } catch (error) { onError(error) }
  }
  return notify
}

module.exports = { createTaskNotifier }
