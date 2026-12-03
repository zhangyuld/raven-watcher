"""Authenticated module-local knowledge API; no arbitrary filesystem paths."""

from fastapi import APIRouter, UploadFile, File, Query
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.contracts import LibraryInput, EmbeddingInput, ScanSettingsInput
from app.modules.knowledge.documents import MAX_FILE


def knowledge_router(service: KnowledgeService) -> APIRouter:
    """Bind one application-scoped service behind the existing authentication dependency."""
    router = APIRouter(prefix="/knowledge")

    @router.get("/folders")
    async def folders() -> dict:
        """Read owned filesystem paths and indexing readiness."""
        return service.folders.status()

    @router.put("/folders")
    async def configure_folders(value: ScanSettingsInput) -> dict:
        """Pause automatic polling without clearing existing sources or indexes."""
        service.storage.save_document("knowledge_folders", {**service.folders.options(), "enabled": value.enabled})
        return service.folders.status()

    @router.post("/folders/scan")
    async def scan_folders() -> dict:
        """Scan both roots recursively through the same path as automatic polling."""
        return await service.folders.scan(force=True)

    @router.post("/rebuild-all")
    async def rebuild_all() -> dict:
        """Explicitly authorize indexing all managed sources using the current vector model."""
        return await service.folders.rebuild_all()

    @router.post("/rebuild-all/cancel")
    async def cancel_rebuild() -> dict:
        """Stop the currently owned batch and its in-flight provider request."""
        return await service.folders.cancel_batch()

    @router.get("/embedding")
    async def configuration() -> dict:
        """Read non-secret embedding preferences."""
        return service.config()

    @router.post("/embedding/test")
    async def test(value: EmbeddingInput) -> dict:
        """Test a fixed short input without persisting a draft."""
        return await service.probe(value)

    @router.put("/embedding")
    async def save(value: EmbeddingInput) -> dict:
        """Persist a validated embedding space."""
        return await service.save_config(value)

    @router.get("/libraries")
    async def libraries() -> list[dict]:
        """List collections and default participation."""
        return service.repo.libraries()

    @router.post("/libraries")
    async def create_library(value: LibraryInput) -> dict:
        """Create an empty named collection."""
        return service.save_library(value)

    @router.put("/libraries/{identity}")
    async def update_library(identity: str, value: LibraryInput) -> dict:
        """Rename or change default participation."""
        return service.save_library(value, identity)

    @router.delete("/libraries/{identity}")
    async def delete_library(identity: str) -> dict:
        """Remove sources and indexes after cancelling owned work."""
        await service.folders.remove_library(identity)
        return {"deleted": True}

    @router.get("/libraries/{identity}/documents")
    async def documents(identity: str) -> list[dict]:
        """Read files and index compatibility."""
        return service.documents(identity)

    @router.get("/libraries/{identity}/jobs")
    async def jobs(identity: str) -> list[dict]:
        """Read durable task progress."""
        return service.jobs(identity)

    @router.post("/libraries/{identity}/documents")
    async def upload(identity: str, file: UploadFile = File()) -> dict:
        """Read at most the documented maximum before importing."""
        try:
            return await service.folders.upload(identity, file.filename or "", await file.read(MAX_FILE + 1))
        finally:
            await file.close()

    @router.post("/documents/{identity}/update")
    async def update(identity: str, file: UploadFile = File()) -> dict:
        """Stage a replacement for an explicitly selected source."""
        try:
            document = service.repo.document(identity)
            return await service.folders.upload(document["library_id"], file.filename or "", await file.read(MAX_FILE + 1), identity)
        finally:
            await file.close()

    @router.post("/documents/{identity}/rebuild")
    async def rebuild(identity: str) -> dict:
        """Rebuild the published source in the current embedding space."""
        return service.rebuild(identity)

    @router.delete("/documents/{identity}")
    async def delete_document(identity: str) -> dict:
        """Remove all source versions and invalidate historical citations."""
        await service.folders.remove_file(identity)
        return {"deleted": True}

    @router.get("/documents/{identity}/preview")
    async def preview(identity: str, offset: int = Query(default=0, ge=0, le=2000000)) -> dict:
        """Return paged extracted text."""
        return service.repo.preview(identity, offset)

    @router.get("/citations/{identity}")
    async def citation(identity: str) -> dict:
        """Resolve a retrieved chunk or report an invalidated source."""
        return service.repo.citation(identity)

    @router.post("/jobs/{identity}/cancel")
    async def cancel(identity: str) -> dict:
        """Await upstream cancellation before acknowledging stop."""
        await service.cancel(identity)
        return {"cancelled": True}

    @router.delete("/jobs/{identity}")
    async def dismiss_job(identity: str) -> dict:
        """Dismiss a finished progress entry while retaining all indexed data."""
        service.dismiss_job(identity)
        return {"hidden": True}

    @router.post("/jobs/{identity}/retry")
    async def retry(identity: str) -> dict:
        """Retry failed, interrupted or cancelled indexing."""
        return service.retry(identity)

    return router
