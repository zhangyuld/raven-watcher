"""Validated ZIP interchange with previews, scoped merges and pre-restore backups."""
from __future__ import annotations
import hashlib
import io
import json
import os
import time
import zipfile
import zlib
from uuid import uuid4
from typing import TYPE_CHECKING
from app.contracts import PersonaProfile, Settings
from app.infrastructure.storage import now
from app.modules.cognition.contracts import MemoryInput, QualitySnapshot
from app.modules.cognition.retention import GraphRetention
from app.modules.memory.contracts import RestoreInput
from app.modules.memory.files import encoded, render

if TYPE_CHECKING:
    from app.modules.memory.service import MemoryService

MAX_ARCHIVE = 50 * 1024 * 1024
MAX_UNCOMPRESSED = 100 * 1024 * 1024


class MemoryArchives:
    """Never extract archive paths; accept only bounded structured memory records."""

    def __init__(self, memory: MemoryService) -> None:
        """Keep preview state process-local, short-lived and separate from canonical memory."""
        self.memory = memory
        self.previews: dict[str, tuple[float, dict]] = {}

    def package(self, owners: list[str] | None = None) -> bytes:
        """Export plain canonical data and audit events; vectors and credentials are intentionally absent."""
        self.memory.sync()
        records = [r for r in self.memory.records() if owners is None or r['persona_id'] in owners]
        identities = {r['id'] for r in records}
        journal = [r for r in self.memory.journal() if r['record_id'] in identities]
        personas = [p for p in self.memory.personas() if owners is None or p['id'] in owners]
        payload = {'records':records,'journal':journal,'personas':personas}
        raw = encoded(payload).encode()
        files=render(records,personas,journal)
        if len(raw) + sum(len(text.encode()) for text in files.values()) + 1000 > MAX_UNCOMPRESSED:
            raise ValueError('记忆数据过大，请按人格分别导出')
        target = io.BytesIO()
        with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('manifest.json',encoded({'format':'raven-memory-archive','version':1,'created_at':now(),'sha256':hashlib.sha256(raw).hexdigest()}))
            archive.writestr('data.json',raw)
            for relative,text in files.items():
                archive.writestr('files/'+relative,text)
        data=target.getvalue()
        if len(data)>MAX_ARCHIVE:
            raise ValueError('记忆备份超过50MB，请按人格分别导出')
        return data

    def validate(self, data: bytes) -> dict:
        """Validate compressed size, format, checksum and every canonical row before previewing."""
        if len(data) > MAX_ARCHIVE:
            raise ValueError('恢复文件不能超过50MB')
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
                if len(names) > 300 or len(set(names)) != len(names) or sum(i.file_size for i in archive.infolist()) > MAX_UNCOMPRESSED:
                    raise ValueError('恢复文件结构或解压大小无效')
                manifest = json.loads(archive.read('manifest.json'))
                raw = archive.read('data.json')
            if manifest.get('format') != 'raven-memory-archive' or manifest.get('version') != 1 or hashlib.sha256(raw).hexdigest() != manifest.get('sha256'):
                raise ValueError('恢复文件格式、版本或校验值无效')
            payload = json.loads(raw)
            if not isinstance(payload.get('records'),list) or len(payload['records']) > 10000 or not isinstance(payload.get('personas'),list) or len(payload['personas']) > 50:
                raise ValueError('恢复文件记录数无效')
            seen = set()
            for person in payload['personas']:
                PersonaProfile(id=person['id'],name=person['name'])
            if len({p['id'] for p in payload['personas']})!=len(payload['personas']):
                raise ValueError('恢复文件人格标识重复')
            for item in payload['records']:
                if not isinstance(item['id'],str) or not 1 <= len(item['id']) <= 150 or item['id'] in seen or item['kind'] not in {'memory','summary'} or type(item['version']) is not int or not 1 <= item['version'] <= 1000000000 or type(item['deleted']) is not bool or not isinstance(item['persona_id'],str) or len(item['persona_id']) > 80:
                    raise ValueError('恢复记录标识或版本无效')
                seen.add(item['id'])
                value = item['payload']
                if value.get('persona_id','') != item['persona_id']:
                    raise ValueError('恢复记录人格归属不一致')
                if any(not isinstance(value.get(key),str) or len(value[key])>80 for key in ('created_at','updated_at')):
                    raise ValueError('恢复记录时间无效')
                if item['kind'] == 'memory':
                    if type(value.get('retained', False)) is not bool: raise ValueError('长久保留标记无效')
                    if value.get('quality') is not None: QualitySnapshot.model_validate(value['quality'])
                    MemoryInput.model_validate({key:value[key] for key in ('category','key','content','expires_at')} | {'persona_id':item['persona_id']})
                    if value.get('status') not in {'confirmed','superseded','expired'}:
                        raise ValueError('只能恢复正式记忆')
                    if not isinstance(value.get('sources'),list) or not value['sources'] or len(value['sources']) > 1000:
                        raise ValueError('记忆缺少来源或来源过多')
                    for source in value['sources']:
                        if any(not isinstance(source.get(key),str) for key in ('kind','origin_id','title','text','locator','created_at')) or len(source['text']) > 200000:
                            raise ValueError('记忆来源无效')
                else:
                    if not isinstance(value.get('text'),str) or not 1 <= len(value['text']) <= 4000 or not isinstance(value.get('source_ids'),list) or len(value['source_ids'])>1000 or any(not isinstance(x,str) for x in value['source_ids']) or not isinstance(value.get('conversation_id'),str):
                        raise ValueError('会话摘要无效')
                if any(not isinstance(item.get(key),str) for key in ('updated_at',)):
                    raise ValueError('恢复记录时间无效')
            journal = payload.get('journal',[])
            if not isinstance(journal,list) or len(journal)>100000 or any(not isinstance(e,dict) or not isinstance(e.get('record_id'),str) or e.get('record_id') not in seen or not isinstance(e.get('persona_id',''),str) or len(e.get('persona_id',''))>80 or not isinstance(e.get('payload'),dict) for e in journal):
                raise ValueError('变更日志无效')
            return payload
        except (ValueError,KeyError,TypeError,AttributeError,zipfile.BadZipFile,RuntimeError,OverflowError,NotImplementedError,zlib.error) as error:
            raise ValueError('无法读取记忆恢复包，请使用渡鸦导出的有效ZIP文件') from error

    def preview(self, data: bytes) -> dict:
        """Report matching IDs and owners without mutating personas, facts or vectors."""
        payload = self.validate(data)
        self.previews = {key:entry for key,entry in self.previews.items() if entry[0]>time.monotonic()-1800}
        if len(self.previews)>=3:
            self.previews.pop(next(iter(self.previews)))
        identity = uuid4().hex
        self.previews[identity]=(time.monotonic(),payload)
        local={r['id']:r for r in self.memory.records()}
        counts={'new':0,'updated':0,'conflicts':0,'deleted':0,'skipped':0}
        for item in payload['records']:
            old=local.get(item['id'])
            counts['deleted'] += int(item['deleted'])
            if not old:
                counts['new'] += 1
            elif old['persona_id']!=item['persona_id']:
                counts['conflicts'] += 1
            elif old['deleted'] or old['version']>item['version']:
                counts['skipped'] += 1
            elif old['version']==item['version'] and encoded(old['payload'])!=encoded(item['payload']):
                counts['conflicts'] += 1
            elif old['version']<item['version']:
                counts['updated'] += 1
            else:
                counts['skipped'] += 1
        names={p['id']:p['name'] for p in payload['personas']}
        owners=[{'id':owner,'name':names.get(owner,owner or '用户通用记忆'),'count':sum(r['persona_id']==owner for r in payload['records'])} for owner in sorted({r['persona_id'] for r in payload['records']})]
        return {'preview_id':identity,'owners':owners,'counts':counts,'total':len(payload['records']),'personas':self.memory.personas()}

    def restore(self, request: RestoreInput) -> dict:
        """Merge validated versions inside one transaction and never resurrect local tombstones."""
        preview = self.previews.get(request.preview_id)
        if not preview or time.monotonic()-preview[0]>1800:
            raise ValueError('恢复预览已过期，请重新选择文件')
        if self.memory.index_task and not self.memory.index_task.done() or any(not t.done() for t in self.memory.cognition.tasks.values()):
            raise ValueError('请先等待或停止记忆索引、提取任务后恢复')
        payload=preview[1]
        settings=self.memory.cognition.preferences.get()
        profiles=list(settings.personas)
        available={p.id for p in profiles}
        archived_names={p['id']:p['name'] for p in payload['personas']}
        mapping={}
        for owner in {r['persona_id'] for r in payload['records']}:
            destination=request.mapping.get(owner,owner)
            if destination and destination not in available:
                if not request.create_personas:
                    raise ValueError('存在缺失人格，请指定归属或选择创建缺失人格')
                profiles.append(PersonaProfile(id=destination,name=archived_names.get(owner,'恢复的人格'),assistant_name=archived_names.get(owner,'恢复的人格')))
                available.add(destination)
            mapping[owner]=destination
        updated=Settings.model_validate({**settings.model_dump(),'personas':[p.model_dump() for p in profiles]})
        # A reviewable portable backup is mandatory before any canonical mutations.
        backup=self.memory.directory/'backups'/f'before-restore-{uuid4().hex}.zip'
        backup.parent.mkdir(parents=True,exist_ok=True)
        try:
            with backup.open('wb') as stream:
                stream.write(self.package())
                stream.flush(); os.fsync(stream.fileno())
        except OSError as error:
            raise ValueError('恢复前备份写入失败，未修改记忆；请检查磁盘空间和目录权限') from error
        db,repo=self.memory.db,self.memory.cognition.repo
        local={r['id']:r for r in self.memory.records()}
        restored,skipped=0,0
        with repo.transaction():
            db.execute("INSERT OR REPLACE INTO documents VALUES ('settings',?)",(encoded(updated.model_dump()),))
            for item in payload['records']:
                owner=mapping[item['persona_id']]
                identity=item['id'] if owner==item['persona_id'] else 'restored-'+hashlib.sha256(encoded([item['id'],owner]).encode()).hexdigest()
                old=local.get(identity)
                if old and (old['persona_id']!=owner or old['deleted'] or old['version']>=item['version']):
                    skipped+=1
                    continue
                value={**item['payload'],'id':identity,'persona_id':owner}
                if item['kind']=='memory':
                    if repo.find(identity) and repo.find(identity)['kind']!='memory':
                        raise ValueError('恢复标识与现有图谱冲突')
                    if item['deleted']:
                        if repo.find(identity):
                            repo.remove_record(identity)
                        repo.protect('memory',value,identity,'deleted')
                    else:
                        fields={key:value[key] for key in ('category','key','content','expires_at','persona_id')}
                        if repo.find(identity):
                            repo.remove_record(identity)
                        db.execute('INSERT INTO cognition_facts (id,kind,value,status,created_at,updated_at) VALUES (?,?,?,?,?,?)',(identity,'memory',encoded(fields),value['status'],value.get('created_at',now()),value.get('updated_at',now())))
                        for source in value['sources']:
                            restored_source={key:source[key] for key in ('origin_id','title','text','locator')}
                            restored_source['kind']='archive'
                            restored_source['locator']=source['kind']+' · '+source['locator']
                            repo.attach(identity,repo.evidence(restored_source))
                        if value.get('quality') is not None: self.memory.cognition.governance.store(identity, QualitySnapshot.model_validate(value['quality']).model_dump())
                        repo.protect('memory',fields,identity,'locked')
                        if value.get('retained'): GraphRetention(repo).set('memory',identity,True,reconcile=False)
                        repo.audit(identity,'memory','restored',old['payload'] if old else {},fields,{'kind':'archive','origin_id':item['id']})
                elif item['deleted']:
                    db.execute('DELETE FROM memory_summaries WHERE id=?',(identity,))
                else:
                    db.execute('INSERT OR REPLACE INTO memory_summaries VALUES (?,?,?,?,?,?,?,?,1)',(identity,owner,value['conversation_id'],value['text'],encoded(value['source_ids']),0,value.get('created_at',now()),value.get('updated_at',now())))
                db.execute('INSERT OR REPLACE INTO memory_records (id,kind,persona_id,version,deleted,payload,updated_at) VALUES (?,?,?,?,?,?,?)',(identity,item['kind'],owner,item['version'],int(item['deleted']),encoded(value),item['updated_at']))
                db.execute('INSERT INTO memory_journal VALUES (?,?,?,?,?,?,?)',(uuid4().hex,identity,'restored-deletion' if item['deleted'] else 'restored',item['version'],owner,encoded(value),now()))
                restored+=1
            # Preserve archive history without trusting its identifiers as SQL or paths.
            archived_owners={r['id']:r['persona_id'] for r in payload['records']}
            for event in payload.get('journal',[]):
                source_owner=archived_owners[event['record_id']]
                owner=mapping[source_owner]
                identity='archive-'+hashlib.sha256(encoded(event).encode()).hexdigest()
                record_id=event['record_id'] if owner==source_owner else 'restored-'+hashlib.sha256(encoded([event['record_id'],owner]).encode()).hexdigest()
                db.execute('INSERT OR IGNORE INTO memory_journal VALUES (?,?,?,?,?,?,?)',(identity,record_id,'archive-history',1,owner,encoded(event.get('payload',{})),now()))
        self.memory.sync()
        self.previews.pop(request.preview_id,None)
        return {'restored':restored,'skipped':skipped,'backup':str(backup),'message':'恢复完成，记忆原文已保存；可手动重建向量索引'}
