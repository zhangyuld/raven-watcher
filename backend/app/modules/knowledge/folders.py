"""Owned, writable knowledge folders and incremental indexing across desktop modes."""

import asyncio
import hashlib
import os
import time
import shutil
from pathlib import Path
from uuid import uuid4
from app.infrastructure.storage import now
from app.modules.knowledge.documents import EXTENSIONS, MAX_FILE, FORMAT_MESSAGE
from app.modules.knowledge.service import KnowledgeService


def owned_path(root: Path, relative: str = "") -> Path:
    """Resolve only real descendants; never traverse symlinks or directory junctions."""
    if root.is_symlink() or root.is_junction():
        raise ValueError("知识目录不能是链接或目录联接")
    target = root / relative
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("知识文件路径超出所属目录")
    current = target
    while current != root:
        if current.is_symlink() or current.is_junction():
            raise ValueError("不扫描链接或目录联接")
        current = current.parent
    return target


def write_source(target: Path, data: bytes) -> None:
    """Publish one complete file so scanning never observes half an upload."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".raven-{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


class KnowledgeFolders:
    """Reconcile filesystem sources, persisted versions and explicit whole-library rebuilding."""

    def __init__(self, service: KnowledgeService, directory: Path, resources: Path, development: bool = False) -> None:
        """Prepare per-user roots without embedding or accessing provider credentials."""
        self.service, self.storage, self.db = service, service.storage, service.db
        self.root = directory / "knowledge"
        self.builtin = resources / "knowledge" / "builtin"
        self.development_user = resources / "knowledge" / "user" if development else None
        self.lock = asyncio.Lock()
        self.watcher: asyncio.Task | None = None
        self.batch_task: asyncio.Task | None = None
        reports = self.storage.document("knowledge_scan_reports", {})
        self.report = reports.get("latest", {"scanned_at": "", "issues": [], "skipped": 0, "error": "", "counts": {}, "items": [], "detail_total": 0})
        self.last_change = reports.get("last_change")
        self.last_manual = reports.get("last_manual")
        with self.db:
            for identity, name, kind in (("system", "系统内置知识库", "system"), ("user", "用户自定义知识库", "user")):
                created = self.db.execute("INSERT OR IGNORE INTO knowledge_libraries (id,name,is_default,kind) VALUES (?,?,1,?)", (identity, name, kind)).rowcount
                if created:
                    service.repo.scopes.write('library', identity, [])
        self.ensure_directories()
        batch = self.storage.document("knowledge_batch", {})
        if batch.get("status") == "running":
            self.storage.save_document("knowledge_batch", {**batch, "status": "interrupted", "error": "上次更新被中断，请点击更新全部知识库重试"})
        service.folders = self

    @property
    def batch_running(self) -> bool:
        """Report actual batch ownership rather than stale persisted task status."""
        return bool(self.batch_task and not self.batch_task.done())

    def ensure_directories(self) -> None:
        """Assign stable folders to existing and newly created collections."""
        self.root.mkdir(parents=True, exist_ok=True)
        for library in self.service.repo.libraries():
            relative = "system" if library["kind"] == "system" else "user" if library["id"] == "user" else f"user/{library['id']}"
            path = owned_path(self.root, relative)
            path.mkdir(parents=True, exist_ok=True)
            with self.db:
                self.db.execute("UPDATE knowledge_libraries SET directory=? WHERE id=?", (str(path.resolve()), library["id"]))

    def path(self, library_id: str, relative: str = "") -> Path:
        """Resolve a managed library path without accepting arbitrary filesystem roots."""
        library = self.service.library(library_id)
        root = owned_path(self.root, "system" if library["kind"] == "system" else "user" if library_id == "user" else f"user/{library_id}")
        return owned_path(root, relative)

    async def migrate_sources(self) -> None:
        """Materialize existing database sources once while retaining their document identities."""
        rows = self.db.execute("SELECT d.* FROM knowledge_documents d LEFT JOIN knowledge_files f ON f.document_id=d.id WHERE f.document_id IS NULL").fetchall()
        for document in rows:
            version = self.db.execute("SELECT * FROM knowledge_versions WHERE document_id=? ORDER BY rowid DESC LIMIT 1", (document["id"],)).fetchone()
            if not version:
                continue
            name = Path(document["name"].replace("\\", "/")).name
            target = self.path(document["library_id"], name)
            original, attempt = Path(name), 0
            while target.exists() and hashlib.sha256(await asyncio.to_thread(target.read_bytes)).hexdigest() != version["hash"]:
                attempt += 1
                name = f"{original.stem}-{document['id'][:8]}-{attempt}{original.suffix}"
                target = self.path(document["library_id"], name)
            if not target.exists():
                await asyncio.to_thread(write_source, target, version["source"])
            with self.db:
                self.db.execute("INSERT INTO knowledge_files VALUES (?,?,?,?,?)", (document["id"], document["library_id"], name, version["hash"], version["id"]))

    def embedding_changed(self, old: dict, new: dict) -> None:
        """Pause automatic vectorization after a space switch until an explicit batch succeeds."""
        if old.get("fingerprint") and old["fingerprint"] != new["fingerprint"]:
            settings = self.options()
            self.storage.save_document("knowledge_folders", {**settings, "rebuild_required": True})

    def options(self) -> dict:
        """Read live scan preferences and the manual-rebuild gate."""
        return self.storage.document("knowledge_folders", {"enabled": True, "rebuild_required": False})

    def ready(self) -> bool:
        """Waiting for configuration or restored credentials is an ordinary non-error state."""
        if not self.service.retrieval_configured():
            return False
        try:
            config = self.service.current_config()
            _, key = self.service.connection(config)
            return bool(key)
        except ValueError:
            return False

    def sync_builtins(self, manifest: dict) -> dict:
        """Update bundled originals while preserving locally edited, added or removed sources."""
        updated = dict(manifest)
        if not self.builtin.is_dir():
            return updated
        for base, directories, files in os.walk(self.builtin, followlinks=False):
            directories[:] = [name for name in directories if not (Path(base) / name).is_symlink() and not (Path(base) / name).is_junction()]
            for name in files:
                source = Path(base) / name
                if source.suffix.lower() not in EXTENSIONS or source.is_symlink() or source.stat().st_size > MAX_FILE:
                    continue
                relative = source.relative_to(self.builtin).as_posix()
                data = source.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                target = owned_path(self.root / "system", relative)
                previous = manifest.get(relative)
                if not target.exists() and previous is None or target.is_file() and previous and hashlib.sha256(target.read_bytes()).hexdigest() == previous and digest != previous:
                    write_source(target, data)
                updated[relative] = digest
        return updated

    def sync_development_user(self, manifest: dict, force: bool = False, reserved: set[str] | None = None) -> tuple[dict, list[dict]]:
        """Copy development sources using the last actually synchronized hash as the edit baseline."""
        updated, issues = dict(manifest), []
        root = self.development_user
        if root is None or not root.exists():
            return updated, issues
        reserved = reserved or set()

        def issue(relative: str, reason: str) -> None:
            """Bound synchronization feedback without treating it as an index failure."""
            if len(issues) < 100:
                issues.append({"path": f"项目 knowledge/user/{relative}", "reason": reason})

        try:
            owned_path(root)
            for base, directories, files in os.walk(root, followlinks=False, onerror=lambda error: issue("", "部分开发目录无法读取，请检查权限")):
                directories[:] = [name for name in directories if not (Path(base) / name).is_symlink() and not (Path(base) / name).is_junction()]
                for name in files:
                    source = Path(base) / name
                    relative = source.relative_to(root).as_posix()
                    if source.suffix.lower() not in EXTENSIONS or source.is_symlink() or name.startswith((".", "~$")):
                        continue
                    if source.relative_to(root).parts[0] in reserved:
                        issue(relative, "路径属于已有自定义知识库，未从开发目录覆盖")
                        continue
                    try:
                        before = source.stat()
                        if before.st_size > MAX_FILE:
                            issue(relative, "文件超过大小限制，未从开发目录同步")
                            continue
                        if not force and time.time() - before.st_mtime < 1:
                            continue
                        data = source.read_bytes()
                        after = source.stat()
                        if (before.st_mtime_ns, before.st_size, before.st_ino) != (after.st_mtime_ns, after.st_size, after.st_ino):
                            issue(relative, "文件正在修改，等待下次开发目录同步")
                            continue
                        target = owned_path(self.root / "user", relative)
                        digest = hashlib.sha256(data).hexdigest()
                        if not target.exists():
                            write_source(target, data)
                            updated[relative] = digest
                        elif target.is_file():
                            local = hashlib.sha256(target.read_bytes()).hexdigest()
                            if local == digest:
                                updated[relative] = digest
                            elif manifest.get(relative) == local:
                                write_source(target, data)
                                updated[relative] = digest
                            else:
                                issue(relative, "同步冲突：AppData 同名文件有独立内容，已保留；请核对后手动合并，或删除目标文件再扫描")
                        else:
                            issue(relative, "目标路径不是普通文件，已保留，未从开发目录覆盖")
                    except (OSError, ValueError):
                        issue(relative, "开发目录同步失败，请检查路径、文件权限或链接后重新扫描")
        except (OSError, ValueError):
            issue("", "无法读取开发目录，未同步，请检查路径权限或目录链接")
        return updated, issues

    def inventory(self, libraries: list[dict]) -> tuple[list[tuple[str, str, Path]], list[dict], set[str], int, int]:
        """Walk each collection recursively, avoiding double imports from nested collection roots."""
        result, issues, complete = [], [], set()
        found, skipped = 0, 0
        identities = {item["id"] for item in libraries}
        for library in libraries:
            try:
                root = owned_path(self.root, "system" if library["kind"] == "system" else "user" if library["id"] == "user" else f"user/{library['id']}")
                errors = []
                for base, directories, files in os.walk(root, followlinks=False, onerror=errors.append):
                    directories[:] = [name for name in directories if not (Path(base) / name).is_symlink() and not (Path(base) / name).is_junction() and not (library["id"] == "user" and Path(base) == root and name in identities)]
                    for name in files:
                        path = Path(base) / name
                        relative = path.relative_to(root).as_posix()
                        if name.startswith(("~$", ".raven-")):
                            continue
                        found += 1
                        if path.suffix.lower() not in EXTENSIONS:
                            skipped += 1
                            if len(issues) < 100:
                                issues.append({"library_id": library["id"], "library_name": library["name"], "path": relative, "reason": "旧 DOC 请转换为 DOCX" if path.suffix.lower() == ".doc" else "不支持的格式，已跳过"})
                            continue
                        try:
                            result.append((library["id"], relative, owned_path(root, relative)))
                        except ValueError as error:
                            skipped += 1
                            if len(issues) < 100:
                                issues.append({"library_id": library["id"], "library_name": library["name"], "path": relative, "reason": str(error)})
                if not errors:
                    complete.add(library["id"])
                else:
                    issues.append({"path": library["name"], "reason": "部分目录无法读取，未判定源文件删除"})
            except (OSError, ValueError) as error:
                issues.append({"path": library["name"], "reason": str(error)[:200]})
        return result, issues[:100], complete, found, skipped

    def stage(self, library_id: str, relative: str, data: bytes) -> tuple[str, bool]:
        """Persist raw versions even without an embedding configuration; identity follows relative path."""
        digest = hashlib.sha256(data).hexdigest()
        record = self.db.execute("SELECT * FROM knowledge_files WHERE library_id=? AND path=?", (library_id, relative)).fetchone()
        identity = record["document_id"] if record else uuid4().hex
        if record and record["digest"] == digest:
            with self.db:
                self.db.execute("UPDATE knowledge_documents SET source_missing=0 WHERE id=?", (identity,))
            return identity, True
        self.service.idle_document(identity)
        version = uuid4().hex
        with self.db:
            if not record:
                self.db.execute("INSERT INTO knowledge_documents (id,library_id,name) VALUES (?,?,?)", (identity, library_id, relative))
            self.db.execute("INSERT INTO knowledge_versions (id,document_id,hash,extension,source) VALUES (?,?,?,?,?)", (version, identity, digest, Path(relative).suffix.lower(), data))
            self.db.execute("INSERT INTO knowledge_files VALUES (?,?,?,?,?) ON CONFLICT(document_id) DO UPDATE SET digest=excluded.digest,version_id=excluded.version_id", (identity, library_id, relative, digest, version))
            self.db.execute("UPDATE knowledge_documents SET source_missing=0 WHERE id=?", (identity,))
        return identity, False

    async def scan(self, force: bool = False, schedule: bool = True) -> dict:
        """Compare stable files and schedule only new source versions, never retrying cancelled work."""
        async with self.lock:
            self.ensure_directories()
            await self.migrate_sources()
            manifest = self.storage.document("knowledge_builtin_manifest", {})
            updated = await asyncio.to_thread(self.sync_builtins, manifest)
            if updated != manifest:
                self.storage.save_document("knowledge_builtin_manifest", updated)
            libraries = self.service.repo.libraries()
            user_manifest = self.storage.document("knowledge_development_user_manifest", {})
            reserved = {item["id"] for item in libraries if item["id"] not in {"user", "system"}}
            user_updated, sync_issues = await asyncio.to_thread(self.sync_development_user, user_manifest, force, reserved)
            if user_updated != user_manifest:
                self.storage.save_document("knowledge_development_user_manifest", user_updated)
            names = {item["id"]: item["name"] for item in libraries}
            entries, issues, complete, found, skipped = await asyncio.to_thread(self.inventory, libraries)
            counts = {"found": found, "added": 0, "updated": 0, "unchanged": 0, "skipped": skipped, "removed": 0, "deferred": 0}
            items, changes = [], []

            def record_item(library_id: str, path: str, action: str, document_id: str = "", reason: str = "") -> None:
                """Keep bounded file details and changed items independently from aggregate counts."""
                item = {"library_id": library_id, "library_name": names.get(library_id, ""), "path": path, "action": action, "document_id": document_id, "reason": reason}
                if len(items) < 200:
                    items.append(item)
                if action in {"added", "updated", "removed"} and len(changes) < 200:
                    changes.append(item)

            for issue in issues:
                if issue.get("library_id"):
                    record_item(issue["library_id"], issue["path"], "skipped", reason=issue["reason"])
            seen: set[tuple[str, str]] = set()
            removed = False
            for library_id, relative, path in entries:
                seen.add((library_id, relative))
                previous = self.db.execute("SELECT f.document_id,d.source_missing FROM knowledge_files f JOIN knowledge_documents d ON d.id=f.document_id WHERE f.library_id=? AND f.path=?", (library_id, relative)).fetchone()
                try:
                    stat = path.stat()
                    if not stat.st_size or stat.st_size > MAX_FILE:
                        raise ValueError("空文件或超过 20 MB，已跳过")
                    if not force and time.time() - stat.st_mtime < 2:
                        counts["deferred"] += 1
                        record_item(library_id, relative, "deferred", previous["document_id"] if previous else "", "文件近期写入，等待稳定后扫描")
                        continue
                    data = await asyncio.to_thread(path.read_bytes)
                    after = path.stat()
                    if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        counts["deferred"] += 1
                        record_item(library_id, relative, "deferred", previous["document_id"] if previous else "", "文件仍在写入，稍后重扫")
                        continue
                    identity, duplicate = self.stage(library_id, relative, data)
                    action = "updated" if previous and previous["source_missing"] else "unchanged" if duplicate else "updated" if previous else "added"
                    counts[action] += 1
                    record_item(library_id, relative, action, identity)
                except (OSError, ValueError) as error:
                    counts["skipped"] += 1
                    record_item(library_id, relative, "skipped", previous["document_id"] if previous else "", str(error)[:200])
                    if len(issues) < 100:
                        issues.append({"path": relative, "reason": str(error)[:200]})
            for record in self.db.execute("SELECT * FROM knowledge_files").fetchall():
                if record["library_id"] in complete and (record["library_id"], record["path"]) not in seen:
                    newly_missing = not self.service.repo.document(record["document_id"])["source_missing"]
                    removed = removed or newly_missing
                    if newly_missing:
                        counts["removed"] += 1
                        item = {"library_id": record["library_id"], "library_name": names.get(record["library_id"], ""), "path": record["path"], "action": "removed", "document_id": record["document_id"], "reason": "源文件已移除，历史版本保留"}
                        if len(items) < 200:
                            items.append(item)
                        if len(changes) < 200:
                            changes.append(item)
                    for job in self.db.execute("SELECT id FROM knowledge_jobs WHERE document_id=? AND status IN ('pending','running')", (record["document_id"],)).fetchall():
                        await self.service.cancel(job[0])
                    with self.db:
                        self.db.execute("UPDATE knowledge_documents SET source_missing=1 WHERE id=?", (record["document_id"],))
            if removed and (callback := getattr(self.service, "on_sources_changed", None)):
                await callback()
            if schedule and self.ready() and not self.options()["rebuild_required"] and not self.batch_running:
                for record in self.db.execute("SELECT f.* FROM knowledge_files f JOIN knowledge_documents d ON d.id=f.document_id WHERE d.source_missing=0").fetchall():
                    if not self.db.execute("SELECT 1 FROM knowledge_jobs WHERE version_id=?", (record["version_id"],)).fetchone():
                        self.service.enqueue(record["document_id"], record["version_id"])
            self.report = {"scanned_at": now(), "issues": [*sync_issues, *issues][:100], "skipped": counts["skipped"], "error": "", "counts": counts, "items": items, "detail_total": found + counts["removed"]}
            if counts["added"] + counts["updated"] + counts["removed"]:
                self.last_change = {**self.report, "items": changes, "detail_total": counts["added"] + counts["updated"] + counts["removed"]}
            if force:
                self.last_manual = self.report
            self.storage.save_document("knowledge_scan_reports", {"latest": self.report, "last_change": self.last_change, "last_manual": self.last_manual})
            return self.status()

    def project_report(self, report: dict | None) -> dict | None:
        """Resolve current indexing state so retained scan feedback does not become stale."""
        if not report:
            return None
        items = []
        fingerprint = self.service.config().get("fingerprint", "")
        rebuild_required, ready = self.options()["rebuild_required"], self.ready()
        for item in report.get("items", []):
            document = self.db.execute("SELECT d.*,f.version_id AS source_version FROM knowledge_documents d LEFT JOIN knowledge_files f ON f.document_id=d.id WHERE d.id=?", (item["document_id"],)).fetchone()
            status, error = "skipped" if item["action"] == "skipped" else "waiting", ""
            if document:
                job = self.db.execute("SELECT status,error FROM knowledge_jobs WHERE document_id=? AND version_id=? ORDER BY rowid DESC LIMIT 1", (document["id"], document["source_version"])).fetchone()
                if document["source_missing"]:
                    status = "missing"
                elif job and job["status"] in {"pending", "running", "failed", "cancelled", "interrupted"}:
                    status, error = job["status"], job["error"]
                elif document["active_version"] == document["source_version"] and document["indexed_fingerprint"] == fingerprint:
                    status = "completed"
                elif rebuild_required or document["active_version"] and document["indexed_fingerprint"] != fingerprint:
                    status = "needs_rebuild"
                elif not ready:
                    status = "waiting_configuration"
            elif item["document_id"]:
                status = "deleted"
            items.append({**item, "index_status": status, "index_error": error, "locatable": bool(document and not document["source_missing"])})
        return {**report, "items": items}

    def status(self) -> dict:
        """Expose paths, scan feedback and aggregate batch progress without credentials."""
        pending = self.db.execute("SELECT count(*) FROM knowledge_files f JOIN knowledge_documents d ON d.id=f.document_id WHERE d.source_missing=0 AND (d.active_version!=f.version_id OR d.indexed_fingerprint!=?)", (self.service.config().get("fingerprint", ""),)).fetchone()[0]
        return {**self.options(), **self.report, "scan": self.project_report(self.report), "last_change": self.project_report(self.last_change), "last_manual": self.project_report(self.last_manual), "development_user_path": str(self.development_user.resolve()) if self.development_user else "", "system_path": str((self.root / "system").resolve()), "user_path": str((self.root / "user").resolve()), "ready": self.ready(), "pending": pending, "batch": self.storage.document("knowledge_batch", {"status": "idle", "total": 0, "completed": 0, "failed": 0, "error": ""})}

    async def upload(self, library_id: str, filename: str, data: bytes, document_id: str | None = None) -> dict:
        """Copy uploads to the same managed folder used by external file-manager changes."""
        if Path(filename).suffix.lower() not in EXTENSIONS or not data or len(data) > MAX_FILE:
            raise ValueError(FORMAT_MESSAGE)
        relative = Path(filename.replace("\\", "/")).name
        if document_id:
            record = self.db.execute("SELECT * FROM knowledge_files WHERE document_id=? AND library_id=?", (document_id, library_id)).fetchone()
            if not record:
                raise ValueError("资料不属于当前目录")
            if Path(relative).suffix.lower() != Path(record["path"]).suffix.lower():
                raise ValueError("更新文件需保持相同格式；其他格式请作为新资料导入")
            relative = record["path"]
        async with self.lock:
            self.service.idle_document(document_id) if document_id else None
            target = self.path(library_id, relative)
            record = self.db.execute("SELECT * FROM knowledge_files WHERE library_id=? AND path=?", (library_id, relative)).fetchone()
            digest = hashlib.sha256(data).hexdigest()
            if target.exists() and not document_id and hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError("目录已有同名不同内容文件，请使用更新或重命名后上传")
            await asyncio.to_thread(write_source, target, data)
            identity, duplicate = self.stage(library_id, relative, data)
        await self.scan(force=True)
        row = self.db.execute("SELECT j.id FROM knowledge_jobs j JOIN knowledge_files f ON f.version_id=j.version_id WHERE f.document_id=? ORDER BY j.rowid DESC LIMIT 1", (identity,)).fetchone()
        return {"duplicate": duplicate, "document_id": identity, "job": self.service.repo.job(row[0]) if row else None}

    async def remove_file(self, document_id: str) -> None:
        """Delete only the mapped original so a subsequent scan cannot resurrect UI deletions."""
        async with self.lock:
            record = self.db.execute("SELECT * FROM knowledge_files WHERE document_id=?", (document_id,)).fetchone()
            if record:
                self.path(record["library_id"], record["path"]).unlink(missing_ok=True)
            await self.service.delete_document(document_id)

    async def remove_library(self, library_id: str) -> None:
        """Remove an explicitly selected custom directory after stopping its owned index tasks."""
        if library_id in {"system", "user"}:
            raise ValueError("预置目录不能删除，可管理其中的文件或关闭默认检索")
        async with self.lock:
            target = self.path(library_id).resolve()
            user_root = (self.root / "user").resolve()
            if target == user_root or not target.is_relative_to(user_root):
                raise ValueError("知识目录范围无效")
            await self.service.delete_library(library_id)
            await asyncio.to_thread(shutil.rmtree, target)

    async def rebuild_all(self) -> dict:
        """Start an explicit batch; the space-change gate is cleared only after full success."""
        if self.batch_running or any(not task.done() for task in self.service.tasks.values()):
            raise ValueError("请先取消或等待当前索引任务")
        if not self.ready():
            raise ValueError("请先保存并授权有效的 Embedding 配置与密钥")
        await self.scan(force=True, schedule=False)
        if any(not task.done() for task in self.service.tasks.values()):
            raise ValueError("扫描期间有索引任务启动，请等待完成后再更新全部知识库")
        records = [dict(row) for row in self.db.execute("SELECT f.* FROM knowledge_files f JOIN knowledge_documents d ON d.id=f.document_id WHERE d.source_missing=0")]
        self.storage.save_document("knowledge_folders", {**self.options(), "rebuild_required": True})
        batch = {"status": "running", "total": len(records), "completed": 0, "failed": 0, "error": ""}
        self.storage.save_document("knowledge_batch", batch)
        self.batch_task = asyncio.create_task(self._rebuild(records, batch))
        return self.status()

    async def _rebuild(self, records: list[dict], batch: dict) -> None:
        """Rebuild serially with bounded concurrency and retained per-file retry evidence."""
        current_job = None
        try:
            for record in records:
                latest = self.db.execute("SELECT * FROM knowledge_files WHERE document_id=?", (record["document_id"],)).fetchone()
                if not latest:
                    batch["failed"] += 1
                    continue
                record = dict(latest)
                if self.service.repo.document(record["document_id"])["source_missing"]:
                    batch["failed"] += 1
                    continue
                source = self.db.execute("SELECT * FROM knowledge_versions WHERE id=?", (record["version_id"],)).fetchone()
                version = uuid4().hex
                with self.db:
                    self.db.execute("INSERT INTO knowledge_versions (id,document_id,hash,extension,source) VALUES (?,?,?,?,?)", (version, record["document_id"], source["hash"], source["extension"], source["source"]))
                    self.db.execute("UPDATE knowledge_files SET version_id=? WHERE document_id=?", (version, record["document_id"]))
                job = self.service.enqueue(record["document_id"], version)
                current_job = job["id"]
                await self.service.tasks[current_job]
                if asyncio.current_task().cancelling():
                    raise asyncio.CancelledError()
                outcome = self.service.repo.job(current_job)["status"]
                if outcome == "completed":
                    batch["completed"] += 1
                else:
                    batch["failed"] += 1
                self.storage.save_document("knowledge_batch", batch.copy())
            batch["status"] = "failed" if batch["failed"] else "completed"
            pending = self.db.execute("SELECT count(*) FROM knowledge_files f JOIN knowledge_documents d ON d.id=f.document_id WHERE d.source_missing=0 AND d.active_version!=f.version_id").fetchone()[0]
            if not batch["failed"] and not pending:
                self.storage.save_document("knowledge_folders", {**self.options(), "rebuild_required": False})
            elif not batch["failed"]:
                batch["status"] = "failed"
                batch["error"] = "更新期间发现新增或修改文件，请再次更新全部知识库"
        except asyncio.CancelledError:
            if current_job:
                await self.service.cancel(current_job)
            batch["status"] = "cancelled"
        except Exception:
            batch["status"] = "failed"
            batch["error"] = "更新全部知识库失败，已完成资料保留，请检查索引任务后重试"
        finally:
            self.storage.save_document("knowledge_batch", batch.copy())

    async def cancel_batch(self) -> dict:
        """Await upstream cancellation before acknowledging the batch stop."""
        if self.batch_running:
            self.batch_task.cancel()
            await asyncio.gather(self.batch_task, return_exceptions=True)
            batch = self.storage.document("knowledge_batch", {})
            if batch.get("status") == "running":
                self.storage.save_document("knowledge_batch", {**batch, "status": "cancelled"})
        return self.status()

    async def start(self) -> None:
        """Start application-owned polling independently from the settings page lifecycle."""
        async def watch() -> None:
            """Keep ordinary scanning failures visible without terminating subsequent scans."""
            while True:
                try:
                    if self.options()["enabled"]:
                        await self.scan()
                except (OSError, ValueError):
                    self.report["error"] = "目录扫描失败，请检查目录权限后重新扫描"
                await asyncio.sleep(5)
        self.watcher = asyncio.create_task(watch())

    async def close(self) -> None:
        """Stop filesystem and batch ownership before the shared indexing service shuts down."""
        if self.watcher:
            self.watcher.cancel()
            await asyncio.gather(self.watcher, return_exceptions=True)
        await self.cancel_batch()
