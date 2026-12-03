/** Content-based source watching tolerates repeated Windows events and atomic editor saves. */
import { watch } from 'node:fs'
import { readdir, readFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import path from 'node:path'

/** Source-only restart policy excludes tool output, caches and generated artifacts. @param {string} filename */
export function isRestartSource(filename) {
  const name = filename.replaceAll('\\', '/')
  if (name.split('/').some(part => /^(?:__pycache__|node_modules|\.cache|logs?|output|generated|workspaces|\.git)$/i.test(part))) return false
  return /^desktop\/.*\.(?:cjs|mjs|js)$/i.test(name) || /^backend\/app\/.*\.py$/i.test(name) || name === 'backend/app/features.json' || /^tools\/.*\.py$/i.test(name) || name === 'tools/tools.json'
}

/** @typedef {{path: string, type: 'added' | 'changed' | 'deleted', before?: string, after?: string}} SourceChange */
/** Start one debounced inventory; changes are emitted only when bytes actually differ.
 * @param {{root: string, onChanges: (changes: SourceChange[]) => void, onError: (error: Error) => void, delay?: number}} options
 */
export async function watchSources({ root, onChanges, onError, delay = 350 }) {
  const folders = ['desktop', 'backend/app', 'tools']
  let closed = false, scanning = false, pending = false, timer
  let baseline = new Map()
  const watchers = []
  /** Hash the bounded source inventory, ignoring files removed during an atomic save. */
  async function inventory() {
    const result = new Map()
    /** Visit source directories without descending into runtime folders or symlinks. @param {string} folder */
    async function visit(folder) {
      let entries
      try { entries = await readdir(path.join(root, folder), { withFileTypes: true }) }
      catch (error) { if (error.code === 'ENOENT') return; throw error }
      for (const entry of entries) {
        const filename = `${folder}/${entry.name}`
        if (entry.isDirectory()) {
          if (!/^(?:__pycache__|node_modules|\.cache|logs?|output|generated|workspaces|\.git)$/i.test(entry.name)) await visit(filename)
        } else if (entry.isFile() && isRestartSource(filename)) {
          try { result.set(filename, createHash('sha256').update(await readFile(path.join(root, filename))).digest('hex')) }
          catch (error) { if (error.code !== 'ENOENT') throw error }
        }
      }
    }
    await Promise.all(folders.map(visit))
    return result
  }
  /** Compare a stable inventory; serialize overlapping scans rather than dropping events. */
  async function scan() {
    if (closed) return
    if (scanning) { pending = true; return }
    scanning = true
    try {
      const next = await inventory()
      /** @type {SourceChange[]} */
      const changes = []
      for (const [filename, hash] of next) if (baseline.get(filename) !== hash) changes.push({ path: filename, type: baseline.has(filename) ? 'changed' : 'added', before: baseline.get(filename)?.slice(0,16), after: hash.slice(0,16) })
      for (const filename of baseline.keys()) if (!next.has(filename)) changes.push({ path: filename, type: 'deleted', before: baseline.get(filename)?.slice(0,16) })
      baseline = next
      if (!closed && changes.length) onChanges(changes.sort((a, b) => a.path.localeCompare(b.path)))
    } catch (error) { if (!closed) onError(error) }
    finally { scanning = false; if (pending && !closed) { pending = false; schedule() } }
  }
  /** Collapse noisy save bursts before comparing content. */
  function schedule() { clearTimeout(timer); timer = setTimeout(() => { void scan() }, delay) }
  try {
    baseline = await inventory()
    for (const folder of folders) {
      const watcher = watch(path.join(root, folder), { recursive: true }, (event, filename) => { if (event === 'rename' || !filename || isRestartSource(`${folder}/${filename}`)) schedule() })
      watcher.on('error', onError); watchers.push(watcher)
    }
    schedule()
    return { close() { closed = true; clearTimeout(timer); for (const watcher of watchers) watcher.close() } }
  } catch (error) { for (const watcher of watchers) watcher.close(); throw error }
}
