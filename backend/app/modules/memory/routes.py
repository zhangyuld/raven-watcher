"""Authenticated local memory maintenance, interchange and per-chat consent."""
from fastapi import APIRouter, Request
from fastapi.responses import Response
from app.infrastructure.storage import now
from app.modules.memory.contracts import MemorySettings, ConversationMemoryInput, ArchiveSelection, RestoreInput, SummaryInput, HistoryInput
from app.modules.memory.archives import MemoryArchives, MAX_ARCHIVE
from app.modules.memory.service import MemoryService


def memory_router(service: MemoryService) -> APIRouter:
    """Keep canonical memory operations independent of knowledge document scanning."""
    router=APIRouter()
    archives=MemoryArchives(service)

    @router.get('/memory/status')
    async def status() -> dict:
        """Return portable-copy health, active index compatibility and editable summaries."""
        return service.status()

    @router.put('/memory/settings')
    async def settings(value: MemorySettings) -> dict:
        """Persist the hard bounded recall allowance for future tasks."""
        service.storage.save_document('persona_memory',value.model_dump())
        return service.status()

    @router.put('/conversations/{identity}/memory')
    async def conversation_memory(identity: str,value: ConversationMemoryInput) -> dict:
        """Revoking consent cancels background extraction and future recall without deleting facts."""
        if not service.storage.conversation(identity):
            raise ValueError('会话不存在')
        if service.storage.document('settings', {}).get('cross_session_memory_enabled') is not None:
            raise ValueError('请在通用设置中调整跨会话记忆')
        with service.db:
            service.db.execute('UPDATE conversations SET memory_enabled=? WHERE id=?',(int(value.enabled),identity))
        if not value.enabled:
            await service.cognition.stop_automatic(identity)
        return service.storage.conversation(identity)

    @router.post('/memory/sync')
    async def sync() -> dict:
        """Retry pending file synchronization from canonical SQLite records."""
        service.sync_error='retry'
        service.sync()
        return service.status()

    @router.post('/memory/index/rebuild')
    async def rebuild() -> dict:
        """Explicitly send formal memory texts to the configured embedding service."""
        return service.rebuild()

    @router.post('/memory/index/cancel')
    async def cancel() -> dict:
        """Cancel staged indexing and retain the previous complete generation."""
        return await service.cancel_index()

    @router.post('/memory/export')
    async def export(value: ArchiveSelection) -> Response:
        """Download all or selected persona memory as a versioned portable ZIP."""
        return Response(archives.package(value.persona_ids),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="raven-memory.zip"'})

    @router.post('/memory/restore/preview')
    async def preview(request: Request) -> dict:
        """Bound the raw upload before parsing ZIP, never extracting caller-controlled paths."""
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>MAX_ARCHIVE:
                raise ValueError('恢复文件不能超过50MB')
        return archives.preview(bytes(data))

    @router.post('/memory/restore')
    async def restore(value: RestoreInput) -> dict:
        """Apply an explicit preview and mapping after taking a portable backup."""
        return archives.restore(value)

    @router.put('/memory/summaries/{identity}')
    async def update_summary(identity: str,value: SummaryInput) -> dict:
        """Human synopsis corrections are protected from subsequent automatic replacement."""
        with service.db:
            cursor=service.db.execute('UPDATE memory_summaries SET text=?,updated_at=?,archived=1 WHERE id=?',(value.text,now(),identity))
            if not cursor.rowcount:
                raise ValueError('摘要不存在')
        service.sync()
        return service.status()

    @router.delete('/memory/summaries/{identity}')
    async def delete_summary(identity: str) -> dict:
        """Forget a synopsis with a durable tombstone preventing automatic recreation."""
        with service.db:
            if not service.db.execute('DELETE FROM memory_summaries WHERE id=?',(identity,)).rowcount:
                raise ValueError('摘要不存在')
        service.sync()
        return service.status()

    @router.post('/memory/history')
    async def history(value: HistoryInput) -> dict:
        """Explicitly compact old messages using actual historical speaker ownership, with no model call."""
        if not any(p['id']==value.persona_id for p in service.personas()):
            raise ValueError('人格不存在')
        global_memory = service.storage.document('settings', {}).get('cross_session_memory_enabled')
        if global_memory is False:
            raise ValueError('跨会话记忆已关闭')
        sources=service.db.execute("""SELECT DISTINCT u.id,u.conversation_id,u.memory_personas FROM messages u JOIN messages a ON a.conversation_id=u.conversation_id
            JOIN conversations c ON c.id=u.conversation_id WHERE u.role='user' AND a.role='assistant' AND a.persona_id=? AND u.memory_allowed=1 AND (? OR c.memory_enabled=1)
            AND a.rowid>u.rowid AND a.rowid<COALESCE((SELECT min(n.rowid) FROM messages n WHERE n.conversation_id=u.conversation_id AND n.role='user' AND n.rowid>u.rowid),9223372036854775807) ORDER BY u.rowid""",(value.persona_id,global_memory is True)).fetchall()
        import json
        with service.db:
            for source in sources:
                owners=json.loads(source['memory_personas'])
                if value.persona_id not in owners:
                    service.db.execute('UPDATE messages SET memory_personas=? WHERE id=?',(json.dumps([*owners,value.persona_id]),source['id']))
        latest={source['conversation_id']:source for source in sources}
        for source in latest.values():
            service.summarize(source['id'], force=True)
        return service.status()

    return router
