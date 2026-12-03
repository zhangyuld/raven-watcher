"""Durable sequential historical extraction and failed-task retry with explicit scope."""
from __future__ import annotations
import asyncio
import hashlib
from uuid import uuid4
from app.infrastructure.storage import now
from typing import TYPE_CHECKING
from app.modules.cognition.contracts import ExtractionInput, BatchInput
if TYPE_CHECKING:
    from app.modules.cognition.service import CognitionService


class ExtractionBatches:
    """Keep queue progress across navigation; restart never resumes billable work implicitly."""

    def __init__(self, service: CognitionService) -> None:
        """Recover persisted runs as interrupted without replaying requests."""
        self.service = service
        self.task = None
        self.child = ''
        for item in self.list():
            if item['status'] in ('pending', 'running'):
                item['status'] = 'interrupted'; self.save(item)

    def list(self) -> list[dict]:
        """Read recent batches with bounded errors and no model/source text."""
        return self.service.storage.document('cognition_batches', {}).get('items', [])

    def save(self, item: dict) -> None:
        """Persist progress after each completed source."""
        values = [entry for entry in self.list() if entry['id'] != item['id']]
        self.service.storage.save_document('cognition_batches', {'items': [item, *values][:20]})

    def start(self, value: BatchInput) -> dict:
        """Reserve one bounded queue; never clear previously stored facts."""
        if self.task and not self.task.done(): raise ValueError('已有批量提取正在运行，请先停止')
        queue = []
        if value.retry_failed:
            latest = {}
            for row in self.service.db.execute('SELECT * FROM cognition_jobs ORDER BY rowid DESC'):
                latest.setdefault((row['mode'],row['source_kind'],row['source_id']),dict(row))
            for row in latest.values():
                if row['mode'] in value.modes and row['status'] in ('failed','interrupted') and row['source_id'] and (not value.job_ids or row['id'] in value.job_ids): queue.append({'mode':row['mode'],'source_kind':row['source_kind'],'source_id':row['source_id'],'retry_id':row['id']})
        else:
            for conversation_id in value.conversation_ids:
                if not self.service.storage.conversation(conversation_id): raise ValueError('选中的对话已删除')
                for row in self.service.db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user' AND trim(content)!='' ORDER BY rowid", (conversation_id,)):
                    for mode in value.modes: queue.append({'mode':mode,'source_kind':'message','source_id':row['id']})
        unique = {(item['mode'],item['source_kind'],item['source_id']):item for item in queue}
        queue = list(unique.values())
        if len(queue) > 10000: raise ValueError('单批最多10000项，请减少选中的对话')
        if not queue: raise ValueError('没有可处理的用户消息或失败任务')
        item = {'id':uuid4().hex,'created_at':now(),'status':'pending','total':len(queue),'completed':0,'failed':0,'skipped':0,'errors':[]}
        self.save(item)
        self.task = asyncio.create_task(self.run(item,queue,value.force))
        return item

    async def run(self, item: dict, queue: list[dict], force: bool) -> None:
        """Await each source and respect existing source consent, deduplication and cancellation."""
        item['status']='running'; self.save(item)
        try:
            for entry in queue:
                await asyncio.sleep(0)
                try:
                    source = self.service.repo.source(entry['source_kind'],entry['source_id'])
                    signature = '|'.join((entry['mode'],entry['source_kind'],entry['source_id']))
                    fingerprint = hashlib.sha256(source['text'].encode()).hexdigest()
                    previous = self.service.storage.document('cognition_success', {})
                    if not force and 'retry_id' not in entry and previous.get(signature) == fingerprint:
                        item['skipped']+=1; self.save(item); continue
                    if 'retry_id' in entry: job = self.service.retry(entry['retry_id'])
                    else: job = self.service.start(ExtractionInput(**entry))
                    self.child=job['id']
                    if entry['source_kind']=='message':
                        reply = self.service.db.execute("SELECT a.id FROM messages a JOIN messages u ON u.conversation_id=a.conversation_id WHERE u.id=? AND a.role='assistant' AND a.rowid>u.rowid AND a.rowid<COALESCE((SELECT min(n.rowid) FROM messages n WHERE n.conversation_id=u.conversation_id AND n.role='user' AND n.rowid>u.rowid),9223372036854775807) ORDER BY a.rowid LIMIT 1",(entry['source_id'],)).fetchone()
                        if reply:
                            with self.service.db: self.service.db.execute('INSERT OR REPLACE INTO message_extractions(message_id,mode,job_id) VALUES (?,?,?)',(reply[0],entry['mode'],job['id']))
                    await self.service.tasks[job['id']]
                    outcome=self.service.job(job['id'])
                    if outcome['status']=='completed': item['completed']+=1
                    else: raise ValueError(outcome['error'] or '提取未完成')
                except ValueError as error:
                    # Consent revocation is skipped instead of bypassed by a historical batch.
                    if '未允许记忆' in str(error): item['skipped']+=1
                    else:
                        item['failed']+=1
                        item['errors']=(item['errors']+[{'source_id':entry['source_id'],'mode':entry['mode'],'error':str(error)[:500]}])[-50:]
                finally: self.child=''
                self.save(item)
            item['status']='completed'; self.save(item)
        except asyncio.CancelledError:
            item['status']='cancelled'; self.save(item); raise
        except Exception:
            item['status']='failed'; item['errors'].append({'error':'批量任务异常中断，可重试失败项'}); self.save(item)

    async def close(self) -> None:
        """Cancel both the queue and its current child request before returning."""
        if self.task and not self.task.done():
            if self.child: await self.service.cancel(self.child)
            self.task.cancel(); await asyncio.gather(self.task,return_exceptions=True)
