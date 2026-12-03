"""Raven data migration, presentation-only welcome and bounded reminder acknowledgement."""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.infrastructure.storage import Storage
from app.infrastructure.migration import migrate_user_data
from app.contracts import DEFAULT_WELCOME

ROOT = Path(__file__).resolve().parents[2]


class RavenTests(unittest.TestCase):
    """Exercise persisted state rather than implementation-shaped mocks."""

    def test_reencrypted_credentials_keep_bounded_ciphertext_backups(self) -> None:
        """Archive replaced ciphertext atomically without exposing it in public settings."""
        from app.modules.settings.service import SettingsService
        from app.contracts import ConnectionSaveInput, ConnectionProfile
        with tempfile.TemporaryDirectory() as temporary:
            storage = Storage(Path(temporary))
            service = SettingsService(storage)
            for index in range(5):
                service.save_connection(ConnectionSaveInput(connection=ConnectionProfile(), api_key="test", encrypted_api_key=f"cipher-{index}"))
            self.assertEqual(service.encrypted_keys()["default"], "cipher-4")
            self.assertEqual(storage.document("credential_backups", {})["default"], ["cipher-1", "cipher-2", "cipher-3"])
            self.assertNotIn("cipher-", service.get().model_dump_json())
            storage.db.close()

    def test_live_wal_migration_preserves_assets_and_source(self) -> None:
        """Copy a live committed WAL and retain all original files plus ciphertext."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, new = root / "old", root / "new"
            old.mkdir()
            db = sqlite3.connect(old / "workbench.sqlite3")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE sample(value TEXT)")
            db.execute("INSERT INTO sample VALUES ('来自 WAL 的数据')")
            db.commit()
            (old / "tools").mkdir(); (old / "tools/tool.py").write_text("# tool")
            (old / "skills").mkdir(); (old / "skills/SKILL.md").write_text("# skill")
            (old / "credential.bin").write_bytes(b"encrypted")
            try:
                self.assertTrue(migrate_user_data(new, [old]))
                with closing(sqlite3.connect(new / "raven-watcher.sqlite3")) as copied:
                    self.assertEqual(copied.execute("SELECT value FROM sample").fetchone()[0], "来自 WAL 的数据")
                self.assertEqual((new / "credential.bin").read_bytes(), b"encrypted")
                self.assertTrue((new / "tools/tool.py").is_file())
                self.assertTrue((old / "workbench.sqlite3").is_file())
                self.assertFalse(migrate_user_data(new, [old]))
            finally:
                db.close()

    def test_failed_migration_does_not_create_partial_database(self) -> None:
        """A copy failure must not publish a half migrated store; retry remains possible."""
        with tempfile.TemporaryDirectory() as temporary:
            old, new = Path(temporary) / "old", Path(temporary) / "new"
            old.mkdir(); (old / "tools").mkdir()
            with closing(sqlite3.connect(old / "workbench.sqlite3")) as db:
                db.execute("CREATE TABLE sample(value TEXT)")
            with patch.object(shutil, "copytree", side_effect=OSError("copy failed")):
                with self.assertRaises(OSError):
                    migrate_user_data(new, [old])
            self.assertFalse((new / "raven-watcher.sqlite3").exists())
            self.assertTrue(migrate_user_data(new, [old]))

    def test_latest_five_and_read_through_viewed_message(self) -> None:
        """Do not lose hidden unread counts or acknowledge newer/unrelated completions."""
        with tempfile.TemporaryDirectory() as temporary:
            storage = Storage(Path(temporary))
            conversation = storage.create_conversation("当前")
            other = storage.create_conversation("其他")
            tasks = []
            for index in range(7):
                task = storage.create_run(conversation["id"], str(index), {})
                storage.update_run(task["id"], "completed", "回复", "")
                tasks.append(task)
            outside = storage.create_run(other["id"], "另一条", {})
            storage.update_run(outside["id"], "completed", "回复", "")
            storage.read_notification(outside["id"])
            self.assertEqual(storage.notifications()["items"][0]["id"], outside["id"])
            self.assertEqual(len(storage.notifications()["items"]), 5)
            self.assertEqual(storage.notifications()["unread_count"], 7)
            storage.read_conversation_notifications(conversation["id"], tasks[4]["message_id"])
            self.assertEqual(storage.notifications()["unread_count"], 2)
            storage.read_conversation_notifications(conversation["id"], outside["message_id"])
            self.assertEqual(storage.notifications()["unread_count"], 2)
            storage.db.close()

    def test_welcome_and_read_boundary_api(self) -> None:
        """Persist multiline display preferences and reject invalid read boundaries."""
        with tempfile.TemporaryDirectory() as temporary:
            with TestClient(create_app(Path(temporary), "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                settings = client.get("/settings").json()
                self.assertEqual(settings["welcome_message"], DEFAULT_WELCOME)
                settings["welcome_message"] = "自定义\n欢迎语"
                self.assertEqual(client.put("/settings", json=settings).json()["welcome_message"], "自定义\n欢迎语")
                self.assertEqual(client.post("/conversations/absent/notifications/read?through=absent").status_code, 400)
            with TestClient(create_app(Path(temporary), "token", ROOT, sys.executable)) as client:
                client.headers["Authorization"] = "Bearer token"
                self.assertEqual(client.get("/settings").json()["welcome_message"], "自定义\n欢迎语")
