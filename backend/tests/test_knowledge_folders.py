"""Actual folder scanning, source lifecycle and explicit vector-space replacement tests."""

import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from openpyxl import Workbook
from app.infrastructure.storage import Storage
from app.modules.settings.service import SettingsService
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.folders import KnowledgeFolders, owned_path
from app.modules.knowledge.contracts import EmbeddingInput, LibraryInput
from app.modules.knowledge.documents import parse_document


class KnowledgeFolderTests(unittest.IsolatedAsyncioTestCase):
    """Exercise real files and durable SQLite sources, mocking only remote embedding requests."""

    async def asyncSetUp(self):
        """Create separate installation resources and writable user data."""
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "profile"
        self.resources = Path(self.temp.name) / "installation"
        self.builtin = self.resources / "knowledge" / "builtin"
        self.builtin.mkdir(parents=True)
        (self.builtin / "guide.md").write_text("系统使用指南", encoding="utf-8")
        self.storage = Storage(self.directory)
        self.preferences = SettingsService(self.storage)
        self.service = KnowledgeService(self.storage, self.preferences, lambda: {"default": "test-key"})
        self.folders = KnowledgeFolders(self.service, self.directory, self.resources)
        self.calls = []
        self.block = False
        self.started, self.closed = asyncio.Event(), asyncio.Event()

        async def embed(_profile, _key, model, texts, dimension=0):
            """Retain network inputs and optionally block actual async cancellation."""
            self.calls.append((model, texts))
            if self.block and texts != ["渡鸦知识库连接测试"]:
                self.started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    self.closed.set()
            return [[1.0, 0.0, 0.0] for _ in texts]
        self.patch = patch("app.modules.knowledge.service.embed", embed)
        self.patch.start()

    async def asyncTearDown(self):
        """Stop owned tasks before releasing the file-backed database."""
        await self.folders.close()
        await self.service.close()
        self.patch.stop()
        self.storage.db.close()
        self.temp.cleanup()

    async def configure(self, model="embedding-a"):
        """Save a tested space without enabling a chat model."""
        return await self.service.save_config(EmbeddingInput(connection_id="default", model=model, consent=True))

    async def indexed(self):
        """Wait for actual indexing, including semaphore-queued documents."""
        while self.service.tasks:
            await asyncio.gather(*list(self.service.tasks.values()))
            await asyncio.sleep(0)

    async def test_recursive_scanning_without_configuration_then_automatic_indexing(self):
        """Nested same-name files stay distinct, media are skipped and later configuration works."""
        for relative in ("项目/说明.md", "项目/子目录/说明.md"):
            path = self.folders.path("user", relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(relative + " 的知识内容", encoding="utf-8")
        self.folders.path("user", "image.png").write_bytes(b"image")
        status = await self.folders.scan(force=True)
        self.assertFalse(status["ready"])
        self.assertEqual(len(self.calls), 0)
        self.assertEqual(status["pending"], 3)
        self.assertEqual(len(self.service.documents("user")), 2)
        self.assertTrue(any(item["path"] == "image.png" for item in status["issues"]))
        await self.configure()
        await self.folders.scan(force=True)
        await self.indexed()
        self.assertTrue(all(item["active_version"] for item in self.service.documents("user")))
        before = len(self.calls)
        await self.folders.scan(force=True)
        await self.indexed()
        self.assertEqual(len(self.calls), before)

    async def test_scan_feedback_retains_changes_and_refreshes_index_status_after_restart(self):
        """Success remains visible after later unchanged scans and index completion."""
        self.folders.path("user", "希灵使徒.md").write_text("新增资料", encoding="utf-8")
        first = await self.folders.scan(force=True)
        self.assertEqual(first["scan"]["counts"]["added"], 2)
        self.assertEqual(first["scan"]["counts"]["found"], 2)
        self.assertEqual(next(item for item in first["scan"]["items"] if item["path"] == "希灵使徒.md")["index_status"], "waiting_configuration")
        change_time = first["last_change"]["scanned_at"]
        await self.configure()
        second = await self.folders.scan(force=True)
        await self.indexed()
        self.assertEqual(second["scan"]["counts"]["unchanged"], 2)
        self.assertEqual(second["scan"]["counts"]["added"], 0)
        self.assertEqual(second["last_change"]["scanned_at"], change_time)
        manual_time = second["last_manual"]["scanned_at"]
        await self.folders.scan()
        self.assertEqual(self.folders.status()["last_manual"]["scanned_at"], manual_time)
        self.assertTrue(all(item["index_status"] == "completed" for item in self.folders.status()["last_change"]["items"]))
        restored = KnowledgeFolders(self.service, self.directory, self.resources)
        self.assertEqual(restored.status()["last_change"]["scanned_at"], change_time)
        self.assertEqual(restored.status()["last_manual"]["scanned_at"], manual_time)
        await restored.close()

    async def test_scan_counts_updates_removals_and_skips_without_repeating_changes(self):
        """Count genuine changes once, retaining their library/path and source removal state."""
        path = self.folders.path("user", "资料.md")
        path.write_text("初始资料", encoding="utf-8")
        self.folders.path("user", "图片.png").write_bytes(b"image")
        first = await self.folders.scan(force=True)
        self.assertEqual(first["scan"]["counts"]["skipped"], 1)
        path.write_text("修改资料", encoding="utf-8")
        updated = await self.folders.scan(force=True)
        self.assertEqual(updated["scan"]["counts"]["updated"], 1)
        self.assertEqual(updated["last_change"]["items"][0]["library_id"], "user")
        path.unlink()
        removed = await self.folders.scan(force=True)
        self.assertEqual(removed["scan"]["counts"]["removed"], 1)
        self.assertEqual(removed["last_change"]["items"][0]["index_status"], "missing")
        self.assertFalse(removed["last_change"]["items"][0]["locatable"])
        repeated = await self.folders.scan(force=True)
        self.assertEqual(repeated["scan"]["counts"]["removed"], 0)
        self.assertEqual(repeated["last_change"]["scanned_at"], removed["last_change"]["scanned_at"])

    async def test_scan_summary_counts_all_unsupported_files_beyond_detail_cap(self):
        """Bound retained details without truncating the reported file totals."""
        for index in range(205):
            self.folders.path("user", f"image-{index}.png").write_bytes(b"image")
        status = await self.folders.scan(force=True)
        self.assertEqual(status["scan"]["counts"]["found"], 206)
        self.assertEqual(status["scan"]["counts"]["skipped"], 205)
        self.assertLessEqual(len(status["scan"]["items"]), 200)
        self.assertEqual(status["scan"]["detail_total"], 206)

    async def test_upload_copy_update_remove_and_restore(self):
        """Uploading and file-manager changes share the source path and retained versions."""
        result = await self.folders.upload("user", "上传.md", "原始资料".encode())
        self.assertIsNone(result["job"])
        self.assertEqual(self.folders.path("user", "上传.md").read_text(encoding="utf-8"), "原始资料")
        self.assertTrue((await self.folders.upload("user", "上传.md", "原始资料".encode()))["duplicate"])
        await self.configure()
        await self.folders.scan(force=True); await self.indexed()
        original = self.service.repo.document(result["document_id"])["active_version"]
        self.folders.path("user", "上传.md").write_text("修改后的资料", encoding="utf-8")
        await self.folders.scan(force=True); await self.indexed()
        document = self.service.repo.document(result["document_id"])
        self.assertNotEqual(document["active_version"], original)
        self.assertIsNotNone(self.storage.db.execute("SELECT id FROM knowledge_versions WHERE id=?", (original,)).fetchone())
        conversation = self.storage.create_conversation("来源追溯")
        message = self.storage.create_run(conversation["id"], "资料", {})["message_id"]
        observed = await self.service.search("资料", ["user"], message)
        citation = observed["results"][0]["citation"]["id"]
        self.folders.path("user", "上传.md").unlink()
        await self.folders.scan(force=True)
        self.assertTrue(self.service.repo.document(document["id"])["source_missing"])
        self.assertEqual((await self.service.search("资料", ["user"], message))["results"], [])
        self.assertTrue(self.service.repo.citation(citation)["available"])
        with self.assertRaisesRegex(ValueError, "移除"):
            self.service.rebuild(document["id"])
        await self.folders.upload("user", "上传.md", "修改后的资料".encode())
        self.assertFalse(self.service.repo.document(document["id"])["source_missing"])
        await self.folders.remove_file(document["id"])
        await self.folders.scan(force=True)
        self.assertEqual(self.service.documents("user"), [])

    async def test_model_switch_requires_explicit_all_rebuild_and_cancel_is_not_retried(self):
        """Scanning stages new content but sends no replacement-model documents until requested."""
        await self.configure()
        await self.folders.upload("user", "资料.txt", "个人资料".encode()); await self.indexed()
        await self.configure("embedding-b")
        self.assertTrue(self.folders.status()["rebuild_required"])
        self.calls.clear()
        self.folders.path("user", "新增.txt").write_text("新增资料", encoding="utf-8")
        await self.folders.scan(force=True)
        self.assertEqual(self.calls, [])
        self.block = True
        await self.folders.rebuild_all()
        await asyncio.wait_for(self.started.wait(), 2)
        await asyncio.wait_for(self.folders.cancel_batch(), 2)
        self.assertTrue(self.closed.is_set())
        self.assertEqual(self.folders.status()["batch"]["status"], "cancelled")
        self.assertTrue(self.folders.status()["rebuild_required"])
        self.calls.clear()
        await self.folders.scan(force=True)
        self.assertEqual(self.calls, [])
        self.block = False
        await self.folders.rebuild_all()
        await self.folders.batch_task
        status = self.folders.status()
        self.assertEqual(status["batch"]["status"], "completed")
        self.assertFalse(status["rebuild_required"])
        self.assertTrue(all(model == "embedding-b" for model, _ in self.calls))
        fingerprint = self.service.config()["fingerprint"]
        self.assertTrue(all(item["indexed_fingerprint"] == fingerprint for item in self.service.documents("user")))

    async def test_bundled_update_preserves_user_edits_additions_and_deletions(self):
        """Installed resources update only pristine managed copies, never custom files."""
        await self.folders.scan(force=True)
        copied = self.folders.path("system", "guide.md")
        (self.builtin / "guide.md").write_text("新版系统指南", encoding="utf-8")
        await self.folders.scan(force=True)
        self.assertEqual(copied.read_text(encoding="utf-8"), "新版系统指南")
        copied.write_text("用户改过的指南", encoding="utf-8")
        (self.builtin / "guide.md").write_text("再次更新的指南", encoding="utf-8")
        self.folders.path("system", "自定义.txt").write_text("系统目录中用户新增", encoding="utf-8")
        await self.folders.scan(force=True)
        self.assertEqual(copied.read_text(encoding="utf-8"), "用户改过的指南")
        self.assertEqual(len(self.service.documents("system")), 2)
        copied.unlink()
        await self.folders.scan(force=True)
        self.assertFalse(copied.exists())

    async def test_development_user_recursive_update_restore_and_no_duplicate_indexing(self):
        """Project user files update stable documents, restore missing copies and keep nested paths."""
        source = self.resources / "knowledge" / "user"
        (source / "目录" / "子目录").mkdir(parents=True)
        first = source / "目录" / "说明.md"
        first.write_text("开发用户知识第一版", encoding="utf-8")
        (source / "目录" / "子目录" / "清单.csv").write_text("名称,值\n项目,渡鸦", encoding="utf-8")
        (source / "图片.png").write_bytes(b"image")
        self.folders = KnowledgeFolders(self.service, self.directory, self.resources, development=True)
        await self.configure()
        status = await self.folders.scan(force=True)
        await self.indexed()
        self.assertEqual(status["development_user_path"], str(source.resolve()))
        self.assertEqual(len(self.service.documents("user")), 2)
        self.assertFalse(self.folders.path("user", "图片.png").exists())
        before = next(item for item in self.service.documents("user") if item["relative_path"] == "目录/说明.md")
        calls = len(self.calls)
        await self.folders.scan(force=True)
        await self.indexed()
        self.assertEqual(len(self.calls), calls)
        first.write_text("开发用户知识第二版", encoding="utf-8")
        status = await self.folders.scan(force=True)
        await self.indexed()
        after = self.service.repo.document(before["id"])
        self.assertNotEqual(before["active_version"], after["active_version"])
        self.assertGreaterEqual(status["counts"]["updated"], 1)
        copied = self.folders.path("user", "目录/说明.md")
        copied.unlink()
        first.write_text("删除本地后采用项目最新版", encoding="utf-8")
        await self.folders.scan(force=True)
        await self.indexed()
        self.assertEqual(copied.read_text(encoding="utf-8"), "删除本地后采用项目最新版")
        self.assertEqual(len(self.service.documents("user")), 2)
        first.unlink()
        await self.folders.scan(force=True)
        self.assertTrue(copied.exists(), "Removing a development source must not delete the user's copy")

    async def test_development_sync_conflicts_keep_last_copied_baseline(self):
        """Untracked or locally edited files stay intact; conflicts do not advance the baseline."""
        source = self.resources / "knowledge" / "user"
        source.mkdir(parents=True)
        first = source / "说明.md"
        first.write_text("原版", encoding="utf-8")
        self.folders = KnowledgeFolders(self.service, self.directory, self.resources, development=True)
        await self.folders.scan(force=True)
        baseline = self.storage.document("knowledge_development_user_manifest", {})
        target = self.folders.path("user", "说明.md")
        target.write_text("用户自己的修改", encoding="utf-8")
        first.write_text("项目第二版", encoding="utf-8")
        report = await self.folders.scan(force=True)
        self.assertTrue(any("同步冲突" in item["reason"] for item in report["issues"]))
        self.assertEqual(target.read_text(encoding="utf-8"), "用户自己的修改")
        self.assertEqual(self.storage.document("knowledge_development_user_manifest", {}), baseline)
        first.write_text("项目第三版", encoding="utf-8")
        await self.folders.scan(force=True)
        self.assertEqual(self.storage.document("knowledge_development_user_manifest", {}), baseline)
        target.write_text("原版", encoding="utf-8")
        await self.folders.scan(force=True)
        self.assertEqual(target.read_text(encoding="utf-8"), "项目第三版")
        (source / "同名.md").write_text("项目新增", encoding="utf-8")
        self.folders.path("user", "同名.md").write_text("用户早已有的资料", encoding="utf-8")
        report = await self.folders.scan(force=True)
        self.assertEqual(self.folders.path("user", "同名.md").read_text(encoding="utf-8"), "用户早已有的资料")
        self.assertTrue(any("同名.md" in item["path"] for item in report["issues"]))
        restored = KnowledgeFolders(self.service, self.directory, self.resources, development=True)
        await restored.scan(force=True)
        self.assertEqual(self.folders.path("user", "同名.md").read_text(encoding="utf-8"), "用户早已有的资料")

    async def test_development_sources_do_not_enter_installed_mode_or_custom_library(self):
        """Installed scanning ignores project user files, and development sync respects library subtrees."""
        source = self.resources / "knowledge" / "user"
        source.mkdir(parents=True)
        (source / "个人.md").write_text("项目内的个人文档", encoding="utf-8")
        report = await self.folders.scan(force=True)
        self.assertEqual(report["development_user_path"], "")
        self.assertFalse(self.service.documents("user"))
        library = self.service.save_library(LibraryInput(name="独立库", is_default=False))
        (source / library["id"]).mkdir()
        (source / library["id"] / "不能覆盖.md").write_text("开发目录内容", encoding="utf-8")
        self.folders = KnowledgeFolders(self.service, self.directory, self.resources, development=True)
        report = await self.folders.scan(force=True)
        self.assertFalse(self.folders.path(library["id"], "不能覆盖.md").exists())
        self.assertTrue(any("自定义知识库" in item["reason"] for item in report["issues"]))

    async def test_legacy_sources_migrate_and_custom_library_removal_does_not_reimport(self):
        """Persisted sources materialize once; removing a library removes its scan tree."""
        await self.configure()
        library = self.service.save_library(LibraryInput(name="旧资料库"))
        result = self.service.import_file(library["id"], "旧资料.md", "旧资料内容".encode())
        await self.indexed()
        await self.folders.migrate_sources()
        self.assertTrue(self.folders.path(library["id"], "旧资料.md").exists())
        self.assertEqual(self.service.repo.document(result["job"]["document_id"])["name"], "旧资料.md")
        await self.folders.remove_library(library["id"])
        await self.folders.scan(force=True); await self.indexed()
        self.assertEqual(self.service.documents("user"), [])
        with self.assertRaises(ValueError):
            self.folders.path("system", "../escape.txt")
        with self.assertRaises(ValueError):
            await self.folders.remove_library("system")

    async def test_failed_batch_preserves_manual_gate_and_original_index(self):
        """Parsing errors stay explicit while successfully indexed documents remain available."""
        await self.configure()
        await self.folders.upload("user", "正常.txt", "正常内容".encode()); await self.indexed()
        previous = self.service.documents("user")[0]["active_version"]
        self.folders.path("user", "损坏.pdf").write_bytes(b"invalid pdf")
        await self.folders.rebuild_all(); await self.folders.batch_task
        self.assertEqual(self.folders.status()["batch"]["status"], "failed")
        self.assertTrue(self.folders.status()["rebuild_required"])
        self.assertIsNotNone(self.storage.db.execute("SELECT id FROM knowledge_versions WHERE id=?", (previous,)).fetchone())


class SpreadsheetParserTests(unittest.TestCase):
    """Use real generated workbook bytes and delimited text, preserving row provenance."""

    def test_xlsx_csv_and_tsv_locators(self):
        book, output = Workbook(), io.BytesIO()
        book.active.title = "项目清单"
        book.active.append(["名称", "负责人"])
        book.active.append(["渡鸦", "阿七"])
        book.save(output); book.close()
        sections = parse_document(output.getvalue(), ".xlsx")
        self.assertIn("阿七", sections[1]["text"])
        self.assertIn("项目清单", sections[1]["locator"])
        self.assertIn("第 2 行", sections[1]["locator"])
        for extension, delimiter in ((".csv", ","), (".tsv", "\t")):
            sections = parse_document(f"名称{delimiter}值\n渡鸦{delimiter}测试".encode("gb18030"), extension)
            self.assertIn("渡鸦", sections[1]["text"])
            self.assertIn("第 2 行", sections[1]["locator"])
        for extension in (".png", ".mp3", ".mp4", ".doc"):
            with self.assertRaises(ValueError):
                parse_document(b"content", extension)

    def test_real_legacy_xls_rows(self):
        """Read a real BIFF workbook fixture without requiring an XLS writer at runtime."""
        sections = parse_document((Path(__file__).parent / "fixtures" / "legacy-table.xls").read_bytes(), ".xls")
        self.assertIn("Raven", sections[1]["text"])
        self.assertIn("42", sections[1]["text"])
        self.assertIn("legacy-sheet", sections[1]["locator"])
        self.assertIn("第 2 行", sections[1]["locator"])
