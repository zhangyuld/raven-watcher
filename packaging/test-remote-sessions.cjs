/** Verify fixed expiry and durable revocation without waiting a real day or using personal data. */
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { createRemoteSessions, SESSION_SECONDS } = require('../desktop/remote-sessions.cjs')

/** Exercise disk recovery, clock boundaries, bad snapshots and serialized writes in an isolated directory. */
async function main() {
  const directory = await fs.mkdtemp(path.join(__dirname, '../.cache/remote-sessions-test-'))
  const file = path.join(directory, 'remote-sessions.json'), binding = 'a'.repeat(64)
  let stamp = 1000000000000
  const make = () => createRemoteSessions({ directory, now: () => stamp })
  try {
    let sessions = make()
    await sessions.restore(binding)
    assert.equal(SESSION_SECONDS, 86400)
    const issued = await sessions.issue(), deadline = issued.session.expires
    const raw = await fs.readFile(file, 'utf8')
    assert.equal(raw.includes(issued.token), false, 'Disk must not contain a usable session cookie')
    stamp += 13 * 3600000
    assert.equal(sessions.get(issued.token).expires, deadline, 'Use after 12 hours must succeed without extending the deadline')
    await sessions.flush()
    sessions = make(); await sessions.restore(binding)
    assert.deepEqual(sessions.get(issued.token), issued.session, 'A new host process retains expiry and CSRF')
    stamp = deadline - 1
    assert.ok(sessions.get(issued.token))
    stamp = deadline
    assert.equal(sessions.get(issued.token), undefined)
    sessions = make(); await sessions.restore(binding)
    assert.equal(sessions.get(issued.token), undefined, 'Expired records cannot revive after restart')

    const active = await sessions.issue(), second = await sessions.issue()
    await sessions.revoke(active.token)
    sessions = make(); await sessions.restore(binding)
    assert.equal(sessions.get(active.token), undefined, 'Logout is durable')
    assert.ok(sessions.get(second.token), 'Logout on one device must preserve another device')
    await sessions.reset('b'.repeat(64))
    sessions = make(); await sessions.restore('b'.repeat(64))
    assert.equal(sessions.get(second.token), undefined, 'Password change revokes every device')
    const changed = await sessions.issue()
    sessions = make(); await sessions.restore(binding)
    assert.equal(sessions.get(changed.token), undefined, 'A stale password binding cannot restore a cookie')

    await fs.writeFile(file, '{broken')
    sessions = make(); await sessions.restore(binding)
    assert.equal(sessions.get(second.token), undefined)
    const fresh = await sessions.issue()
    assert.ok(sessions.get(fresh.token), 'A corrupt session file does not require changing the access password')
    const batch = await Promise.all(Array.from({ length: 35 }, () => sessions.issue()))
    assert.equal(sessions.get(batch[0].token), undefined)
    assert.ok(sessions.get(batch.at(-1).token))
    await Promise.all([sessions.issue(), sessions.revoke(batch.at(-1).token)])
    sessions = make(); await sessions.restore(binding)
    assert.equal(sessions.get(batch.at(-1).token), undefined, 'Concurrent login cannot restore a logged-out token')
    const saved = JSON.parse(await fs.readFile(file, 'utf8'))
    assert.equal(saved.records.length, 31)
    saved.records = [{ hash: 'c'.repeat(64), csrf: 'd'.repeat(64), expires: stamp + (SESSION_SECONDS + 1) * 1000 }]
    await fs.writeFile(file, JSON.stringify(saved))
    sessions = make(); await sessions.restore(binding)
    assert.equal(JSON.parse(await fs.readFile(file, 'utf8')).records.length, 1)
    const last = await sessions.issue()
    assert.ok(sessions.get(last.token))
    assert.equal(JSON.parse(await fs.readFile(file, 'utf8')).records.length, 1, 'Implausible future records are not loaded')
    console.log('Remote sessions passed: 24-hour fixed expiry, hashed-cookie storage, restart recovery, durable per-device logout/password revocation, corrupt-file recovery, bounded concurrent writes and invalid expiry rejection.')
  } finally {
    assert.equal(path.dirname(await fs.realpath(directory)), await fs.realpath(path.join(__dirname, '../.cache')))
    await fs.rm(directory, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
