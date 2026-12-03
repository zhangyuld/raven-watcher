/** Portable envelope and crash recovery tests use only synthetic data in the workspace cache. */
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { randomBytes } = require('node:crypto')
const data = require('../desktop/data-package.cjs')
/** Exercise crypto, replacement, repeat import and pre-start crash recovery. */
async function main() {
  const root = path.resolve(__dirname,'..','.cache');await fs.mkdir(root,{recursive:true})
  const temporary = await fs.mkdtemp(path.join(root,'portable-test-'))
  try {
    const password='synthetic-password-123', credentials={default:'synthetic-model-key'}
    const sealed=data.seal(Buffer.from('synthetic zip'),credentials,password,'0.8.0')
    assert.equal(sealed.includes(Buffer.from(credentials.default)),false)
    assert.deepEqual(data.open(sealed,password,'0.8.0').credentials,credentials)
    assert.throws(()=>data.open(sealed,'incorrect-password','0.8.0'),/密码错误/)
    const altered=Buffer.from(sealed);altered[altered.length-1]^=1
    assert.throws(()=>data.open(altered,password,'0.8.0'),/损坏/)
    assert.throws(()=>data.open(sealed,password,'0.7.0'),/更新版本/)
    assert.throws(()=>data.seal(Buffer.from('x'),{},'short','0.8.0'),/密码/)
    const profile=path.join(temporary,'profile');await fs.mkdir(profile)
    await fs.writeFile(path.join(profile,'Local State'),'destination-crypto')
    await fs.writeFile(path.join(profile,'raven-watcher.sqlite3'),'old-db')
    await fs.mkdir(path.join(profile,'memory'));await fs.writeFile(path.join(profile,'memory','old'),'old-memory')
    /** Prepare a new verified-stage stand-in for filesystem-only transactional tests. */
    async function stage(label) { const folder=path.join(profile,`.migration-stage-${randomBytes(8).toString('hex')}`);await fs.mkdir(folder);await fs.writeFile(path.join(folder,'raven-watcher.sqlite3'),label);await fs.mkdir(path.join(folder,'knowledge'));await fs.writeFile(path.join(folder,'knowledge','new'),'new-data');return folder }
    const id=randomBytes(16).toString('hex')
    await assert.rejects(data.install(profile,await stage('failed-db'),id,1),/injected/)
    assert.equal(await fs.readFile(path.join(profile,'raven-watcher.sqlite3'),'utf8'),'old-db')
    assert.equal(await fs.readFile(path.join(profile,'memory','old'),'utf8'),'old-memory')
    assert.equal(await fs.stat(path.join(profile,'knowledge')).catch(()=>null),null)
    const packageId=data.inspect(sealed).metadata.id
    const backup=await data.install(profile,await stage('new-db'),randomBytes(16).toString('hex'),-1,packageId)
    assert.equal(await fs.readFile(path.join(backup,'raven-watcher.sqlite3'),'utf8'),'old-db')
    assert.equal(await fs.readFile(path.join(profile,'Local State'),'utf8'),'destination-crypto')
    assert.equal(await fs.stat(path.join(profile,'memory')).catch(()=>null),null,'absent package content must not mix with old business data')
    assert.equal(JSON.parse(await fs.readFile(path.join(profile,'.data-import-state.json'))).id,packageId)
    await data.install(profile,await stage('import-again'),randomBytes(16).toString('hex'),-1,packageId)
    // Simulate interruption after the old database moved but before replacement completed.
    const crash=randomBytes(16).toString('hex'), crashBackup=path.join(profile,`.migration-backup-${crash}`)
    await fs.mkdir(crashBackup);await fs.rename(path.join(profile,'raven-watcher.sqlite3'),path.join(crashBackup,'raven-watcher.sqlite3'))
    await data.writeJson(profile,'.migration-journal.json',{id:crash,originals:['raven-watcher.sqlite3'],incoming:['raven-watcher.sqlite3'],phase:'replacing'})
    await fs.writeFile(path.join(profile,'raven-watcher.sqlite3'),'partial')
    await data.recover(profile)
    assert.equal(await fs.readFile(path.join(profile,'raven-watcher.sqlite3'),'utf8'),'import-again')
    const member = randomBytes(16).toString('hex')
    const memberRoot = path.join(profile, 'accounts', member)
    await fs.mkdir(path.join(memberRoot, 'memory'), { recursive: true })
    await fs.writeFile(path.join(memberRoot, 'memory', 'local'), 'keep')
    await fs.mkdir(path.join(memberRoot, 'knowledge'))
    await fs.writeFile(path.join(memberRoot, 'knowledge', 'local'), 'replace')
    await fs.writeFile(path.join(memberRoot, 'raven-watcher.sqlite3'), 'member-before')
    const selection = { id: member, directories: ['knowledge'], settings: false }
    await assert.rejects(data.install(profile, await stage('member-failed'), randomBytes(16).toString('hex'), 1, packageId, false, undefined, selection), /injected/)
    assert.equal(await fs.readFile(path.join(memberRoot, 'knowledge', 'local'), 'utf8'), 'replace')
    await data.install(profile, await stage('member-after'), randomBytes(16).toString('hex'), -1, packageId, false, undefined, selection)
    assert.equal(await fs.readFile(path.join(memberRoot, 'raven-watcher.sqlite3'), 'utf8'), 'member-after')
    assert.equal(await fs.readFile(path.join(memberRoot, 'knowledge', 'new'), 'utf8'), 'new-data')
    assert.equal(await fs.readFile(path.join(memberRoot, 'memory', 'local'), 'utf8'), 'keep')
    assert.equal(await fs.readFile(path.join(profile, 'raven-watcher.sqlite3'), 'utf8'), 'import-again')
    await assert.rejects(data.owned(profile,'../outside'),/越界/)
    console.log('Portable data tests passed: encrypted secrets, wrong password/tamper/version rejection, full replacement, backup, rollback, repeated import and crash recovery.')
  } finally {
    const resolved=await fs.realpath(temporary)
    assert.equal(path.dirname(resolved),await fs.realpath(root));assert.ok(path.basename(resolved).startsWith('portable-test-'))
    await fs.rm(resolved,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error.message);process.exitCode=1})
