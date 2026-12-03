/** Format local message time without weekday names; invalid legacy timestamps stay absent. */
export function formatMessageTime(value: string | undefined, current = new Date()): string {
  const date = new Date(value ?? '')
  if (Number.isNaN(date.getTime())) return ''
  const pad = (part: number): string => String(part).padStart(2, '0')
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}`
  if (date.getFullYear() === current.getFullYear() && date.getMonth() === current.getMonth() && date.getDate() === current.getDate()) return time
  const day = `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  return `${date.getFullYear() === current.getFullYear() ? '' : `${date.getFullYear()}-`}${day} ${time}`
}

/** Use whole elapsed seconds with compact Chinese units, independently of message timestamps. */
export function formatDuration(milliseconds: number): string {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000))
  if (seconds < 60) return `${seconds}秒`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}分${seconds % 60}秒`
  return `${Math.floor(seconds / 3600)}小时${Math.floor(seconds % 3600 / 60)}分${seconds % 60}秒`
}
