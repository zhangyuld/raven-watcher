"""Authenticated cognition endpoints mounted under the existing local API."""

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from typing import Literal
from app.modules.cognition.contracts import Preferences, MemoryInput, RelationInput, ReviewInput, MergeInput, ExtractionInput, BatchInput, MaintenanceSettings, QualityUpdate
from app.modules.cognition.service import CognitionService
from app.modules.cognition.contracts import RetentionInput, GraphImportConfirmation
from app.modules.cognition.retention import GraphRetention
from app.modules.cognition.interchange import GraphInterchange
from app.modules.cognition.scope_management import ScopeManagement
from app.modules.cognition.contracts import EntityEditInput, RecallScopeInput
from app.modules.cognition.contracts import FactBatchInput
from app.modules.cognition.operations import FactBatchOperations
from app.modules.cognition.memory_interchange import MemoryInterchange


def cognition_router(service: CognitionService) -> APIRouter:
    """Keep memory/graph validation and lifecycle in their owning module."""
    router = APIRouter(prefix="/cognition")
    retention = GraphRetention(service.repo)
    interchange = GraphInterchange(service.repo)
    memory_interchange = MemoryInterchange(service)
    scope_management = ScopeManagement(service)

    @router.get('/memory-import/template')
    async def memory_template() -> Response:
        """Download a current-account memory template with exact owner hints."""
        return Response(memory_interchange.template(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="raven-memory-template.xlsx"'})

    @router.post('/memory-import/preview')
    async def memory_import_preview(request: Request) -> dict:
        """Bound input before parsing one workbook without changing memory records."""
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 2 * 1024 * 1024: raise ValueError('文件不能超过2MB')
        return memory_interchange.preview(bytes(data))

    @router.post('/memory-import/confirm')
    async def memory_import_confirm(value: GraphImportConfirmation) -> dict:
        """Publish only memory rows from a live unchanged preview."""
        return memory_interchange.confirm(value.preview_id)

    @router.post('/facts/batch')
    async def fact_batch(value: FactBatchInput) -> dict:
        """Mutate only explicitly confirmed current-page identities within this account."""
        return await FactBatchOperations(service).apply(value)

    @router.get('/recall-scopes')
    async def recall_scopes(kind: Literal['entity', 'relation', 'library', 'document'], query: str = Query('', max_length=200), page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), unassigned: bool = False) -> dict:
        """Expose explicit persona classification without guessing ownership."""
        return scope_management.list(kind, query, page, page_size, unassigned)

    @router.put('/recall-scopes')
    async def assign_recall_scopes(value: RecallScopeInput) -> dict:
        """Classify a validated batch under the existing authenticated account."""
        return scope_management.assign(value.kind, value.identities, value.owners, value.inherit)

    @router.post('/recall-scopes/preview')
    async def preview_recall_scopes() -> dict:
        """Preview source-based legacy graph assignments without saving them."""
        return scope_management.preview()

    @router.post('/recall-scopes/confirm')
    async def confirm_recall_scopes(value: GraphImportConfirmation) -> dict:
        """Accept only a live, unchanged provenance-based scope preview."""
        return scope_management.confirm(value.preview_id)

    @router.get('/import/template')
    async def graph_template() -> Response:
        """Download an editable template without including account data."""
        return Response(interchange.template(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="raven-graph-template.xlsx"'})

    @router.post('/import/preview')
    async def preview_import(request: Request) -> dict:
        """Bound upload memory before validating a workbook without mutations."""
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 2 * 1024 * 1024:
                raise ValueError('文件不能超过2MB')
        return interchange.preview(bytes(data))

    @router.post('/import/confirm')
    async def confirm_import(value: GraphImportConfirmation) -> dict:
        """Import only rows approved through a live preview."""
        return interchange.confirm(value.preview_id)

    @router.put('/retention/{kind}/{identity}')
    async def retain(kind: Literal['memory', 'entity', 'relation'], identity: str, value: RetentionInput) -> dict:
        """Retain graph facts independently of their original conversation."""
        result = retention.set(kind, identity, value.enabled)
        if service.memory: service.memory.sync()
        return result

    @router.get('/facts/{kind}/{identity}')
    async def fact_detail(kind: Literal['entity', 'relation'], identity: str) -> dict:
        """Refresh details selected outside current graph or list pages."""
        service.repo.reconcile()
        return service.repo.get(identity, kind)

    @router.get("/messages/{message_id}/extractions")
    async def message_extractions(message_id: str) -> dict:
        """Load one reply's extraction popover independently from its completed answer stream."""
        return service.message_extractions(message_id)

    @router.get("/messages/{message_id}/extractions/{identity}/diagnostic")
    async def message_diagnostic(message_id: str, identity: str) -> dict:
        """Expose diagnostics only for a failed job attached to this reply."""
        jobs = service.message_extractions(message_id)["items"]
        if not any(job["id"] == identity and job["status"] == "failed" for job in jobs):
            raise ValueError("该回复没有对应的失败提取记录")
        return service.diagnostic(identity)

    @router.get("/settings")
    async def settings() -> dict:
        """Load retrieval switches and global extraction consent."""
        return service.settings()

    @router.put("/settings")
    async def save_settings(value: Preferences) -> dict:
        """Save explicit switches; disabling extraction stops pending automatic writes."""
        service.storage.save_document("cognition", value.model_dump())
        if not value.automatic_memory:
            await service.stop_automatic(mode="memory")
        if not value.automatic_graph:
            await service.stop_automatic(mode="graph")
        return service.settings()

    @router.get("/memories")
    async def memories(query: str = Query("", max_length=500), status: str = "", area: str = "all", persona_id: str = Query('__all__',max_length=80), page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)) -> dict:
        """List memory candidates and history."""
        return service.repo.list("memory", query, status, area, persona_id, page, page_size)

    @router.post("/memories")
    async def create_memory(value: MemoryInput) -> dict:
        """Create a manual assertion, retaining conflicts for review."""
        return service.repo.save("memory", value.model_dump())

    @router.put("/memories/{identity}")
    async def update_memory(identity: str, value: MemoryInput) -> dict:
        """Correct memory contents and invalidate old derived evidence."""
        return service.repo.save("memory", value.model_dump(), identity)

    @router.get("/entities")
    async def entities(query: str = Query("", max_length=500), status: str = "", area: str = "all", page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), eligible: bool = False, exclude_id: str = Query("", max_length=80), owner_scope: str = Query("", max_length=88, pattern=r"^(?:|shared|unassigned|persona:.+)$")) -> dict:
        """List graph nodes including pending aliases."""
        return service.repo.list("entity", query, status, area, page=page, page_size=page_size, eligible=eligible, exclude_id=exclude_id, owner_scope=owner_scope)

    @router.get('/entities/{identity}')
    async def entity(identity: str) -> dict:
        """Resolve a saved picker value even when it lies outside the current options page."""
        service.repo.reconcile()
        return service.repo.get(identity, 'entity')

    def save_entity(value: EntityEditInput, identity: str = '') -> dict:
        """Validate explicit owners before saving the scope and entity together."""
        owners = value.scope_owners if 'scope_owners' in value.model_fields_set else None
        if owners and set(owners) - {profile.id for profile in service.preferences.get().personas}:
            raise ValueError('所选人格已删除，请重新选择')
        return service.repo.save("entity", value.model_dump(exclude={'scope_owners'}), identity, scope_owners=owners)

    @router.post("/entities")
    async def create_entity(value: EntityEditInput) -> dict:
        """Create an explicit user-confirmed graph node."""
        return save_entity(value)

    @router.put("/entities/{identity}")
    async def update_entity(identity: str, value: EntityEditInput) -> dict:
        """Edit names and aliases without silently merging duplicates."""
        return save_entity(value, identity)

    @router.post("/entities/{identity}/merge-preview")
    async def merge_preview(identity: str, value: MergeInput) -> dict:
        """Preview entity compatibility and relationship changes."""
        return service.repo.merge_preview(identity, value.target_id, tuple(value.source_ids))

    @router.post("/entities/{identity}/merge")
    async def merge(identity: str, value: MergeInput) -> dict:
        """Merge confirmed nodes and their evidence."""
        service.repo.merge(identity, value.target_id, tuple(value.source_ids), value.align_scope)
        return {"saved": True}

    @router.get("/relations")
    async def relations(query: str = Query("", max_length=500), status: str = "", area: str = "all", page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), entity_id: str = Query('', max_length=80), owner_scope: str = Query("", max_length=88, pattern=r"^(?:|shared|unassigned|persona:.+)$")) -> dict:
        """List relationships with dates and evidence."""
        return service.repo.list("relation", query, status, area, page=page, page_size=page_size, entity_id=entity_id, owner_scope=owner_scope)

    @router.post("/relations")
    async def create_relation(value: RelationInput) -> dict:
        """Connect two confirmed entities."""
        return service.repo.save("relation", value.model_dump())

    @router.put("/relations/{identity}")
    async def update_relation(identity: str, value: RelationInput) -> dict:
        """Correct endpoints, predicate or validity interval."""
        return service.repo.save("relation", value.model_dump(), identity)

    @router.post("/review/{kind}/{identity}")
    async def review(kind: str, identity: str, value: ReviewInput) -> dict:
        """Apply a user review decision; model output cannot call this endpoint."""
        service.repo.review(kind, identity, value.action)
        return {"saved": True}

    @router.post("/review-all/{mode}")
    async def review_all(mode: Literal["memory", "graph"]) -> dict:
        """Confirm existing candidates only after an explicit bulk-review action."""
        return service.review_all(mode)

    @router.delete("/facts/{kind}/{identity}")
    async def delete(kind: str, identity: str) -> dict:
        """Forget the selected assertion and unsupported descendants."""
        service.repo.delete(kind, identity)
        await service.reconcile()
        return {"deleted": True}

    @router.get("/graph")
    async def graph(query: str = Query("", max_length=500)) -> dict:
        """Read every valid node and relationship for the canvas, independently from list pages."""
        return service.repo.canvas_graph(query)

    @router.get("/sources")
    async def sources() -> list[dict]:
        """Offer explicit eligible sources, excluding assistant messages."""
        service.repo.reconcile()
        return service.repo.sources()

    @router.post("/extractions")
    async def extract(value: ExtractionInput) -> dict:
        """Start one background candidate extraction."""
        return service.start(value)

    @router.get("/extractions")
    async def extractions() -> list[dict]:
        """Recover recent job progress after navigation."""
        return service.jobs()

    @router.post("/extractions/{identity}/cancel")
    async def cancel(identity: str) -> dict:
        """Stop a selected upstream request."""
        return await service.cancel(identity)

    @router.post("/extractions/{identity}/retry")
    async def retry(identity: str) -> dict:
        """Retry only terminal work against its still-live source."""
        return service.retry(identity)

    @router.post('/messages/{message_id}/extractions/{mode}')
    async def retry_message(message_id: str, mode: Literal['memory','graph']) -> dict:
        """Explicitly retry the source for a single reply popover."""
        return service.retry_message(message_id, mode)

    @router.get('/extractions/{identity}/diagnostic')
    async def diagnostic(identity: str) -> dict:
        """Read private failure details only on demand."""
        return service.diagnostic(identity)

    @router.post('/extractions/{identity}/reparse')
    async def reparse(identity: str) -> dict:
        """Revalidate a saved response locally without model generation."""
        return service.retry(identity, local=True)

    @router.get('/batch/conversations')
    async def batch_conversations() -> list[dict]:
        """List conversation identities without exposing their message text."""
        return [{'id': item['id'], 'title': item['title'], 'memory_enabled': service.storage.conversation_memory_enabled(item)} for item in service.storage.conversations()]

    @router.get('/batches')
    async def batches() -> list[dict]:
        """Recover progress without resuming billable work."""
        return service.batches.list()

    @router.post('/batches')
    async def start_batch(value: BatchInput) -> dict:
        """Start one explicitly selected sequential extraction batch."""
        return service.batches.start(value)

    @router.post('/batches/cancel')
    async def cancel_batch() -> dict:
        """Stop current queue and upstream extraction."""
        await service.batches.close()
        return {'cancelled': True}

    @router.get('/maintenance')
    async def maintenance() -> dict:
        """Read reversible archive and maintenance outcomes."""
        return service.governance.overview()

    @router.put('/maintenance/settings')
    async def maintenance_settings(value: MaintenanceSettings) -> dict:
        """Save the local maintenance schedule."""
        service.storage.save_document('cognition_maintenance_settings', value.model_dump())
        return service.governance.overview()

    @router.post('/maintenance/run')
    async def run_maintenance() -> dict:
        """Run deterministic maintenance without model calls."""
        return await service.governance.maintain(True)

    @router.post('/maintenance/restore/{identity}')
    async def restore(identity: str) -> dict:
        """Restore an archived record and protect it from automatic retirement."""
        service.governance.restore(identity)
        return {'restored': True}

    @router.put('/quality/{identity}')
    async def quality(identity: str, value: QualityUpdate) -> dict:
        """Allow the user to pin important facts independently of local scoring."""
        if not service.repo.find(identity): raise ValueError('记录不存在或已删除')
        with service.db: service.governance.store(identity, {**service.governance.read(identity),'pinned':value.pinned})
        if service.memory: service.memory.sync()
        return service.governance.read(identity)

    @router.get("/citations/{identity}")
    async def preview(identity: str) -> dict:
        """Preview only observed evidence in its original revision."""
        return service.preview(identity)

    return router
