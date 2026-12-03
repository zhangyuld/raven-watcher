/** Open the HMR desktop and own all development resources until exit. */
import { startDevelopment } from './development.mjs'

try {
  const development = await startDevelopment({ args: process.argv.slice(2) })
  /** Closing a non-interactive parent pipe follows the same cleanup as Ctrl+C. */
  const parentClosed = () => { void development.close() }
  if (!process.stdin.isTTY) { process.stdin.on('end', parentClosed); process.stdin.resume() }
  process.exitCode = await development.closed
  process.stdin.removeListener('end', parentClosed)
  process.stdin.pause()
} catch { process.exitCode = 1 }
